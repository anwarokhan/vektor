"""Display-only preferences (Drive layout, HUD options), the demo lap and the HUD/stream endpoints."""
import gzip
import json
import os
import shutil
import socket
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from vektor.core import demo_lap, ui_prefs
from vektor.core.recorder import Replay


class Prefs(unittest.TestCase):
    def test_layout_is_reduced_to_known_ids(self):
        out = ui_prefs.clean({"dashboard": {"order": ["values", "<script>", "platform", "values"], "hidden": ["scope", "x"],
                                            "size": {"platform": "big", "axes": "huge", "evil": "wide"},
                                            "values": ["speed", "BAD", "a" * 40, "g_lat"]}})["dashboard"]
        self.assertEqual(out["order"][:2], ["values", "platform"])
        self.assertEqual(sorted(out["order"]), sorted(ui_prefs.WIDGETS))
        self.assertEqual(out["hidden"], ["scope"])
        self.assertEqual(out["size"], {"platform": "big"})
        self.assertEqual(out["values"], ["speed", "g_lat"])

    def test_hud_options_are_bounded(self):
        h = ui_prefs.clean({"hud": {"opacity": 9, "scale": -3, "corner": "middle", "show": ["rig", "js"], "layout": "grid"}})["hud"]
        self.assertEqual((h["opacity"], h["scale"], h["corner"], h["show"], h["layout"]), (1.0, 0.5, "top-right", ["rig"], "row"))
        with self.assertRaises(ValueError):
            ui_prefs.clean({"hud": {"opacity": "lots"}})
        with self.assertRaises(ValueError):
            ui_prefs.clean({"dashboard": "nope"})
        self.assertIn("mode=stream", ui_prefs.query(h, "stream"))


class DemoLap(unittest.TestCase):
    def test_plausible_and_replayable(self):
        rows = demo_lap.rows()
        self.assertGreater(rows[-1][0], 60)
        brake = min(r[1] for r in rows)
        lat = max(abs(r[2]) for r in rows)
        vmax = max(r[7] for r in rows) * 3.6
        self.assertTrue(-1.7 < brake < -1.2 and 1.1 < lat < 1.6 and 200 < vmax < 280, (brake, lat, vmax))
        d = tempfile.mkdtemp()
        try:
            name = demo_lap.write(d)
            with gzip.open(os.path.join(d, name), "rt") as f:
                head = json.loads(f.readline())
            self.assertTrue(head["synthetic"])
            rp = Replay(os.path.join(d, name))
            s = rp.step(0.0)
            self.assertEqual(s.game, "replay")
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Endpoints(unittest.TestCase):
    def test_ui_hud_and_overlay(self):
        from vektor.core.engine import Engine
        from vektor.core.settings import Settings
        from vektor.games import sources
        from vektor.server.http import Server
        home = tempfile.mkdtemp()
        s = Settings(home)
        s.update(auto_connect=False)
        with patch.object(sources.UdpHub, "listen", autospec=True):
            e = Engine(s)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        srv = Server(e, port)
        srv.start()

        def post(path, body):
            req = urllib.request.Request(srv.url + path, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "X-Vektor": "1"})
            try:
                with urllib.request.urlopen(req, timeout=10) as f:
                    return f.status, json.load(f)
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read() or b"{}")
        try:
            before = {k: v for k, v in s.snapshot().items() if k not in ("dashboard", "hud")}
            st, j = post("api/ui", {"dashboard": {"hidden": ["gforce"]}, "intensity": 1.0, "port": "COM9"})
            self.assertEqual(st, 200)
            self.assertEqual(s.get("dashboard")["hidden"], ["gforce"])
            self.assertEqual({k: v for k, v in s.snapshot().items() if k not in ("dashboard", "hud")}, before)
            self.assertEqual(post("api/ui", {"dashboard": "x"})[0], 400)
            with patch("vektor.platform.overlay.open_hud", return_value=(False, "The in-game window needs Windows.")) as oh:
                st, j = post("api/hud", {"on": True, "opacity": 0.7, "corner": "bottom-left"})
            self.assertEqual(st, 200)
            self.assertFalse(j["result"]["open"])
            url = oh.call_args[0][0]
            self.assertTrue(url.startswith(f"http://127.0.0.1:{port}/overlay.html?mode=hud"))
            with urllib.request.urlopen(srv.url + "overlay.html") as f:
                csp = f.headers["Content-Security-Policy"]
                self.assertIn("frame-ancestors 'self'", csp)
                self.assertIn("connect-src 'self'", csp)
            with urllib.request.urlopen(srv.url) as f:
                self.assertIn("frame-ancestors 'none'", f.headers["Content-Security-Policy"])
            st, j = post("api/demo_lap", {})
            self.assertTrue(os.path.exists(os.path.join(e.rec_dir, j["result"])))
            sess = json.load(urllib.request.urlopen(srv.url + "api/session"))
            self.assertTrue(sess["ok"])
            self.assertEqual(json.load(urllib.request.urlopen(srv.url + "api/sessions"))["sessions"], [])
        finally:
            srv.stop()
            e.flight.flush()
            e.sources.close()
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class HudPanel(unittest.TestCase):
    def test_size_and_position_are_checked(self):
        from vektor.core import ui_prefs
        h = ui_prefs.clean({"hud": {"size": "l", "pos": [120, 80], "layout": "col"}})["hud"]
        self.assertEqual((h["size"], h["pos"], h["layout"]), ("l", [120, 80], "col"))
        h = ui_prefs.clean({"hud": {"size": "huge", "pos": ["x", 1]}})["hud"]
        self.assertEqual((h["size"], h["pos"], h["layout"]), ("m", None, "row"))
        h = ui_prefs.clean({"hud": {"pos": [True, 5]}})["hud"]
        self.assertIsNone(h["pos"])

    def test_panel_sizes(self):
        from vektor.platform import overlay
        self.assertEqual(overlay.size_for("row", "m"), (360, 180))
        self.assertEqual(overlay.size_for("col", "s"), (210, 220))
        self.assertEqual(overlay.size_for("bogus", "bogus"), (360, 180))
        self.assertFalse(overlay.moving())
        self.assertEqual(overlay._signed(0x80000000 | 0x10000000) < 0, True)

    def test_off_windows_it_says_so(self):
        import os
        from vektor.platform import overlay
        if os.name != "nt":
            ok, msg = overlay.open_hud("http://127.0.0.1:1/overlay.html", "/tmp")
            self.assertFalse(ok)
            self.assertIn("Windows", msg)
