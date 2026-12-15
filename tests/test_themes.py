"""The theme catalog: 20 finished themes, readable contrast, distinct safety colours, safe CSS."""
import colorsys
import unittest

from vektor.core import themes


def chroma(h):
    v = [int(h[i:i + 2], 16) for i in (1, 3, 5)]
    return (max(v) - min(v)) / 255


def hue(h):
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)[0] * 360


def hue_gap(a, b):
    d = abs(hue(a) - hue(b))
    return min(d, 360 - d)


class Catalog(unittest.TestCase):
    def setUp(self):
        self.cat = themes.load()

    def test_twenty_themes_with_the_original_first(self):
        ids = themes.ids()
        self.assertEqual(len(ids), 20)
        self.assertEqual(len(set(ids)), 20)
        self.assertEqual(ids[0], "vektor")
        self.assertEqual(self.cat["default"], "vektor")
        names = {t["name"] for t in self.cat["themes"]}
        for must in ("Vektor", "Black Orange", "Martini Racing", "Marlboro Racing"):
            self.assertIn(must, names)

    def test_text_is_readable_on_every_surface(self):
        for t in self.cat["themes"]:
            c = t["colors"]
            with self.subTest(theme=t["id"]):
                for fg in ("text", "mut", "dim"):
                    for bg in ("bg", "bg2", "panel", "panel2"):
                        self.assertGreaterEqual(themes.contrast(c[fg], c[bg]), 4.5, f"{fg} on {bg}")
                self.assertGreaterEqual(themes.contrast(c["accInk"], c["acc"]), 4.5, "text on primary buttons")
                for g in ("acc", "acc2"):
                    self.assertGreaterEqual(themes.contrast(c[g], c["panel"]), 3.0, f"{g} as a graphic")
                for st in ("ok", "warn", "danger"):
                    self.assertGreaterEqual(themes.contrast(t["state"][st], c["panel"]), 3.0, st)

    def test_caution_never_looks_like_the_accent(self):
        for t in self.cat["themes"]:
            for a in ("acc", "acc2"):
                col = t["colors"][a]
                if chroma(col) > 0.25:
                    with self.subTest(theme=t["id"], accent=a):
                        self.assertGreaterEqual(hue_gap(col, t["state"]["warn"]), 15)

    def test_safety_colours_stay_distinct_from_each_other(self):
        for t in self.cat["themes"]:
            st = t["state"]
            with self.subTest(theme=t["id"]):
                self.assertGreaterEqual(hue_gap(st["warn"], st["danger"]), 20)
                self.assertGreaterEqual(hue_gap(st["ok"], st["warn"]), 40)
                self.assertEqual(st["danger"], "#F43F5E", "STOP stays the same red everywhere")

    def test_css_has_every_theme_and_no_injection(self):
        css = themes.css()
        for tid in themes.ids():
            self.assertIn(f':root[data-theme="{tid}"]', css)
        self.assertNotIn("<", css)
        self.assertIn("--acc-rgb:", css)

    def test_unknown_or_missing_theme_falls_back(self):
        self.assertEqual(themes.valid("no-such-theme"), "vektor")
        self.assertEqual(themes.valid(None), "vektor")
        self.assertEqual(themes.valid("martini"), "martini")


if __name__ == "__main__":
    unittest.main()


class ServedTheme(unittest.TestCase):
    def test_saved_theme_is_in_the_first_paint_and_changes_nothing_else(self):
        import json
        import socket
        import tempfile
        import urllib.request
        from unittest.mock import patch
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
        try:
            base = srv.url
            before = {k: v for k, v in s.snapshot().items() if k != "ui_theme"}
            req = urllib.request.Request(base + "api/theme", data=json.dumps({"id": "martini"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Vektor": "1"})
            self.assertEqual(json.load(urllib.request.urlopen(req))["result"], "martini")
            page = urllib.request.urlopen(base).read().decode()
            self.assertIn('data-theme="martini"', page)
            after = {k: v for k, v in s.snapshot().items() if k != "ui_theme"}
            self.assertEqual(before, after)
            bad = urllib.request.Request(base + "api/theme", data=json.dumps({"id": "x\"><script>"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Vektor": "1"})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(bad)
            s.update(ui_theme="deleted-theme")               # an old or hand-edited value
            self.assertIn('data-theme="vektor"', urllib.request.urlopen(base).read().decode())
            css = urllib.request.urlopen(base + "themes.css")
            self.assertTrue(css.headers["Content-Type"].startswith("text/css"))
        finally:
            srv.stop()
            e.flight.flush()
            e.sources.close()
