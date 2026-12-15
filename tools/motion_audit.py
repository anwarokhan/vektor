"""Reproduce motion faults offline with 'python -B tools/motion_audit.py'.

This diagnostic returns a nonzero status for outstanding risks. Its six-second
observation window is a test horizon, not a recommended controller timeout.
"""
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
from test_safety_review import SimulatedTransitions  # noqa: E402
from vektor.core.telemetry import Sample  # noqa: E402


@contextmanager
def bench():
    sim = SimulatedTransitions()
    try:
        sim.setUp()  # Blocks serial devices, Windows inputs and UDP listeners.
        yield sim
    finally:
        sim.doCleanups()


def stopped(e):
    return e.safety.state == "off" and not (e.rig.armed or e.rig.arm_pending)


def describe(e):
    return f"state={e.safety.state}, driver_armed={e.rig.armed}, pending={e.rig.arm_pending}"


def main():
    failures = []

    def check(label, ok, observed):
        if not ok:
            failures.append(label)
        print(f"{'PASS' if ok else 'FAIL'}  {label} | {observed}")

    with bench() as b:
        e = b.moving("sfx4")
        dev = e.rig.dev
        write, before = dev.write, dev.seq

        def fail_stop(data):
            if data == "!STOP\n" or data == b"!STOP\n":
                raise OSError("simulated STOP write failure")
            write(data)

        with patch.object(dev, "write", side_effect=fail_stop):
            e.do("estop")
            b.tick(100)
        check("Failed STOP inhibits further frames", stopped(e) and dev.seq == before,
              f"{describe(e)}, seq={before}->{dev.seq}, sim_armed={dev.armed}")

    with bench() as b:
        e = b.connect("sfx4")
        dev = e.rig.dev
        b.action("arm")
        with patch.object(dev, "read", return_value=b""):
            b.tick(5)
            e.do("disarm")
            b.tick(5)
        b.tick(30)
        check("Late ARM reply cannot undo DISARM", stopped(e) and not dev.armed,
              f"{describe(e)}, sim_armed={dev.armed}, seq={dev.seq}")

    for live in (False, True):
        with bench() as b:
            e = b.moving("sfx4") if live else b.connect("sfx4")
            dev = e.rig.dev
            if not live:
                b.action("arm")
            with patch.object(dev, "read", return_value=b""):
                b.tick(600)
            label = "Status loss ends live output" if live else "Missing ACK ends pending ARM"
            check(label, stopped(e) and not dev.armed,
                  f"after 6 s, {describe(e)}, sim_armed={dev.armed}, seq={dev.seq}")

    with bench() as b:
        e = b.moving("knauf6")
        b.action("estop")
        b.action("test_signal", {"on": False})
        b.tick(400)
        e.do("arm")
        peak = 0.0
        for _ in range(50):
            b.tick()
            peak = max(peak, abs(e.out["pitch"]))
        check("Re-arm without input stays neutral", not e.fresh and peak == 0,
              f"fresh={e.fresh}, peak pitch={peak:.2%}")

    with bench() as b:
        e = b.connect("knauf6")
        try:
            e.do("arm", wait=True, timeout=0)  # No worker can consume it before timeout.
        except TimeoutError:
            pass
        b.tick()
        check("Expired ARM cannot execute later", stopped(e), describe(e))

    with bench() as b:
        e = b.moving("knauf6")
        e.do("estop")
        e.do("arm")
        b.tick()
        check("STOP wins over ARM in the same tick", stopped(e), describe(e))

    with bench() as b:
        e = b.moving("sfx4")
        dev = e.rig.dev
        write, held = dev.write, list(dev.positions)

        def hold_position(data):
            write(data)
            dev.positions = held  # Continue reporting the original, non-neutral positions.

        with patch.object(dev, "write", side_effect=hold_position):
            e.do("disarm")
            b.tick(800)
        success = any(kind == "ok" and "parked" in text.lower() for _, kind, text in e.events)
        check("Unsettled timeout never reports a confirmed park", not success,
              f"held={held[0]:.2f} mm, centre=50 mm, last event={e.events[-1][1:]}")

    # ---- hazards added in the second review pass (same virtual clock, same isolation)
    with bench() as b:
        e = b.connect("knauf6")
        def dirt(g):
            e.sources.feeds["dirt2"].push(Sample(game="dirt2", surge_g=g, speed=30.0), b.now)
        for _ in range(150):
            dirt(-0.9)
            b.tick()
        b.action("arm")
        for _ in range(200):
            dirt(-0.9)
            b.tick()
        before = e.out["pitch"]
        states = set()
        for _ in range(30):
            dirt(-0.9)
            e.sources.feeds["f1"].push(Sample(game="f1", surge_g=1.0, speed=60.0), b.now)
            b.tick()
            states.add(e.safety.state)
        check("A new game cannot take over live output without a neutral handoff",
              e.game != "f1" or "parked" in states or e.safety.state == "off",
              f"pitch {before:+.1%} on DiRT -> {e.out['pitch']:+.1%} on {e.game} 0.30 s later, states={sorted(states)}")

    with bench() as b:
        e = b.connect("knauf6")
        b.action("settings", {"game": "ace7"})
        with patch.object(e.sources.controllers, "gamepad", return_value={"x": 0.8, "y": 0.0}):
            for _ in range(100):
                b.tick()
            b.action("arm")
            b.tick(1000)
        check("Manually selected flight motion stops when the game isn't running",
              e.safety.state == "off" or abs(e.out["roll"]) < 0.01,
              f"no ace7 process for 11 s, state={e.safety.state}, roll={e.out['roll']:+.1%}")

    with bench() as b:
        e = b.moving("knauf6")
        b.tick(12000)
        check("Test motion ends on its own", e.safety.state == "off" or not e.fresh,
              f"after 121 s: state={e.safety.state}, fresh={e.fresh}, pitch={e.out['pitch']:+.1%}")
        b.action("estop")
        check("STOP also ends the test source", e.sources.test is None,
              f"after STOP: test source {'still set' if e.sources.test else 'cleared'}, selected={e.settings.get('game')}")

    with bench() as b:
        e = b.connect("knauf6")
        import gzip, json, os
        os.makedirs(e.rec_dir, exist_ok=True)
        path = os.path.join(e.rec_dir, "gap.vkr")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"vektor": 1, "game": "dirt2", "started": 0}) + "\n")
            for i in range(61):
                f.write(json.dumps([round(i / 60, 4), -1.0, 0, 0, 0, 0, 0, 30.0, 0, 0]) + "\n")
            f.write(json.dumps([9.0, 0.0, 0, 0, 0, 0, 0, 30.0, 0, 0]) + "\n")
        b.action("replay", {"name": "gap.vkr"})
        b.tick(500)
        check("Replay treats a recorded gap as missing data", not e.fresh,
              f"5 s into a 1 s recording followed by an 8 s gap: fresh={e.fresh}, pitch cue={e.pose['pitch']:+.1%}")

    with bench() as b:
        e = b.moving("sfx4")
        dev = e.rig.dev
        b.tick(37)
        held = list(dev.positions)
        e._emergency("Vektor closed")       # what the engine thread runs on tray Quit
        b.tick(0)
        off = [round(x - 50.0, 2) for x in dev.positions]
        check("Quit while live parks first or reports an unknown position",
              all(abs(x) < 0.3 for x in off) or any("unknown" in t.lower() for _, _, t in e.events),
              f"final simulated positions {', '.join(f'{x:.2f}' for x in dev.positions)} mm (centre 50), last event={e.events[-1][1:]}")

    # ---- S-18: loading another SFX4 rig profile reuses the calibration stored in the controller
    with bench() as b:
        e = b.connect("sfx4")
        b.action("rig_profile_save", {"name": "Rig A"})
        cfg_b = dict(e.settings.get("sfx4_config") or {}, length=1400.0, width=760.0, travel=150.0, center=75.0, calibrated=True)
        e.rig_profiles.save("Rig B", dict(e.settings.snapshot(), sfx4_config=cfg_b))
        old = e.rig.dev
        b.action("rig_profile_load", "Rig B")
        new = e.rig.dev
        # SFX4.ino keeps the last !CFG in flash (Preferences "cfg") and reports calibrated=1 after a reconnect;
        # the reference is set again on the Rig page. The simulator is given the same state.
        new.config, new.referenced = old.config, True
        b.tick(40)
        b.action("test_signal", {"on": True, "axis": "pitch", "period": 4.0})
        try:
            b.action("arm")
            why = ""
        except ValueError as err:                     # refused: what the fix should do
            why = f", refused: {err}"
        b.tick(100)
        armed = e.safety.state != "off" and e.rig.armed
        check("Another rig's calibration must be sent before it can arm", not armed,
              f"host travel {e.rig.config.travel:.0f} mm, controller travel {new.config.travel:.0f} mm, "
              f"state={e.safety.state}, sim_armed={new.armed}{why}")

    # ---- timing of a game dropout (information, not a pass/fail)
    with bench() as b:
        e = b.connect("knauf6")
        def dirt2():
            e.sources.feeds["dirt2"].push(Sample(game="dirt2", surge_g=-0.9, speed=30.0), b.now)
        for _ in range(150):
            dirt2(); b.tick()
        b.action("arm")
        for _ in range(300):
            dirt2(); b.tick()
        t0, marks = b.now, {}
        while b.now - t0 < 130 and "off" not in marks:
            b.tick()
            dt = round(b.now - t0, 2)
            if not e.fresh: marks.setdefault("stale", dt)
            if e.safety.state == "parked": marks.setdefault("parking", dt)
            if "parking" in marks and all(abs(v) < 1e-6 for v in e.out.values()): marks.setdefault("zero", dt)
            if e.safety.state == "off": marks.setdefault("off", dt)
        print("INFO  DiRT silence timeline (park_after 0.35 s, auto_disarm 5 s in this bench): "
              + ", ".join(f"{k} +{v:.2f} s" for k, v in marks.items()))

    print(f"{len(failures)} open risks")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
