"""Offline engine tests with a virtual clock, local simulators and no device I/O."""
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from vektor.core.engine import Engine
from vektor.core.settings import Settings
from vektor.games import sources
from vektor.platform import win32
from vektor.rigs import SIM_PORT, sfx4, sfx4_sim


class SimulatedTransitions(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.now = 100.0
        clock = SimpleNamespace(monotonic=lambda: self.now)
        for module in (sources, sfx4, sfx4_sim):
            self.stack.enter_context(patch.object(module, "time", clock))
        self.stack.enter_context(patch.object(win32, "IS_WINDOWS", False))
        self.stack.enter_context(patch.object(win32, "Serial", side_effect=AssertionError("SIM only")))
        self.stack.enter_context(patch.object(sources.UdpHub, "listen", autospec=True))

    def connect(self, kind, **options):
        home = self.stack.enter_context(TemporaryDirectory())
        settings = Settings(home)
        settings.update(rig=kind, auto_connect=False, auto_disarm_s=5.0)
        settings.update(**options)
        engine = Engine(settings)
        self.stack.callback(engine.sources.close)
        self.stack.callback(engine.flight.flush)
        self.stack.callback(lambda: engine.rig.close())
        self.engine = engine
        self.action("connect", SIM_PORT)
        self.tick()
        if kind == "sfx4":
            self.action("sfx4_config", {"calibrated": True})
            self.tick()
            self.action("sfx4_reference", 50)
            self.tick()
        return engine

    def action(self, name, value=None):
        return self.engine._handle(name, value, self.now)

    def tick(self, count=1):
        for _ in range(count):
            self.now += 0.01
            self.engine._tick(self.now, 0.01)

    def moving(self, kind, **options):
        e = self.connect(kind, **options)
        self.action("test_signal", {"on": True, "axis": "pitch", "period": 4.0})
        self.action("arm")
        self.tick(100)
        self.assertEqual(e.safety.state, "live")
        self.assertGreater(e.out["pitch"], 0.1)
        return e

    def assert_off(self):
        e = self.engine
        self.assertEqual(e.safety.state, "off")
        self.assertFalse(e.rig.armed or e.rig.arm_pending)
        self.assertFalse(any(e.out.values()))

    def test_test_signal_is_preview_only_until_armed(self):
        e = self.connect("knauf6")
        self.action("test_signal", {"on": True})
        self.tick(100)
        self.assertTrue(e.fresh)
        self.assertGreater(e.pose["pitch"], 0.1)
        self.assert_off()
        self.assertEqual(e.rig.dev.count, 0)

    def test_stop_prevents_more_frames_even_with_an_active_source(self):
        for kind in ("sfx4", "knauf6"):
            with self.subTest(kind=kind):
                e = self.moving(kind)
                dev = e.rig.dev
                before = dev.seq if kind == "sfx4" else dev.count
                e.do("estop")
                self.tick(60)
                self.assert_off()
                self.assertEqual(dev.seq if kind == "sfx4" else dev.count, before)
                if kind == "sfx4":
                    self.assertFalse(dev.armed)

    def test_stop_cancels_pending_sfx4_arm(self):
        e = self.connect("sfx4")
        self.action("arm")
        self.assertTrue(e.rig.arm_pending)
        self.action("estop")
        self.tick(30)
        self.assert_off()
        self.assertFalse(e.rig.dev.armed)
        self.assertIsNone(e.rig.dev.seq)

    def test_end_of_test_without_another_feed_parks_then_disarms(self):
        for kind in ("sfx4", "knauf6"):
            with self.subTest(kind=kind):
                e = self.moving(kind)
                self.action("test_signal", {"on": False})
                self.tick(200)
                self.assertEqual(e.safety.state, "parked")
                self.assertFalse(any(e.out.values()))
                if kind == "sfx4":
                    self.assertEqual(e.rig.dev.positions, [50] * 4)
                else:
                    self.assertFalse(any(e.rig.dev.values))
                self.tick(400)
                self.assert_off()

    def test_normal_disarm_reaches_neutral_with_default_output_rates(self):
        for kind in ("sfx4", "knauf6"):
            with self.subTest(kind=kind):
                e = self.moving(kind)
                e.do("disarm")
                self.tick(200)
                self.assert_off()
                if kind == "sfx4":
                    self.assertEqual(e.rig.dev.positions, [50] * 4)
                    self.assertFalse(e.rig.dev.armed)
                else:
                    self.assertFalse(any(e.rig.dev.values))

    def test_read_error_and_automatic_reconnect_do_not_rearm(self):
        for kind in ("sfx4", "knauf6"):
            with self.subTest(kind=kind):
                e = self.moving(kind, auto_connect=True)
                old = e.rig.dev
                with patch.object(old, "read", side_effect=OSError("simulated unplug")):
                    self.tick()
                self.assert_off()
                self.assertFalse(e.rig.connected)
                self.tick(5)
                self.assertTrue(e.rig.connected)
                self.assertIsNot(e.rig.dev, old)
                self.assert_off()
                if kind == "sfx4":
                    self.assertIsNone(e.rig.dev.seq)
                    self.assertIsNotNone(e.rig.can_arm())
                else:
                    self.assertEqual(e.rig.dev.count, 0)

    def test_switching_rig_type_stops_the_old_driver(self):
        """Proposal S-16: refused while armed; after disarming the old driver is closed and connect-on-start is off."""
        for src, dest in (("sfx4", "knauf6"), ("knauf6", "sfx4")):
            with self.subTest(src=src):
                e = self.moving(src)
                old = e.rig
                e.settings.update(auto_connect=True)
                with self.assertRaises(ValueError):
                    self.action("rig", dest)
                with self.assertRaises(ValueError):
                    self.action("rig_profile_load", "Default")
                self.assertIs(e.rig, old)
                self.action("disarm")
                for _ in range(400):
                    self.tick()
                    if e.safety.state == "off":
                        break
                self.action("rig", dest)
                self.tick()
                self.assertFalse(old.connected or old.armed)
                self.assertEqual(e.rig.kind, dest)
                self.assertFalse(e.rig.connected)
                self.assertFalse(e.settings.get("auto_connect"))
                self.assert_off()

    def test_another_rig_profile_must_send_its_calibration(self):
        """Proposal S-18: the controller's stored calibration doesn't satisfy arming for a different rig profile."""
        e = self.connect("sfx4")
        cfg_b = dict(e.settings.get("sfx4_config") or {}, length=1400.0, width=760.0, travel=150.0, center=75.0, calibrated=True)
        e.rig_profiles.save("Rig B", dict(e.settings.snapshot(), sfx4_config=cfg_b))
        old = e.rig.dev
        self.action("rig_profile_load", "Rig B")
        e.rig.dev.config, e.rig.dev.referenced = old.config, True        # stored in the controller's flash
        self.tick(40)
        self.assertIsNotNone(e.rig.can_arm())
        # follow-up: on connect Vektor sent Rig B's own calibration, so the controller no longer holds Rig A's
        self.assertEqual(e.rig.dev.config.travel, 150.0)
        self.assertTrue(e.rig.configured)
        self.assertIn("Reference", e.rig.can_arm())
        self.action("test_signal", {"on": True, "axis": "pitch", "period": 4.0})
        with self.assertRaises(ValueError):
            self.action("arm")
        self.tick(50)
        self.assert_off()
        self.action("sfx4_config", cfg_b)                                 # send this rig's calibration
        self.tick()
        self.action("sfx4_reference", 75)
        self.tick(5)
        self.assertIsNone(e.rig.can_arm())
        self.assertEqual(e.rig.dev.config.travel, 150.0)

    def test_sfx4_simulated_watchdog_stop_is_seen_by_engine(self):
        e = self.moving("sfx4")
        self.assertTrue(e.rig.dev.armed)
        self.now += 0.26  # No frames arrive at the simulator during this gap.
        self.tick(3)
        self.assertFalse(e.rig.dev.armed)
        self.assertEqual(e.rig.dev.reason, "INPUT TIMEOUT")
        self.assert_off()
