"""Session statistics: peaks and totals for each drive or flight, live and afterwards.

The engine feeds this once per tick with values it already has (the telemetry sample, the cue, the output
after safety). It only reads them. The engine wraps the call, and this class also guards itself: the first
error turns statistics off for the rest of the run instead of reaching the motion loop. Finished sessions
are written to disk by a separate thread, never by the engine thread.

A session starts with fresh data from a game (or a replay) and ends after 30 s without data, or when the
source changes. Test motion isn't a session.
"""
import json
import math
import os
import queue
import threading
import time

from .telemetry import AXES

END_AFTER_S = 30.0
MIN_SAVE_S = 20.0
TIMELINE_HZ = 5.0
MAX_POINTS = int(2 * 3600 * TIMELINE_HZ)          # two hours
NEAR_FULL = 0.95                                   # an axis at 95 % of its range or more counts as "near full"
REVERSAL_MM = 0.2


def _mapper(rig):
    """How to turn the normalized output into physical units for this rig (captured at the session start)."""
    if rig.kind == "sfx4":
        c = rig.config
        return {"kind": "sfx4", "heave": float(c.heave), "pitch": float(c.pitch), "roll": float(c.roll),
                "length": float(c.length), "width": float(c.width), "travel": float(c.travel), "margin": float(c.margin),
                "center": float(c.center), "units": {"heave": "mm", "pitch": "°", "roll": "°"}, "axes": list(rig.axes)}
    use = getattr(rig, "use", {}) or {}
    return {"kind": rig.kind, "use": {a: float(use.get(a, 0.0)) * (10.0 if a in ("surge", "sway", "heave") else 1.0) for a in AXES},
            "units": {a: ("mm" if a in ("surge", "sway", "heave") else "°") for a in AXES}, "axes": list(rig.axes)}


def _physical(m, out):
    if m["kind"] == "sfx4":
        return {a: max(-1.0, min(1.0, out.get(a, 0.0))) * m[a] for a in ("heave", "pitch", "roll")}
    return {a: max(-1.0, min(1.0, out.get(a, 0.0))) * m["use"][a] for a in AXES}


def _actuators(m, out):
    """SFX4 actuator positions for this output, and whether the controller would have to scale it down."""
    h = max(-1.0, min(1.0, out.get("heave", 0.0))) * m["heave"]
    p = m["length"] / 2 * math.tan(math.radians(max(-1.0, min(1.0, out.get("pitch", 0.0))) * m["pitch"]))
    r = m["width"] / 2 * math.tan(math.radians(max(-1.0, min(1.0, out.get("roll", 0.0))) * m["roll"]))
    delta = (h + p - r, h + p + r, h - p - r, h - p + r)
    scale = 1.0
    for d in delta:
        if d > 0:
            scale = min(scale, (m["travel"] - m["margin"] - m["center"]) / d)
        elif d < 0:
            scale = min(scale, (m["margin"] - m["center"]) / d)
    return [m["center"] + d * scale for d in delta], scale < 0.999


class _Session:
    def __init__(self, now, game, game_name, rig, profile_name):
        self.t0 = now
        self.wall = time.time()
        self.game, self.game_name = game, game_name
        self.rig_title, self.rig_profile = rig.title, profile_name
        self.map = _mapper(rig)
        self.last_fresh = now
        self.fresh_s = self.armed_s = self.moving_s = self.distance = 0.0
        self.top_speed = 0.0
        self.g = {"brake": 0.0, "accel": 0.0, "lat": 0.0, "vert": 0.0, "combined": 0.0}
        self.peak_out = {a: 0.0 for a in AXES}
        self.peak_cue = {a: 0.0 for a in AXES}
        self.peak_phys = {a: 0.0 for a in AXES}
        self.near_full_s = 0.0
        self.scaled_s = 0.0
        self.act_travel = [0.0] * 4
        self.reversals = [0] * 4
        self._act_last = None
        self._act_dir = [0] * 4
        self._act_turn = [None] * 4
        self.timeline = []
        self._next_point = now


class SessionStats:
    def __init__(self, folder):
        self.folder = folder
        self.ok = True
        self.failed = None
        self.cur = None
        self.last = None
        self._lock = threading.Lock()
        self._q = queue.Queue()
        threading.Thread(target=self._writer, name="vektor-sessions", daemon=True).start()

    # ---------------- engine thread
    def feed(self, now, dt, game, game_name, sample, fresh, pose, out, state, rig, profile_name=""):
        if not self.ok:
            return
        try:
            self._feed(now, dt, game, game_name, sample, fresh, pose, out, state, rig, profile_name)
        except Exception as e:                    # noqa: BLE001 - statistics must never reach the motion loop
            self.ok, self.failed = False, f"{type(e).__name__}: {e}"
            self.cur = None

    def _feed(self, now, dt, game, game_name, sample, fresh, pose, out, state, rig, profile_name):
        real = fresh and game not in (None, "test")
        cur = self.cur
        if cur is not None and ((real and game != cur.game) or now - cur.last_fresh > END_AFTER_S):
            self._end(now)
            cur = None
        if not real:
            return
        if cur is None:
            with self._lock:
                self.cur = cur = _Session(now, game, game_name, rig, profile_name)
        with self._lock:
            cur.last_fresh = now
            cur.fresh_s += dt
            if state == "live":
                cur.armed_s += dt
            sp = max(0.0, float(sample.speed or 0.0))
            cur.top_speed = max(cur.top_speed, sp)
            cur.distance += sp * dt
            if sp > 1.0:
                cur.moving_s += dt
            g = cur.g
            g["brake"] = max(g["brake"], -sample.surge_g)
            g["accel"] = max(g["accel"], sample.surge_g)
            g["lat"] = max(g["lat"], abs(sample.sway_g))
            g["vert"] = max(g["vert"], abs(sample.heave_g))
            g["combined"] = max(g["combined"], math.hypot(sample.surge_g, sample.sway_g))
            near = False
            for a in AXES:
                o, c = abs(out.get(a, 0.0)), abs(pose.get(a, 0.0))
                if o > cur.peak_out[a]:
                    cur.peak_out[a] = o
                if c > cur.peak_cue[a]:
                    cur.peak_cue[a] = c
                near = near or (a in cur.map["axes"] and o >= NEAR_FULL)
            if near:
                cur.near_full_s += dt
            phys = _physical(cur.map, out)
            for a, v in phys.items():
                if abs(v) > cur.peak_phys[a]:
                    cur.peak_phys[a] = abs(v)
            if cur.map["kind"] == "sfx4":
                pos, scaled = _actuators(cur.map, out)
                if scaled:
                    cur.scaled_s += dt
                if cur._act_last is not None:
                    for i in range(4):
                        d = pos[i] - cur._act_last[i]
                        cur.act_travel[i] += abs(d)
                        if abs(d) > 1e-6:
                            sgn = 1 if d > 0 else -1
                            if cur._act_dir[i] == 0:
                                cur._act_dir[i], cur._act_turn[i] = sgn, pos[i]
                            elif sgn != cur._act_dir[i]:
                                if abs(pos[i] - cur._act_turn[i]) >= REVERSAL_MM:
                                    cur.reversals[i] += 1
                                    cur._act_dir[i], cur._act_turn[i] = sgn, pos[i]
                            else:
                                cur._act_turn[i] = pos[i]
                cur._act_last = pos
            if now >= cur._next_point and len(cur.timeline) < MAX_POINTS:
                cur._next_point = now + 1.0 / TIMELINE_HZ
                cur.timeline.append([round(now - cur.t0, 2), round(sp, 2), round(sample.surge_g, 3), round(sample.sway_g, 3),
                                     round(sample.heave_g, 3)] + [round(phys.get(a, 0.0), 2) for a in ("pitch", "roll", "heave")])

    def _end(self, now):
        cur = self.cur
        with self._lock:
            self.cur = None
        if cur is None or cur.fresh_s < 1.0:
            return
        s = self._summary(cur, now)
        self.last = s
        if cur.fresh_s >= MIN_SAVE_S:
            self._q.put((s, cur.timeline))

    # ---------------- any thread
    def _summary(self, cur, now):
        units = cur.map["units"]
        axes = cur.map["axes"]
        dur = max(1e-6, cur.fresh_s)
        out = {
            "id": time.strftime("%Y%m%d-%H%M%S", time.localtime(cur.wall)) + "-" + cur.game,
            "game": cur.game, "game_name": cur.game_name, "rig": cur.rig_title, "rig_profile": cur.rig_profile,
            "started": time.strftime("%Y-%m-%d %H:%M", time.localtime(cur.wall)),
            "duration_s": round(cur.fresh_s, 1), "armed_s": round(cur.armed_s, 1), "moving_s": round(cur.moving_s, 1),
            "top_speed_kmh": round(cur.top_speed * 3.6, 1), "distance_km": round(cur.distance / 1000, 2),
            "g": {k: round(v, 2) for k, v in cur.g.items()},
            "peak": {a: {"value": round(cur.peak_phys[a], 1), "unit": units[a], "share": round(cur.peak_out[a], 3),
                         "cue": round(cur.peak_cue[a], 3)} for a in axes},
            "near_full_pct": round(100 * cur.near_full_s / dur, 1),
        }
        if cur.map["kind"] == "sfx4":
            out["scaled_pct"] = round(100 * cur.scaled_s / dur, 1)
            out["actuators"] = {"travel_m": [round(x / 1000, 2) for x in cur.act_travel], "reversals": list(cur.reversals),
                                "names": ["FL", "FR", "RL", "RR"]}
        return out

    def live(self):
        with self._lock:
            cur = self.cur
            s = self._summary(cur, time.monotonic()) if cur is not None else None
        return {"live": s, "last": self.last, "ok": self.ok, "failed": self.failed}

    def timeline_live(self):
        with self._lock:
            return list(self.cur.timeline[-600:]) if self.cur else []

    # ---------------- disk
    def _write(self, s, tl):
        try:
            os.makedirs(self.folder, exist_ok=True)
            path = os.path.join(self.folder, s["id"] + ".json")
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": 1, "summary": s, "columns": ["t", "speed", "surge_g", "sway_g", "heave_g",
                                                                   "pitch", "roll", "heave_mm"], "timeline": tl}, f)
            os.replace(path + ".tmp", path)
        except OSError:
            pass

    def _writer(self):
        while True:
            self._write(*self._q.get())

    def flush(self, now):
        """End the current session and save it now (on quit, after the rig has been stopped)."""
        try:
            self._end(now)
            while True:
                self._write(*self._q.get_nowait())
        except queue.Empty:
            pass
        except Exception:                          # noqa: BLE001
            pass

    def list(self, limit=200):
        try:
            names = sorted((n for n in os.listdir(self.folder) if n.endswith(".json")), reverse=True)[:limit]
        except OSError:
            return []
        out = []
        for n in names:
            try:
                with open(os.path.join(self.folder, n), encoding="utf-8") as f:
                    out.append(json.load(f)["summary"])
            except (OSError, ValueError, KeyError):
                continue
        return out

    def get(self, sid):
        sid = os.path.basename(str(sid))
        if not sid or sid.startswith("."):
            raise ValueError("Unknown session")
        with open(os.path.join(self.folder, sid + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def delete(self, sid):
        sid = os.path.basename(str(sid))
        if not sid or sid.startswith("."):
            raise ValueError("Unknown session")
        os.remove(os.path.join(self.folder, sid + ".json"))
