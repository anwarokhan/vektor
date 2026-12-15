"""Game artwork resolution and the background downloader, offline, against a local stand-in for Steam."""
import http.server
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from vektor.games import art as A
from vektor.games import platforms
from vektor.platform import icons


def fallback(game, role):
    """What shows when nothing was fetched: included art where this build has it, else Vektor's drawing."""
    return "included" if A.included(game, role) else ("bundled" if A.bundled(game, role) else "name")

PNG = icons.png_rgba(4, 4, bytes([200, 40, 40, 255]) * 16)
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
HASH = "0123456789abcdef0123456789abcdef01234567"


class FakeSteam(http.server.ThreadingHTTPServer):
    def __init__(self):
        self.routes, self.hits = {}, []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(h):
                self.hits.append(h.path)
                key = h.path.split("?")[0]
                if key.startswith("/api"):
                    key = "/api"
                code, body = self.routes.get(key, (404, b"no"))
                h.send_response(code)
                h.send_header("Content-Length", str(len(body)))
                h.end_headers()
                h.wfile.write(body)
        super().__init__(("127.0.0.1", 0), H)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


def assets(appid, logo=True):
    a = {"asset_url_format": f"steam/apps/{appid}/${{FILENAME}}?t=1", "library_hero": f"{HASH}/library_hero.jpg",
         "community_icon": HASH}
    if logo:
        a["library_logo"] = f"{HASH}/logo.png"
    return json.dumps({"response": {"store_items": [{"appid": appid, "assets": a}]}}).encode()


class Artwork(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.steam = FakeSteam()
        self.addCleanup(self.steam.server_close)
        self.addCleanup(self.steam.shutdown)
        p = patch.object(icons, "steam_root", return_value=None)      # no Steam on this "PC"
        p.start()
        self.addCleanup(p.stop)
        self.where = {"ac": {"steam": {"appid": 244210}}}            # only AC is "installed", through Steam
        p = patch.object(platforms, "installed", side_effect=lambda refresh=False: self.where)
        p.start()
        self.addCleanup(p.stop)
        for d in (icons._misses, icons._online_misses):               # icon lookups remember misses for a minute
            m = patch.dict(d, clear=True)
            m.start()
            self.addCleanup(m.stop)

    def art(self, online=True):
        b = self.steam.base
        return A.Art(self.home, online=online, api=b + "/api", cdn=b + "/cdn/", community=b + "/community/",
                     allowed={"127.0.0.1"})

    def serve_ac(self, hero=JPG, logo=PNG, icon=JPG, api=True):
        r = self.steam.routes
        if api:
            r["/api"] = (200, assets(244210))
        r[f"/cdn/steam/apps/244210/{HASH}/library_hero.jpg"] = (200, hero) if hero is not None else (404, b"")
        r[f"/cdn/steam/apps/244210/{HASH}/logo.png"] = (200, logo) if logo is not None else (404, b"")
        r[f"/community/244210/{HASH}.jpg"] = (200, icon) if icon is not None else (404, b"")

    def test_cold_offline_launch_shows_shipped_art_or_drawings(self):
        a = self.art(online=False)
        rep = a.report()
        self.assertEqual(len(rep["games"]), 7)
        self.assertEqual(rep["catalogue"], len(A.GAMES))
        for g, roles in rep["games"].items():
            for role in A.ROLES:
                self.assertEqual(roles[role]["source"], fallback(g, role), (g, role))
                self.assertGreater(roles[role]["bytes"], 200)
        self.assertEqual(a.want(), 0, "offline never queues downloads")
        self.assertEqual(self.steam.hits, [])

    def test_shipped_art_is_only_what_publishers_allow_and_is_on_record(self):
        import hashlib
        a = self.art(online=False)
        with open(os.path.join(A.UI_ASSETS, "sources.json"), encoding="utf-8") as f:
            src = json.load(f)["games"]
        shipped = {g for g in A.GAMES if any(A.included(g, r) for r in A.ROLES)}
        if not A.PERSONAL:
            # the public build: publisher art only where the publisher's terms allow shipping it
            self.assertEqual(shipped, set(A.SHIPPABLE))
        self.assertLessEqual(shipped, set(src))
        for g in shipped:
            for name, rec in src[g]["files"].items():
                with open(os.path.join(A.UI_ASSETS, g, name), "rb") as f:
                    blob = f.read()
                self.assertEqual(hashlib.sha256(blob).hexdigest()[:16], rec["sha256"], (g, name))
                self.assertTrue(rec["from"].startswith("https://shared.fastly.steamstatic.com/"), (g, name))
        for g in A.GAMES:
            for role in A.ROLES:                      # every role answers, a picture or the game's name
                data, mime, how = a.resolve(g, role)
                self.assertIn(how, ("included", "bundled", "name"), (g, role))
                self.assertGreater(len(data), 100)

    def test_games_without_support_never_look_for_program_icons(self):
        a = self.art(online=False)
        with patch.object(icons, "icon", side_effect=AssertionError("looked for an installed game")):
            self.assertEqual(a.resolve("dcs", "icon")[2], fallback("dcs", "icon"))
        self.assertEqual(a.resolve("f124", "icon")[2], "name")      # its Steam icon shows the drivers, so none is included
        self.assertIn(b"F124", a.resolve("f124", "icon")[0])

    def test_successful_fetch_caches_official_art(self):
        self.serve_ac()
        got = self.art().fetch("ac")
        self.assertEqual(sorted(got), ["hero", "icon", "logo"])
        a2 = self.art(online=False)                  # a restart, offline: the cache still serves it
        for role in A.ROLES:
            data, mime, src = a2.resolve("ac", role)
            self.assertEqual(src, "official", role)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "art", "ac", "meta.json")))

    def test_bad_pictures_are_never_cached(self):
        for bad in (b"", b"<!DOCTYPE html><html>not an image</html>", b"GIF8"):
            with self.subTest(bad=bad[:12]):
                shutil.rmtree(os.path.join(self.home, "art"), True)
                self.serve_ac(hero=bad, logo=bad, icon=bad)
                a = self.art()
                self.assertEqual(a.fetch("ac"), {})
                self.assertEqual(a.resolve("ac", "hero")[2], fallback("ac", "hero"))
                self.assertFalse(a.status["ac"]["ok"])

    def test_one_missing_role_does_not_stop_the_others(self):
        self.serve_ac(logo=None)
        a = self.art()
        got = a.fetch("ac")
        self.assertEqual(sorted(got), ["hero", "icon"])
        self.assertEqual(a.resolve("ac", "logo")[2], fallback("ac", "logo"))
        self.assertEqual(a.resolve("ac", "hero")[2], "official")

    def test_failed_refresh_keeps_working_cache(self):
        self.serve_ac()
        a = self.art()
        a.fetch("ac")
        before = a.resolve("ac", "hero")[0]
        self.steam.routes.clear()                    # Steam is down now
        self.assertEqual(a.fetch("ac"), {})
        self.assertEqual(a.resolve("ac", "hero"), (before, "image/jpeg", "official"))

    def test_api_missing_falls_back_to_plain_cdn_names(self):
        self.steam.routes["/cdn/steam/apps/244210/library_hero.jpg"] = (200, JPG)
        got = self.art().fetch("ac")
        self.assertEqual(sorted(got), ["hero"])

    def test_hosts_size_and_damaged_cache(self):
        a = self.art()
        with self.assertRaises(ValueError):
            a._download("https://evil.example.com/x.jpg")
        big = JPG + b"\x00" * (A.MAX_BYTES + 10)
        self.steam.routes["/big"] = (200, big)
        with self.assertRaises(ValueError):
            a._download(self.steam.base + "/big")
        d = os.path.join(self.home, "art", "ac")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "hero.jpg"), "wb") as f:
            f.write(b"<html>truncated</html>")
        self.assertEqual(a.resolve("ac", "hero")[2], fallback("ac", "hero"), "a damaged cache file is ignored")

    def test_custom_icon_wins_and_removing_it_falls_back(self):
        self.serve_ac()
        a = self.art()
        a.fetch("ac")
        src = os.path.join(self.home, "mine.png")
        with open(src, "wb") as f:
            f.write(PNG)
        icons.set_custom("ac", os.path.join(self.home, "icons"), src)
        self.assertEqual(a.resolve("ac", "icon")[2], "custom")
        self.assertEqual(a.resolve("ac", "hero")[2], "official", "a custom icon leaves the hero alone")
        icons.clear_custom("ac", os.path.join(self.home, "icons"))
        self.assertEqual(a.resolve("ac", "icon")[2], "official")

    def test_steam_library_cache_is_used_when_present(self):
        steam = tempfile.mkdtemp()
        lib = os.path.join(steam, "appcache", "librarycache", "805550", "abc")
        os.makedirs(lib)
        with open(os.path.join(lib, "library_hero.jpg"), "wb") as f:
            f.write(JPG)
        with patch.object(icons, "steam_root", return_value=steam):
            self.assertEqual(self.art(online=False).resolve("acc", "hero")[2], "steam library")

    def test_games_you_dont_have_are_never_fetched(self):
        self.where = {}
        self.serve_ac()
        a = self.art()
        self.assertEqual(a.want(), 0)
        self.assertEqual(a.fetch("ac"), {})
        self.assertEqual(self.steam.hits, [])

    def test_epic_art_comes_from_the_launchers_own_links(self):
        b = self.steam.base
        self.steam.routes["/epic/hero.jpg"] = (200, JPG)
        self.steam.routes["/epic/logo.png"] = (200, PNG)
        self.where = {"acc": {"epic": {"urls": {"hero": b + "/epic/hero.jpg", "logo": b + "/epic/logo.png"}}}}
        a = self.art()
        self.assertEqual(sorted(a.fetch("acc")), ["hero", "logo"])
        self.assertEqual(a.resolve("acc", "hero")[2], "official")
        self.where["acc"]["epic"]["urls"]["icon"] = "https://evil.example.com/x.jpg"
        a.fetch("acc")
        self.assertIn("icon", " ".join(a.status["acc"]["errors"]))

    def test_unknown_names_are_refused(self):
        a = self.art(online=False)
        for g, r in (("../x", "icon"), ("ac", "../../settings"), ("ac", "banner")):
            with self.assertRaises(ValueError):
                a.resolve(g, r)

    def test_worker_pauses_while_armed_and_queues_each_game_once(self):
        self.serve_ac()
        a = self.art()
        armed = {"v": True}
        a.busy = lambda: armed["v"]
        with patch.object(A.time, "sleep", side_effect=lambda s: armed.update(v=False)):
            n = a.want()
            self.assertEqual(n, 1, "only installed games are fetched")
            self.assertEqual(a.want(), 0, "already queued")
            a.worker.join(10)
        self.assertEqual(a.resolve("ac", "hero")[2], "official")


if __name__ == "__main__":
    unittest.main()
