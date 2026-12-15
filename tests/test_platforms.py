"""Finding which launcher a game is installed through, and the pictures that launcher keeps (fake folders)."""
import base64
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from vektor.games import art as A, platforms as P
from vektor.platform import icons

PNG = icons.png_rgba(4, 4, bytes([10, 200, 40, 255]) * 16)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


class Launchers(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        env = {"VEKTOR_STEAM_ROOT": os.path.join(self.d, "steam"), "VEKTOR_EPIC_DATA": os.path.join(self.d, "epic"),
               "VEKTOR_XBOX_ROOTS": os.path.join(self.d, "XboxGames"), "VEKTOR_GOG_ROOT": os.path.join(self.d, "gog")}
        p = patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        P.forget()
        self.addCleanup(P.forget)

    def test_names_match_titles_and_editions_but_not_other_games(self):
        self.assertEqual(P.match("Assetto Corsa Competizione"), "acc")
        self.assertEqual(P.match("Assetto Corsa"), "ac")
        self.assertEqual(P.match("Forza Horizon 5 Premium Edition"), "fh5")
        self.assertEqual(P.match("Microsoft Flight Simulator 2024"), "msfs2024")
        self.assertEqual(P.match("Microsoft Flight Simulator"), "msfs2020")
        self.assertIsNone(P.match("Assetto Corsa Ultimate Pizza Racer"))
        self.assertIsNone(P.match(""))

    def test_steam_by_appmanifest(self):
        write(os.path.join(self.d, "steam", "steamapps", "appmanifest_244210.acf"), '"AppState" { "appid" "244210" }')
        write(os.path.join(self.d, "steam", "steamapps", "appmanifest_999.acf"), '"AppState" { "appid" "999" }')
        found = P.installed(refresh=True)
        self.assertEqual(set(found), {"ac"})
        self.assertEqual(found["ac"]["steam"]["appid"], 244210)

    def test_epic_manifest_and_catalogue_links(self):
        write(os.path.join(self.d, "epic", "Manifests", "x.item"),
              json.dumps({"DisplayName": "Assetto Corsa Competizione", "CatalogItemId": "abc", "InstallLocation": "D:\\ACC"}))
        cat = [{"id": "abc", "keyImages": [{"type": "DieselGameBox", "url": "https://cdn1.epicgames.com/h.jpg"},
                                            {"type": "DieselGameBoxLogo", "url": "https://cdn1.epicgames.com/l.png"}]}]
        write(os.path.join(self.d, "epic", "Catalog", "catcache.bin"), base64.b64encode(json.dumps(cat).encode()))
        e = P.installed(refresh=True)["acc"]["epic"]
        self.assertEqual(e["urls"], {"hero": "https://cdn1.epicgames.com/h.jpg", "logo": "https://cdn1.epicgames.com/l.png"})
        for u in e["urls"].values():
            self.assertIn(u.split("/")[2], A.ALLOWED_HOSTS)

    def test_xbox_app_tile_and_splash_from_the_game_folder(self):
        content = os.path.join(self.d, "XboxGames", "Forza Horizon 5", "Content")
        write(os.path.join(content, "MicrosoftGame.config"),
              '<Game><ShellVisuals DefaultDisplayName="Forza Horizon 5" Square150x150Logo="Images\\Tile.png" '
              'SplashScreenImage="Images\\Splash.png" StoreLogo="..\\..\\evil.png"/></Game>')
        write(os.path.join(content, "Images", "Tile.png"), PNG)
        write(os.path.join(content, "Images", "Splash.png"), PNG)
        x = P.installed(refresh=True)["fh5"]["xbox"]
        self.assertEqual(P.xbox_picture(x, "icon"), PNG)
        self.assertEqual(P.xbox_picture(x, "hero"), PNG)
        self.assertIsNone(P.xbox_picture(x, "logo"))
        with patch.object(icons, "steam_root", return_value=None):
            art = A.Art(tempfile.mkdtemp(), online=False)
            self.assertEqual(art.resolve("fh5", "hero")[2], "xbox app")
            self.assertEqual(art.resolve("fh5", "icon")[2], "xbox app")

    def test_gog_icon(self):
        g = os.path.join(self.d, "gog", "Wreckfest")
        write(os.path.join(g, "goggame-1234.info"), json.dumps({"gameId": "1234", "name": "Wreckfest"}))
        ico = b"\x00\x00\x01\x00" + b"\x00" * 60
        write(os.path.join(g, "goggame-1234.ico"), ico)
        x = P.installed(refresh=True)["wreckfest"]["gog"]
        self.assertEqual(P.gog_icon(x), ico)

    def test_nothing_installed_is_fine(self):
        self.assertEqual(P.installed(refresh=True), {})


if __name__ == "__main__":
    unittest.main()
