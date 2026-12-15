"""The app and the bundled SFX4 firmware must agree on the pulse limit and the SFX-100 defaults."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vektor.rigs.sfx4_protocol import PULSE_LIMIT, Config  # noqa: E402


class FirmwareLimit(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "firmware", "SFX4", "MotionCore.h"), encoding="utf-8") as f:
            self.core = f.read()

    def test_same_pulse_limit(self):
        m = re.search(r"PULSE_LIMIT\s*=\s*([\d.]+)f?;", self.core)
        self.assertIsNotNone(m)
        self.assertEqual(float(m.group(1)), PULSE_LIMIT)
        self.assertIn("c.maxVelocity*c.pulsesPerMM<=PULSE_LIMIT", self.core)

    def test_sfx100_defaults(self):
        c = Config()
        self.assertEqual((c.pulses_per_mm, c.max_velocity), (100, 100))   # P98 = 20 on a 1605 screw, P51 = 1200 rpm
        self.assertIn("pulsesPerMM=100, maxVelocity=100", self.core)
        Config(calibrated=True).validate()

    def test_limit_enforced(self):
        with self.assertRaises(ValueError):
            Config(pulses_per_mm=100, max_velocity=100.5).validate()
        Config(pulses_per_mm=200, max_velocity=50).validate()


if __name__ == "__main__":
    unittest.main()
