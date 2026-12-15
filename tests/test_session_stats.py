"""Session statistics: correct peaks and totals, saved sessions, and no way to disturb the motion loop."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from vektor.core.session_stats import SessionStats
from vektor.core.telemetry import AXES, Sample
from vektor.rigs.sfx4 import SFX4Rig


def rig():
    return SFX4Rig({"sfx4_config": {"length": 1000, "width": 600, "travel": 100, "margin": 5, "center": 50,
                                    "heave": 20, "pitch": 4, "roll": 3}})


def drive(st, r, seconds, game="ac", t0=0.0, state="live", out_k=0.5):
    dt, t = 0.01, t0
    for i in range(int(seconds / dt)):
        t = t0 + i * dt
        brake = -1.8 if 10 <= (t - t0) < 11 else 0.4
        s = Sample(game=game, t=t, surge_g=brake, sway_g=1.3 if (t - t0) > 20 else -0.2, heave_g=0.6 if i % 50 == 0 else 0.0,
                   speed=50.0 if (t - t0) < 30 else 30.0)
        out = {a: 0.0 for a in AXES}
        out["pitch"] = out_k if (t - t0) > 5 else 0.0
        out["heave"] = (0.2 if (i // 20) % 2 else -0.2)
        st.feed(t, dt, game, "Assetto Corsa", s, True, dict(out), out, state, r, "My rig")
    return t


class Stats(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.st = SessionStats(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_peaks_and_totals(self):
        r = rig()
        drive(self.st, r, 60)
        live = self.st.live()["live"]
        self.assertAlmostEqual(live["g"]["brake"], 1.8, places=3)
        self.assertAlmostEqual(live["g"]["lat"], 1.3, places=3)
        self.assertAlmostEqual(live["top_speed_kmh"], 180.0, places=1)
        self.assertAlmostEqual(live["distance_km"], (30 * 50 + 30 * 30) / 1000, delta=0.01)
        self.assertAlmostEqual(live["peak"]["pitch"]["value"], 2.0, places=1)       # 0.5 of 4°
        self.assertEqual(live["peak"]["pitch"]["unit"], "°")
        self.assertAlmostEqual(live["peak"]["heave"]["value"], 4.0, places=1)       # 0.2 of 20 mm
        self.assertAlmostEqual(live["armed_s"], 60, delta=0.05)
        self.assertEqual(live["scaled_pct"], 0.0)
        rev = live["actuators"]["reversals"]
        self.assertTrue(all(290 <= n <= 300 for n in rev), rev)                   # heave flips every 0.2 s for 60 s

    def test_a_session_ends_after_silence_and_is_saved(self):
        r = rig()
        t = drive(self.st, r, 40)
        self.st.feed(t + 31, 0.01, None, "", None, False, {}, {}, "off", r)
        self.assertIsNone(self.st.live()["live"])
        last = self.st.live()["last"]
        self.assertEqual(last["game"], "ac")
        self.st.flush(t + 32)
        time.sleep(0.2)
        saved = self.st.list()
        self.assertEqual([s["id"] for s in saved], [last["id"]])
        full = self.st.get(last["id"])
        self.assertGreater(len(full["timeline"]), 150)
        self.assertEqual(len(full["columns"]), len(full["timeline"][0]))
        self.st.delete(last["id"])
        self.assertEqual(self.st.list(), [])
        with self.assertRaises(ValueError):
            self.st.get("")

    def test_short_sessions_are_shown_not_saved(self):
        r = rig()
        t = drive(self.st, r, 10)
        self.st.feed(t + 31, 0.01, None, "", None, False, {}, {}, "off", r)
        self.st.flush(t + 32)
        self.assertIsNotNone(self.st.live()["last"])
        self.assertEqual(self.st.list(), [])

    def test_a_new_game_starts_a_new_session(self):
        r = rig()
        t = drive(self.st, r, 25)
        drive(self.st, r, 5, game="dirt2", t0=t + 0.01)
        self.assertEqual(self.st.live()["live"]["game"], "dirt2")
        self.assertEqual(self.st.live()["last"]["game"], "ac")

    def test_test_motion_is_not_a_session(self):
        drive(self.st, rig(), 5, game="test")
        self.assertIsNone(self.st.live()["live"])

    def test_a_problem_turns_statistics_off_quietly(self):
        class Broken:
            kind = "sfx4"
            title = "x"
            axes = ("heave",)
            config = None                      # reading it fails
        s = Sample(game="ac", speed=10)
        self.st.feed(0.0, 0.01, "ac", "AC", s, True, {}, {}, "live", Broken())
        self.assertFalse(self.st.ok)
        self.assertIn("AttributeError", self.st.live()["failed"])
        self.st.feed(0.01, 0.01, "ac", "AC", s, True, {}, {}, "live", rig())          # stays off, never raises

    def test_cost_per_tick(self):
        r = rig()
        t0 = time.perf_counter()
        drive(self.st, r, 30)
        per = (time.perf_counter() - t0) / 3000
        self.assertLess(per, 200e-6, f"{per * 1e6:.0f} µs per tick")


class EngineHook(unittest.TestCase):
    def test_an_error_in_statistics_never_reaches_the_motion_loop(self):
        from vektor.core.engine import Engine
        from vektor.core.settings import Settings
        from vektor.games import sources
        home = tempfile.mkdtemp()
        s = Settings(home)
        s.update(auto_connect=False)
        with patch.object(sources.UdpHub, "listen", autospec=True):
            e = Engine(s)
        try:
            e.stats.feed = lambda *a, **k: 1 / 0
            with patch.object(e, "_emergency", wraps=e._emergency) as emerg:
                e._tick(time.monotonic(), 0.01)
                e._tick(time.monotonic(), 0.01)
            self.assertFalse(e.stats.ok)
            emerg.assert_not_called()
        finally:
            e.flight.flush()
            e.sources.close()
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
