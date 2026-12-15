"""Source selection, loss and recovery with a virtual clock and in-memory inputs."""

import struct
import unittest
from unittest.mock import Mock, patch

from vektor.core.telemetry import Sample
from vektor.games import decoders as D
from vektor.games import sources as S
from vektor.platform import win32


def dirt_packet(t, lon=0.0):
    values = [0.0] * 66
    values[0], values[11], values[16], values[35] = t, 1.0, 1.0, lon
    return struct.pack("<66f", *values)


def f1_packet(frame, lon=0.0):
    packet = bytearray(D.F1_MOTION_SIZE)
    D.F1_HEADER.pack_into(packet, 0, 2025, 25, 1, 0, 1, 0, 42, frame / 60, frame, frame, 0, 255)
    D.F1_CAR.pack_into(packet, D.F1_HEADER.size, *([0] * 13), lon, 0, 0, 0, 0)
    return packet


class SourceTests(unittest.TestCase):
    def setUp(self):
        # No sockets, native game mappings, process queries or controller input.
        self.replace(S.UdpHub, "listen")
        self.replace(win32, "IS_WINDOWS", False)
        self.replace(win32, "Controllers")
        self.replace(win32, "Mapping", side_effect=OSError)
        self.processes = self.replace(win32, "process_names", return_value=set())
        self.replace(win32, "exe_paths", return_value={})
        self.src = S.Sources({})
        self.addCleanup(self.src.close)

    def replace(self, obj, key, *args, **kwargs):
        p = patch.object(obj, key, *args, **kwargs)
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def test_manual_selection_never_falls_back_to_another_game(self):
        self.src._on_codemasters(dirt_packet(1, -0.5), 10)
        self.src._on_codemasters(f1_packet(1, 0.25), 10.2)
        for game, expected in (("dirt2", -0.5), ("f1", 0.25)):
            selected, sample = self.src.pick(10.2, game)
            self.assertEqual((selected, sample.game, sample.surge_g), (game, game, expected))
        self.assertEqual(self.src.pick(10.6, "dirt2"), ("dirt2", None))
        self.assertEqual(self.src.pick(10.6, "auto")[0], "f1")
        self.assertEqual(self.src.pick(11, "auto"), (None, None))

    def test_frozen_and_nonfinite_packets_do_not_extend_freshness(self):
        for game, packet in (("f1", f1_packet), ("dirt2", dirt_packet)):
            with self.subTest(game=game):
                self.src._on_codemasters(packet(1), 10)
                self.src._on_codemasters(packet(1), 10.3)
                self.src._on_codemasters(packet(2, float("nan")), 10.4)
                feed = self.src.feeds[game]
                self.assertEqual((feed.count, feed.errors), (1, 1))
                self.assertTrue(feed.fresh(10 + S.STALE_S))
                self.assertFalse(feed.fresh(10 + S.STALE_S + 0.001))
                self.src._on_codemasters(packet(3), 11)
                self.assertTrue(feed.fresh(11))

    def test_ac_and_acc_frozen_live_page_expires_then_recovers(self):
        self.replace(win32, "IS_WINDOWS", True)
        physics, graphics = Mock(), Mock()
        self.src._ac = (physics, graphics)
        graphics.read.return_value = struct.pack("<ii", 1, 2)
        for t, game, process in ((10, "ac", "acs.exe"), (20, "acc", "ac2-win64-shipping.exe")):
            with self.subTest(game=game):
                self.processes.return_value = {process}
                page = bytearray(D.AC_PHYSICS_SIZE)
                physics.read.return_value = page
                struct.pack_into("<i", page, 0, 1)
                self.assertEqual(self.src.poll(t, 0.01, game)[1].game, game)
                self.processes.return_value = set()
                self.assertIsNone(self.src.poll(t + 2.1, 0.01, game)[1])
                self.processes.return_value = {process}
                struct.pack_into("<i", page, 0, 2)
                self.assertEqual(self.src.poll(t + 4.2, 0.01, game)[1].game, game)

    def test_wrc_freeze_signals_pause_and_changed_packet_resumes(self):
        # Speed, velocity, acceleration, left/forward/up, four hub velocities.
        values = [10, 0, 0, 10, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0]
        packet = struct.pack("<20f", *values)
        for i in range(7):
            self.src._on_wrc(packet, 10 + 0.02 * i)
        self.assertTrue(self.src.pick(10.13, "wrc")[1].paused)
        values[0] += 1
        self.src._on_wrc(struct.pack("<20f", *values), 10.14)
        self.assertFalse(self.src.pick(10.14, "wrc")[1].paused)

    def test_automatic_flight_expires_after_process_exit_or_controller_loss(self):
        self.processes.return_value = {"ace7game.exe"}
        self.src.controllers.gamepad.return_value = {"x": 0.5}
        self.src.controllers.joystick.return_value = None
        self.assertEqual(self.src.poll(10, 0.01, "auto")[1].kind, "aircraft")
        self.processes.return_value = set()
        self.assertEqual(self.src.poll(12.1, 0.01, "auto"), (None, None))
        self.processes.return_value = {"acecombat8.exe"}
        self.assertEqual(self.src.poll(14.2, 0.01, "auto")[0], "ace8")
        self.src.controllers.gamepad.return_value = None
        self.assertEqual(self.src.poll(14.8, 0.01, "auto"), ("ace8", None))

    def test_automatic_selection_excludes_generated_signals(self):
        for game in ("test", "replay"):
            self.src.feeds[game].push(Sample(game=game), 10)
        self.assertEqual(self.src.pick(10, "auto"), (None, None))
