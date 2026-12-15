"""Regression tests for the low-risk fixes from the review (no motion behaviour involved)."""
import gzip
import json
import math
import os
import tempfile
import unittest
from unittest.mock import patch

from vektor.core.engine import Engine
from vektor.core.settings import Settings
from vektor.games import sources, wrc_setup
from vektor.platform import win32
from vektor.server import http


def _engine(home):
    s = Settings(home)
    s.update(auto_connect=False)
    with patch.object(sources.UdpHub, "listen", autospec=True):
        return Engine(s)


class SnapshotJson(unittest.TestCase):
    def test_nan_and_infinity_become_null(self):
        text = http.dumps({"sample": {"speed": float("nan"), "g": [1.0, float("inf")]}, "ok": 2.5})
        self.assertEqual(json.loads(text), {"sample": {"speed": None, "g": [1.0, None]}, "ok": 2.5})

    def test_normal_snapshot_is_unchanged(self):
        snap = {"t": 1.25, "out": {"pitch": -0.5}}
        self.assertEqual(json.loads(http.dumps(snap)), snap)


class RecordingCheck(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, data):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(data)

    def test_good_recording_passes(self):
        rows = "\n".join(json.dumps([i / 60, 0, 0, 0, 0, 0, 0, 20, 0, 0]) for i in range(30))
        self.write("a_dirt2.vkr", gzip.compress((json.dumps({"vektor": 1, "game": "dirt2"}) + "\n" + rows).encode()))
        http.check_recording(self.dir, {"name": "a_dirt2.vkr"})

    def test_empty_corrupt_and_truncated_files_are_refused_with_a_reason(self):
        raw = gzip.compress((json.dumps({"vektor": 1, "game": "dirt2"}) + "\n" +
                             "\n".join(json.dumps([i / 60, 0, 0, 0, 0, 0, 0, 0, 0, 0]) for i in range(3000))).encode())
        cases = {"empty.vkr": b"", "corrupt.vkr": b"\x1f\x8b\x08\x00garbage", "trunc.vkr": raw[: len(raw) // 2],
                 "noheader.vkr": gzip.compress(b"[0,0,0]\n")}
        for name, data in cases.items():
            with self.subTest(name=name):
                self.write(name, data)
                with self.assertRaises(ValueError) as cm:
                    http.check_recording(self.dir, {"name": name})
                self.assertIn("Can't replay", str(cm.exception))

    def test_names_outside_the_folder_are_refused(self):
        with self.assertRaises(ValueError):
            http.check_recording(self.dir, {"name": "../settings.json"})


class Ports(unittest.TestCase):
    def test_decimal_and_out_of_range_ports_are_refused(self):
        e = _engine(tempfile.mkdtemp())
        try:
            for bad in (20777.5, 80, 70000):
                with self.subTest(port=bad), patch.object(sources.UdpHub, "listen", autospec=True):
                    with self.assertRaises(ValueError):
                        e._handle("settings", {"port_codemasters": bad}, 0.0)
            with patch.object(sources.UdpHub, "listen", autospec=True):
                e._handle("settings", {"port_codemasters": 20999.0}, 0.0)
            self.assertEqual(e.settings.get("port_codemasters"), 20999)
        finally:
            e.flight.flush()
            e.sources.close()


class WrcBackups(unittest.TestCase):
    def test_two_repairs_in_one_second_keep_both_backups(self):
        folder = tempfile.mkdtemp()
        os.makedirs(os.path.join(folder, "udp"))
        with open(os.path.join(folder, "udp", "wrc.json"), "w") as f:
            json.dump({"versions": {"schema": 1, "data": 3}, "id": "wrc", "header": {"channels": []},
                       "packets": [{"id": "session_update", "channels": ["vehicle_speed"]}]}, f)
        with open(os.path.join(folder, "config.json"), "w") as f:
            json.dump({"schemaVersion": 1, "udp": {"packets": [{"structure": "wrc", "packet": "session_update",
                       "ip": "127.0.0.1", "port": 20778, "frequencyHz": 60, "bEnabled": True}]}}, f)
        with patch.object(wrc_setup.time, "strftime", return_value=".vektor-backup-20260101-000000"):
            _, first = wrc_setup.install(folder, 20790)
            _, second = wrc_setup.install(folder, 20790)
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.isfile(first) and os.path.isfile(second))


class SharedMemory(unittest.TestCase):
    def test_partial_open_closes_the_first_view(self):
        closed = []

        class View:
            def __init__(self, name, size):
                if "graphics" in name:
                    raise OSError("no graphics page")
                self.name = name

            def close(self):
                closed.append(self.name)

        with patch.object(sources.UdpHub, "listen", autospec=True):
            src = sources.Sources({})
        with patch.object(win32, "IS_WINDOWS", True), patch.object(win32, "Mapping", View):
            src._poll_ac(10.0)
        self.assertIsNone(src._ac)
        self.assertEqual(closed, ["Local\\acpmf_physics"])


class SixDofApplyResult(unittest.TestCase):
    def test_apply_returns_what_the_rig_accepted(self):
        e = _engine(tempfile.mkdtemp())
        try:
            e._handle("rig", "knauf6", 0.0)
            st = e._handle("knauf6", {"order": ["sway", "surge", "heave", "pitch", "roll", "yaw"], "rate_hz": 250,
                                      "use": {}, "invert": {}}, 0.0)
            self.assertEqual(st["order"][:2], ["sway", "surge"])
            self.assertEqual(st["rate_hz"], 250)
        finally:
            e.flight.flush()
            e.sources.close()


if __name__ == "__main__":
    unittest.main()
