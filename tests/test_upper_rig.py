"""The upper rig: its centre of mass, where it's mounted on the platform, and telling it apart from the rest
of an imported model. None of it may change motion: positions, spacing and legs stay as they were."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import cadgen  # noqa: E402
from test_cad import Library  # noqa: E402

from vektor.cad import importer, service  # noqa: E402
from vektor.core import rigs_config as RC  # noqa: E402


class Cockpit(unittest.TestCase):
    def test_centring_on_the_centre_of_mass_places_it_over_the_platform(self):
        c = RC.clean_cockpit({"com_forward": 120, "com_side": -10, "com_height": 300, "mount": "com"})
        self.assertEqual((c["forward"], c["side"]), (-120.0, 10.0))
        self.assertEqual(RC.balance(c), {"ahead_mm": 0.0, "left_mm": 0.0})

    def test_centring_needs_a_centre_of_mass(self):
        with self.assertRaises(ValueError):
            RC.clean_cockpit({"mount": "com"})
        with self.assertRaises(ValueError):
            RC.clean_cockpit({"mount": "upside down"})

    def test_entered_and_model_placements_are_kept_as_given(self):
        for mount in ("manual", "model"):
            c = RC.clean_cockpit({"forward": 250, "side": 15, "com_forward": 40, "com_side": 0, "mount": mount})
            self.assertEqual((c["forward"], c["side"], c["mount"]), (250.0, 15.0, mount))

    def test_blank_centre_of_mass_is_unknown_and_values_stay_in_range(self):
        c = RC.clean_cockpit({"com_forward": "", "com_side": None, "com_height": 99999, "length": 1e9})
        self.assertIsNone(c["com_forward"])
        self.assertIsNone(c["com_side"])
        self.assertEqual(c["com_height"], 2000.0)
        self.assertEqual(c["length"], 3500.0)
        self.assertIsNone(RC.balance(c))
        with self.assertRaises(ValueError):
            RC.clean_cockpit({"com_forward": float("nan")})

    def test_sfx4_balance_reports_the_weight_on_the_front_and_left(self):
        c = RC.clean_cockpit({"forward": 100, "side": 0, "com_forward": 50, "com_side": -67.5})
        b = RC.balance(c, {"length": 1000.0, "width": 675.0})
        self.assertEqual((b["ahead_mm"], b["front_pct"], b["left_pct"]), (150.0, 65.0, 40.0))

    def test_the_sfx4_frame_never_touches_the_actuator_geometry(self):
        plain = RC.clean_sfx4_layout({})
        with_frame = RC.clean_sfx4_layout({"cockpit": {"com_forward": 80, "com_side": 0, "mount": "com"}})
        self.assertEqual(plain["positions"], with_frame["positions"])
        self.assertEqual(RC.sfx4_spacing(plain), RC.sfx4_spacing(with_frame))
        self.assertEqual(with_frame["cockpit"]["forward"], -80.0)
        self.assertNotIn("cockpit", plain)

    def test_the_hexapod_cockpit_never_touches_the_legs(self):
        a = RC.clean_hex_layout({"preset": "custom", "params": dict(RC.HEX_PARAMS)})
        b = RC.clean_hex_layout({"preset": "custom", "params": dict(RC.HEX_PARAMS),
                                 "cockpit": {"com_forward": 300, "com_side": 20, "mount": "com"}})
        self.assertEqual(a["params"], b["params"])
        self.assertEqual(RC.hex_legs(a["params"]), RC.hex_legs(b["params"]))


class Parts(unittest.TestCase):
    def setUp(self):
        import tempfile
        import shutil
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_sfx4_parts_are_sorted_and_the_upper_rig_measured(self):
        r = importer.propose(self.write("sfx.step", cadgen.sfx4()))
        kinds = {g["name"]: g["kind"] for g in r["groups"]}
        self.assertEqual(kinds, {"Seat": "upper", "Cockpit frame": "upper", "Floor": "base", "SFX-100 actuator": "motion"})
        up = r["forward_options"][0]["upper"]
        self.assertEqual((up["length"], up["width"], up["forward"], up["side"]), (1600.0, 720.0, 150.0, 0.0))
        self.assertEqual(up["mount"], "model")
        self.assertLess(up["com_forward"], 0, "the seat sits behind the frame's middle, so the mass does too")
        self.assertGreater(up["com_height"], 0)

    def test_hexapod_platform_and_upper_rig_are_told_apart(self):
        text, _ = cadgen.hexapod()
        r = importer.propose(self.write("hex.step", text))
        kinds = {(g["name"], g["kind"]) for g in r["groups"]}
        self.assertIn(("Top plate", "platform"), kinds)
        self.assertIn(("Base plate", "base"), kinds)
        self.assertFalse(any(k == "upper" for _, k in kinds))
        self.assertIsNone(r["forward_options"][0]["upper"], "no upper rig in the model: nothing to place it by")
        text, _ = cadgen.hexapod(cockpit=True)
        r = importer.propose(self.write("hex2.step", text))
        kinds = {g["name"]: g["kind"] for g in r["groups"]}
        self.assertEqual((kinds["Upper frame"], kinds["Seat"], kinds["Top plate"]), ("upper", "upper", "platform"))
        best = min(r["forward_options"], key=lambda o: abs(o["upper"]["width"] - 600))
        self.assertAlmostEqual(abs(best["upper"]["forward"]), 200.0, delta=1)
        self.assertAlmostEqual(best["upper"]["length"], 1400.0, delta=1)


class Saving(Library):
    def test_model_placement_is_kept_and_parts_can_be_re_sorted(self):
        p = self.propose(cadgen.sfx4(), "sfx.step")
        service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX auto", "stroke": 100})
        seat = [g["id"] for g in p["groups"] if g["name"] == "Seat"]
        service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX seat only", "stroke": 100, "upper_groups": seat})
        service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX none", "stroke": 100, "upper_groups": []})
        rigs = {r["name"]: r["data"] for r in self.e.garage()["rigs"]}
        auto, seat_only, none = (rigs[n]["sfx4_layout"] for n in ("SFX auto", "SFX seat only", "SFX none"))
        self.assertEqual(auto["cockpit"]["mount"], "model")
        self.assertEqual(auto["cockpit"]["length"], 1600.0)
        self.assertLess(seat_only["cockpit"]["length"], auto["cockpit"]["length"])
        self.assertNotIn("cockpit", none)
        self.assertEqual(auto["positions"], none["positions"], "the upper rig never moves the actuators")
        with self.assertRaises(ValueError):
            service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX bad", "upper_groups": ["g999"]})

    def test_hexapod_model_cockpit_is_saved_with_its_centre_of_mass(self):
        text, _ = cadgen.hexapod(cockpit=True)
        p = self.propose(text, "hex.step")
        i = min(range(len(p["forward_options"])), key=lambda k: abs(p["forward_options"][k]["upper"]["width"] - 600))
        service.save(self.e, {"id": p["id"], "option": i, "name": "Hex cockpit"})
        ck = {r["name"]: r["data"] for r in self.e.garage()["rigs"]}["Hex cockpit"]["hex_layout"]["cockpit"]
        self.assertEqual(ck["mount"], "model")
        self.assertAlmostEqual(ck["length"], 1400.0, delta=1)
        self.assertIsNotNone(ck["com_forward"])
        self.assertGreater(ck["height"], 0)

    def test_state_reports_the_balance_once_a_centre_of_mass_is_known(self):
        self.assertIsNone(self.e._balance(self.e.settings.snapshot()))
        self.e._handle("sfx4_layout", {"cockpit": {"forward": 95, "side": 0, "com_forward": -95, "com_side": 0}}, 0.0)
        b = self.e._balance(self.e.settings.snapshot())
        self.assertEqual((b["ahead_mm"], b["front_pct"]), (0.0, 50.0))


if __name__ == "__main__":
    unittest.main()
