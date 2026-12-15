"""STOP ends replays and test signals, and the default SFX4 range fills the free stroke (both approved 2026-12-14)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cad  # noqa: E402

from vektor.core import demo_lap, tailor as T  # noqa: E402
from vektor.rigs.sfx4_protocol import Config  # noqa: E402


class Stop(test_cad.Tmp):
    def setUp(self):
        super().setUp()
        self.e = test_cad.engine(self.dir)
        self.e.do = lambda kind, v=None: self.e._handle(kind, v, 0.0)

    def tearDown(self):
        self.e.flight.flush()
        self.e.sources.close()
        super().tearDown()

    def test_stop_ends_a_replay(self):
        name = demo_lap.write(self.e.rec_dir)
        self.e.do("replay", {"name": name})
        self.assertIsNotNone(self.e.sources.replay)
        r = self.e.do("estop")
        self.assertIsNone(self.e.sources.replay)
        self.assertEqual(r["ended"], ["the replay"])
        self.assertFalse(r["was_moving"])
        self.assertEqual(self.e.safety.state, "off")
        self.assertNotEqual(self.e.settings.get("game"), "replay")
        self.assertIn("Nothing was moving", self.e.events[-1][2] if self.e.events else "")

    def test_stop_ends_a_test_signal(self):
        self.e.do("test_signal", {"on": True, "axis": "pitch", "amplitude": 0.5})
        self.assertIsNotNone(self.e.sources.test)
        self.assertEqual(self.e.do("estop")["ended"], ["the test"])
        self.assertIsNone(self.e.sources.test)

    def test_stop_with_nothing_running(self):
        self.assertEqual(self.e.do("estop")["ended"], [])


class Range(unittest.TestCase):
    def test_defaults(self):
        c = Config().validate()
        self.assertEqual((c.heave, c.pitch, c.roll), (20, 4, 4))

    def test_styles_fill_the_stroke_and_differ(self):
        rig = {"rig": "sfx4", "sfx4_config": {"length": 1000, "width": 675}}
        b = T.budget(rig)
        reach = {}
        for sid in ("comfort", "balanced", "aggressive"):
            _, rep = T.tailored("ac", sid, rig, b)
            self.assertTrue(rep["ok"])
            self.assertLessEqual(rep["worst_mm"], b["free_mm"])
            self.assertGreater(rep["worst_mm"], 0.9 * b["free_mm"])
            self.assertGreater(rep["reach"]["pitch"], 2.0)
            reach[sid] = rep["reach"]["heave"]
        self.assertGreater(len(set(reach.values())), 1)


if __name__ == "__main__":
    unittest.main()


class OfflineCalibration(test_cad.Tmp):
    """A calibration typed in with no controller connected is checked and kept, so a rig profile can save it.
    It is sent on the next connect and only counts after the controller's OK,CFG."""
    def setUp(self):
        super().setUp()
        self.e = test_cad.engine(self.dir)
        self.e.do = lambda kind, v=None: self.e._handle(kind, v, 0.0)

    def tearDown(self):
        self.e.flight.flush()
        self.e.sources.close()
        super().tearDown()

    def test_kept_and_saved_in_a_profile(self):
        c = self.e.do("sfx4_config", {"heave": 25, "pitch": 4, "roll": 4, "calibrated": True})
        self.assertTrue(c["saved_offline"])
        self.assertEqual(self.e.settings.get("sfx4_config")["heave"], 25)
        self.assertFalse(self.e.rig.configured, "nothing counts until the controller confirms it")
        self.e.do("rig_profile_save", {"name": "Wide"})
        self.assertEqual(self.e.rig_profiles.get("Wide")["sfx4_config"]["heave"], 25)

    def test_bad_values_are_refused(self):
        import vektor.core.engine  # noqa: F401
        with self.assertRaises(ValueError):
            self.e.do("sfx4_config", {"heave": 500, "calibrated": True})


class StaleSource(test_cad.Tmp):
    def test_test_or_replay_left_selected_falls_back_to_the_game(self):
        e = test_cad.engine(self.dir)
        try:
            for g in ("test", "replay"):
                e.settings.update(game=g)          # e.g. saved before a restart, with nothing playing now
                e._tick(1.0, 0.01)
                self.assertEqual(e.settings.get("game"), "auto", g)
        finally:
            e.flight.flush()
            e.sources.close()
