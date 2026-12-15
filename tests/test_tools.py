"""Flight recorder and ghost lap (offline, no hardware)."""
import os
import shutil
import tempfile
import unittest

from vektor.core import demo_lap, ghost, profiles as P
from vektor.core.flight_recorder import FlightRecorder
from vektor.games.sources import TestSignal


class Flight(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_keeps_a_minute_and_saves_with_events(self):
        f = FlightRecorder(self.d)
        z = {a: 0.0 for a in ("surge", "sway", "heave", "pitch", "roll", "yaw")}
        for i in range(9000):                      # 90 s at 100 Hz: only the last minute stays
            t = i / 100
            f.add(t, "ac", True, 0.01, "live", 1.0, dict(z, pitch=0.5), dict(z, pitch=0.4), True, True, True)
        f.mark(89.5, "warn", "STOP pressed.")
        name = f.save(90.0, "STOP pressed", wait=True)
        d = f.load(name)
        self.assertLessEqual(d["seconds"], 60.0)
        self.assertGreater(d["seconds"], 59.0)
        self.assertEqual(d["out"]["pitch"][-1], 0.4)
        self.assertEqual(d["events"][-1][2], "STOP pressed.")
        self.assertEqual(f.list()[0]["reason"], "STOP pressed")
        with self.assertRaises(ValueError):
            f.load("../settings.json")

    def test_keeps_at_most_30(self):
        f = FlightRecorder(self.d)
        f.add(0, "ac", False, None, "off", 0, None, {"pitch": 0}, False, False, False)
        for i in range(35):
            open(os.path.join(self.d, f"flight-20260101-0000{i:02d}.json.gz"), "wb").close()
        f.save(1, "test", wait=True)
        self.assertLessEqual(len([n for n in os.listdir(self.d) if n.endswith(".json.gz")]), 30)


class Ghost(unittest.TestCase):
    def test_two_profiles_on_the_demo_lap(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, demo_lap.write(d))
        strong = P.default_profile("ac")
        soft = P.default_profile("ac")
        for a in soft["axes"]:
            soft["axes"][a]["gain"] *= 0.4
        r = ghost.compare(path, [strong, soft], ["strong", "soft"], ["heave", "pitch", "roll"])
        a, b = (x["stats"]["pitch"] for x in r["runs"])
        self.assertGreater(a["peak"], b["peak"])
        self.assertEqual(len(r["t"]), len(r["runs"][0]["out"]["pitch"]))
        self.assertIsNotNone(a["lag_ms"])


class HoldSignal(unittest.TestCase):
    def test_hold_shape_goes_one_way(self):
        s = TestSignal("pitch", 0.25, 4.0, "hold")
        vals = [s._phase(s.t0 + k * 0.1) for k in range(40)]
        self.assertGreaterEqual(min(vals), 0.0)
        self.assertAlmostEqual(max(vals), 1.0)


if __name__ == "__main__":
    unittest.main()
