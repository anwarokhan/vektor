"""The website's live rig demo is built from the app's own rig code."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SiteRigs(unittest.TestCase):
    def test_builds_every_rig(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "site_rigs.py"), d], check=True, capture_output=True)
            for f in ("rigmath.js", "rigview.js", "rigs.js"):
                self.assertTrue(os.path.getsize(os.path.join(d, "js", f)) > 1000, f)
            with open(os.path.join(d, "js", "rigs.js"), encoding="utf-8") as f:
                text = f.read()
            data = json.loads(text[text.index("=") + 1:].strip().rstrip(";"))
            ids = [r["id"] for r in data["rigs"]]
            self.assertEqual(ids[0], "4dof")
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(len(data["cad"]["legs"]), 6)
            for r in data["rigs"][1:]:
                self.assertEqual(r["cfg"]["kind"], "knauf6")

    def test_page_loads_the_demo(self):
        with open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8") as f:
            page = f.read()
        for s in ('src="js/rigmath.js"', 'src="js/rigview.js"', 'src="js/rigs.js"', "fonts/archivo.woff2", "beta"):
            self.assertIn(s, page)
        self.assertTrue(os.path.exists(os.path.join(ROOT, "site", "fonts", "OFL.txt")))


if __name__ == "__main__":
    unittest.main()
