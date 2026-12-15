"""Upper rigs part by part from CAD (vektor/cad/upper.py): profile, monitors and their stand, fittings, and an
upper rig imported on its own."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import cadgen  # noqa: E402

from vektor.cad import importer, upper as U  # noqa: E402
from vektor.cad.step import _fix_codepage  # noqa: E402
from vektor.core import rigs_config as RC, upper_models  # noqa: E402


def propose(text, name="rig.step"):
    d = tempfile.mkdtemp()
    path = os.path.join(d, name)
    with open(path, "w") as f:
        f.write(text)
    return importer.propose(path)


class Sections(unittest.TestCase):
    def test_standard_profile_sections(self):
        self.assertEqual(U.std_section(40, 40), (40.0, 1, 1))
        self.assertEqual(U.std_section(80.4, 40), (40.0, 2, 1))
        self.assertEqual(U.std_section(20, 40)[0], 20.0)
        self.assertIsNotNone(U.std_section(160, 40))
        self.assertIsNone(U.std_section(49.1, 49.1))           # a 40 x 40 turned in its sketch: measured on its corners
        self.assertIsNone(U.std_section(55, 33))

    def test_turned_section_is_measured_true(self):
        import math
        a = math.radians(22.5)
        sq = [(x, y) for x in (-20, 20) for y in (-20, 20)]
        turned = [(x * math.cos(a) - y * math.sin(a) + 5, x * math.sin(a) + y * math.cos(a) - 3) for x, y in sq]
        w, h, ang, c = U.min_rect(turned)
        self.assertAlmostEqual(w, 40, places=3)
        self.assertAlmostEqual(h, 40, places=3)
        self.assertAlmostEqual(c[0], 5, places=3)
        self.assertAlmostEqual(c[1], -3, places=3)


class Names(unittest.TestCase):
    def test_code_page_names_are_read(self):
        self.assertEqual(_fix_codepage("µ×¼Ü"), "底架")
        self.assertEqual(_fix_codepage("Âñå ïåäàëè v2"), "Все педали v2")
        for s in ("Rally Handbrake", "Sólido3", "Café crème", "Model Monitor:1"):
            self.assertEqual(_fix_codepage(s), s)


class UpperOnly(unittest.TestCase):
    def test_upper_rig_on_its_own(self):
        p = propose(cadgen.upper_rig())
        self.assertTrue(p["ok"], p.get("error"))
        self.assertEqual(p["kind"], "upper")
        o = p["forward_options"][0]
        self.assertTrue(o["extrusion"])
        # forward is from the seat to the pedals: the pedals end up ahead (+z), the seat behind
        items = [it for its in o["model_at"].values() for it in its]
        by = {it.get("k"): it for it in items if it["t"] == "box"}
        self.assertGreater(by["pedals"]["c"][2], by["seat"]["c"][2])
        self.assertGreater(by["seat"]["c"][1], 0)          # up is up
        # the monitors and their bar are one group to show or hide; the frame isn't part of it
        screens = [g for g in p["groups"] if g["screens"]]
        self.assertTrue(screens)
        names = {g["name"] for g in screens}
        self.assertTrue(any("Monitor" in n for n in names))
        self.assertFalse(any("8040" in n or "cross" in n for n in names))
        bars = [it for it in items if it["t"] == "bar" and it.get("g") != "screens"]
        self.assertEqual(len(bars), 2 + 4 + 2 + 1)
        self.assertEqual(sorted({(b["w"], b["h"]) for b in bars} | {(b["h"], b["w"]) for b in bars}), [(40.0, 40.0), (40.0, 80.0), (80.0, 40.0)])
        m = U.assemble(items, True, "x")
        # the frame's size comes from the profile only (monitors are wider, the seat sits on it)
        self.assertAlmostEqual(m["size"]["width"], 600, delta=2)
        self.assertAlmostEqual(m["size"]["length"], 1400, delta=2)
        self.assertTrue(m["screens"])

    def test_upper_only_goes_onto_a_rig(self):
        from vektor.core.engine import Engine
        from vektor.core.settings import Settings
        from vektor.cad import service
        home = tempfile.mkdtemp()
        e = Engine(Settings(home))
        res = service.import_bytes(home, "upper.step", _stream(cadgen.upper_rig()), len(cadgen.upper_rig().encode()))
        self.assertEqual(res["kind"], "upper")
        # run the engine's action queue by hand: save waits for it
        import threading
        out = {}
        t = threading.Thread(target=lambda: out.update(r=service.save(e, {"id": res["id"], "option": 0, "target": "Default"})))
        t.start()
        for _ in range(200):
            e._tick(0.0, 0.01)
            t.join(0.01)
            if not t.is_alive():
                break
        self.assertIn("r", out)
        lay = e.rig_profiles.get("Default")
        key = "sfx4_layout" if lay.get("rig") == "sfx4" else "hex_layout"
        ck = lay[key]["cockpit"]
        self.assertRegex(ck["model"], r"^[0-9a-f]{12}$")
        m = upper_models.load(home, ck["model"])
        self.assertTrue(m and m["extrusion"] and m["screens"])
        self.assertAlmostEqual(ck["width"], 600, delta=2)
        self.assertEqual(e.settings.get(key)["cockpit"]["model"], ck["model"])     # it's the rig in use, so it shows now
        # the standard upper rig again: the model is dropped
        self.assertNotIn("model", RC.clean_cockpit({"model": None}, ck))
        with self.assertRaises(ValueError):
            RC.clean_cockpit({"model": "../../etc"}, ck)


def _stream(text):
    import io
    return io.BytesIO(text.encode())


class FullRig(unittest.TestCase):
    def test_hexapod_with_upper_rig_keeps_working(self):
        text, legs = cadgen.hexapod(cockpit=True)
        p = propose(text)
        self.assertTrue(p["ok"])
        self.assertEqual(p["kind"], "knauf6")
        o = p["forward_options"][0]
        self.assertIn("model_at", o)


if __name__ == "__main__":
    unittest.main()
