"""CAD import: reading STEP assemblies, recognising the rig, the Garage library and the upload endpoint.

Everything here is offline: synthetic models written by tests/cadgen.py, a temporary settings folder, no
serial ports. Saving an import never activates it."""
import json
import math
import os
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
import cadgen  # noqa: E402

from vektor.cad import importer, service, step  # noqa: E402
from vektor.core import rigs_config as RC  # noqa: E402


def write(folder, name, text):
    p = os.path.join(folder, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class StepReader(Tmp):
    def test_assembly_placements_and_units(self):
        w = cadgen.StepWriter()
        w.box("Block", [100, 200, 300], [[0, 1, 0], [-1, 0, 0], [0, 0, 1]], [50, 20, 10])
        occ = [o for o in step.parts(step.Step(w.text())) if o["depth"] == 1]
        self.assertEqual(len(occ), 1)
        c, axes, half = step.world_box(occ[0])
        for a, b in zip(c, [100, 200, 300]):
            self.assertAlmostEqual(a, b, places=3)
        self.assertEqual(sorted(round(h) for h in half), [10, 20, 50])
        # the 100 mm side runs along world Y
        long_axis = axes[max(range(3), key=lambda i: half[i])]
        self.assertAlmostEqual(abs(long_axis[1]), 1.0, places=6)

    def test_inch_files_come_back_in_millimetres(self):
        w = cadgen.StepWriter("(CONVERSION_BASED_UNIT('INCH',#1)LENGTH_UNIT()NAMED_UNIT(*))")
        w.box("Block", [1, 2, 3], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [1, 1, 1])
        st = step.Step(w.text())
        self.assertEqual(st.scale, 25.4)
        c, _, half = step.world_box([o for o in step.parts(st) if o["depth"] == 1][0])
        self.assertAlmostEqual(c[2], 76.2, places=3)
        self.assertAlmostEqual(half[0], 25.4, places=3)

    def test_not_a_step_file(self):
        with self.assertRaises(step.StepError):
            step.Step("solid cube\nendsolid\n")


class Hexapods(Tmp):
    def check_rotary(self, res, p):
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["kind"], "knauf6")
        self.assertEqual(res["subtype"], "rotary")
        s = res["summary"]
        self.assertAlmostEqual(s["rod_length_mm"], p["rod_length"], delta=1.0)
        self.assertAlmostEqual(s["arm_length_mm"], p["arm_length"], delta=2.0)
        self.assertGreaterEqual(res["confidence"], 0.8)
        fit = res["forward_options"][0]["fit"]
        self.assertAlmostEqual(fit["pivot_height"], p["pivot_height"], delta=3.0)
        self.assertAlmostEqual(fit["base_radius"], p["base_radius"], delta=3.0)
        self.assertAlmostEqual(fit["top_radius"], p["top_radius"], delta=3.0)
        self.assertAlmostEqual(fit["top_angle"], p["top_angle"], delta=1.0)
        self.assertAlmostEqual(fit["base_angle"], p["base_angle"], delta=1.0)
        self.assertEqual(fit["arm_dir"], p["arm_dir"])
        for o in res["forward_options"]:
            self.assertEqual(len(o["legs"]), 6)
            for L in o["legs"]:
                self.assertTrue(L["rotary"])
                self.assertAlmostEqual(math.dist(L["lower"], L["upper"]), p["rod_length"], delta=1.0)
                self.assertAlmostEqual(sum(a * a for a in L["axis"]), 1.0, places=4)
                self.assertAlmostEqual(L["axis"][1], 0.0, delta=0.01)          # shafts are horizontal
            RC.clean_hex_layout({"preset": "imported", "legs": o["legs"]})     # saves without complaint

    def test_rotary_hexapod_z_up(self):
        text, _ = cadgen.hexapod()
        self.check_rotary(importer.propose(write(self.dir, "hex.step", text)), cadgen.ROTARY)

    def test_rotary_hexapod_y_up_like_fusion(self):
        text, _ = cadgen.hexapod(up="y")
        self.check_rotary(importer.propose(write(self.dir, "hex.step", text)), cadgen.ROTARY)

    def test_full_rig_with_a_big_upper_rig_stays_upright(self):
        # the upper rig's plates are bigger than the base: up must still come from the platform, not them
        for up in ("y", "z"):
            text, _ = cadgen.hexapod(up=up, cockpit=True, big_upper=True)
            self.check_rotary(importer.propose(write(self.dir, "hex.step", text)), cadgen.ROTARY)

    def test_unnamed_parts_still_work(self):
        text, _ = cadgen.hexapod(named=False)
        res = importer.propose(write(self.dir, "hex.step", text))
        self.assertTrue(res["ok"], res.get("error"))
        self.assertAlmostEqual(res["summary"]["rod_length_mm"], cadgen.ROTARY["rod_length"], delta=1.0)

    def test_arms_pointing_inwards(self):
        p = dict(cadgen.ROTARY, arm_dir="in", base_radius=420.0, base_angle=34.0, top_radius=330.0)
        text, _ = cadgen.hexapod(p)
        self.check_rotary(importer.propose(write(self.dir, "hex.step", text)), p)

    def test_linear_hexapod(self):
        text, _ = cadgen.hexapod(cadgen.LINEAR)
        res = importer.propose(write(self.dir, "lin.step", text))
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["subtype"], "linear")
        self.assertAlmostEqual(res["summary"]["rod_length_mm"], cadgen.LINEAR["rod_length"], delta=1.0)
        self.assertIsNone(res["summary"]["arm_length_mm"])
        self.assertTrue(all(not L["rotary"] for L in res["forward_options"][0]["legs"]))

    def test_forward_choices_turn_the_rig_not_its_size(self):
        text, _ = cadgen.hexapod()
        res = importer.propose(write(self.dir, "hex.step", text))
        heights = {round(sum(L["upper"][1] for L in o["legs"]) / 6, 1) for o in res["forward_options"]}
        self.assertEqual(len(heights), 1)
        self.assertGreaterEqual(len(res["forward_options"]), 2)


class Sfx4(Tmp):
    def test_four_actuators(self):
        res = importer.propose(write(self.dir, "sfx.step", cadgen.sfx4()))
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["kind"], "sfx4")
        self.assertAlmostEqual(res["summary"]["front_to_rear_mm"], 1000, delta=1)
        self.assertAlmostEqual(res["summary"]["left_to_right_mm"], 600, delta=1)
        self.assertAlmostEqual(res["summary"]["casing_length_mm"], 430, delta=1)
        self.assertEqual(res["stroke"], 100)
        lay = RC.clean_sfx4_layout(res["forward_options"][0]["sfx4_layout"])
        sp = RC.sfx4_spacing(lay)
        self.assertAlmostEqual(sp["length"], 1000, delta=1)
        self.assertAlmostEqual(sp["width"], 600, delta=1)
        self.assertIsNone(sp["warning"])
        turned = RC.clean_sfx4_layout(res["forward_options"][1]["sfx4_layout"])
        self.assertEqual(turned["positions"]["fl"], [-lay["positions"]["rr"][0], -lay["positions"]["rr"][1]])

    def test_stroke_not_in_the_model_is_a_warning(self):
        res = importer.propose(write(self.dir, "sfx.step", cadgen.sfx4(stroke_in_name=False)))
        self.assertTrue(res["ok"])
        self.assertTrue(any("stroke" in w.lower() for w in res["warnings"]))


class Refusals(Tmp):
    def test_formats_that_need_their_own_program(self):
        for ext in (".f3d", ".sldasm", ".stl", ".iges"):
            res = importer.propose(write(self.dir, "rig" + ext, "x"))
            self.assertFalse(res["ok"])
            self.assertIn("STEP", res["error"])

    def test_model_without_a_rig(self):
        w = cadgen.StepWriter()
        w.box("Desk", [0, 0, 700], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [800, 400, 20])
        res = importer.propose(write(self.dir, "desk.step", w.text()))
        self.assertFalse(res["ok"])
        self.assertIn("Desk", res["found"])

    def test_json_from_somewhere_else(self):
        res = importer.propose(write(self.dir, "x.json", json.dumps({"format": "other"})))
        self.assertFalse(res["ok"])

    def test_bad_imported_legs_are_refused(self):
        legs = [{"pivot": [0, 0, 0], "lower": [0, 0, 0], "upper": [0, 300, 0], "rotary": False}] * 5
        with self.assertRaises(ValueError):
            RC.clean_hex_layout({"preset": "imported", "legs": legs})
        legs = [{"pivot": [0, 0, 0], "lower": [0, float("nan"), 0], "upper": [0, 300, 0]}] * 6
        with self.assertRaises(ValueError):
            RC.clean_hex_layout({"preset": "imported", "legs": legs})


class FusionExport(Tmp):
    def test_vektor_cad_json_with_ball_joints(self):
        legs = cadgen.hex_legs(cadgen.ROTARY)
        occ, joints = [], []
        I = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]

        def put(name, c, half, M=None):
            M = M or [row[:] for row in I]
            M[0][3], M[1][3], M[2][3] = c
            occ.append({"name": name, "component": name, "depth": 1, "transform": M,
                        "bbox_min": [-h for h in half], "bbox_max": list(half)})
        put("Base", [0, 0, 6], [520, 520, 6])
        put("Top", [0, 0, legs[0]["upper"][2] + 30], [460, 460, 8])
        for i, L in enumerate(legs):
            d = cadgen.unit([L["lower"][k] - L["pivot"][k] for k in range(3)])
            ax = L["axis"]
            side = cadgen.cross(ax, d)
            M = [[d[0], side[0], ax[0], 0], [d[1], side[1], ax[1], 0], [d[2], side[2], ax[2], 0], [0, 0, 0, 1]]
            mid = [(L["pivot"][k] + L["lower"][k]) / 2 for k in range(3)]
            put("Crank arm", mid, [175 / 2 + 15, 15, 6], M)
            joints += [{"name": f"low{i}", "type": "ball", "origin": L["lower"]},
                       {"name": f"up{i}", "type": "ball", "origin": L["upper"]}]
        data = {"format": "vektor-cad", "version": 1, "units": "mm", "occurrences": occ, "joints": joints}
        res = importer.propose(write(self.dir, "rig.vektor-cad.json", json.dumps(data)))
        self.assertTrue(res["ok"], res.get("error"))
        self.assertAlmostEqual(res["summary"]["rod_length_mm"], 320, delta=1.0)
        self.assertEqual(res["subtype"], "rotary")


def engine(home):
    from vektor.core.engine import Engine
    from vektor.core.settings import Settings
    from vektor.games import sources
    s = Settings(home)
    s.update(auto_connect=False)
    with patch.object(sources.UdpHub, "listen", autospec=True):
        return Engine(s)


class Library(Tmp):
    def setUp(self):
        super().setUp()
        self.e = engine(self.dir)
        self.e.do = lambda kind, v=None, wait=False, timeout=3.0: self.e._handle(kind, v, 0.0)

    def tearDown(self):
        self.e.flight.flush()
        self.e.sources.close()
        super().tearDown()

    def propose(self, text, name):
        with open(write(self.dir, name, text), "rb") as f:
            n = os.path.getsize(f.name)
            return service.import_bytes(self.dir, name, f, n)

    def test_import_saves_a_rig_without_using_it(self):
        before = self.e.settings.snapshot()
        text, _ = cadgen.hexapod()
        p = self.propose(text, "My hexapod.step")
        self.assertTrue(p["ok"], p.get("error"))
        out = service.save(self.e, {"id": p["id"], "option": 1, "name": "Hex A"})
        self.assertIn("Hex A", out["names"])
        self.assertEqual(self.e.settings.snapshot(), before)               # nothing about the active rig changed
        g = {r["name"]: r for r in self.e.garage()["rigs"]}
        self.assertEqual(g["Hex A"]["meta"]["source"], "cad")
        self.assertEqual(g["Hex A"]["meta"]["file"], "My hexapod.step")
        self.assertEqual(g["Hex A"]["data"]["hex_layout"]["preset"], "imported")
        with self.assertRaises(ValueError):                                 # names are unique unless you say so
            service.save(self.e, {"id": p["id"], "option": 0, "name": "Hex A"})
        service.save(self.e, {"id": p["id"], "option": 0, "name": "Hex A", "overwrite": True})

    def test_imported_sfx4_needs_calibrating_before_it_can_arm(self):
        p = self.propose(cadgen.sfx4(), "sfx.step")
        service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX B", "stroke": 150})
        d = {r["name"]: r for r in self.e.garage()["rigs"]}["SFX B"]["data"]
        self.assertFalse(d["sfx4_config"]["calibrated"])
        self.assertEqual(d["sfx4_config"]["travel"], 150)
        self.assertAlmostEqual(d["sfx4_config"]["length"], 1000, delta=1)
        from vektor.rigs.sfx4 import config_from
        c = config_from(d["sfx4_config"])
        c.validate()                                       # a valid calibration, motion amounts at the defaults
        self.assertEqual((c.heave, c.roll, c.pitch, c.max_velocity), (20, 4, 4, 100))
        with self.assertRaises(ValueError):
            service.save(self.e, {"id": p["id"], "option": 0, "name": "SFX C", "stroke": 5000})

    def test_expired_or_unknown_imports(self):
        with self.assertRaises(ValueError):
            service.save(self.e, {"id": "nope", "option": 0, "name": "X"})

    def test_default_rig_follows_renames_and_deletes(self):
        self.e._handle("rig_profile_save", {"name": "Second"}, 0.0)
        self.assertEqual(self.e._handle("rig_default", "Second", 0.0)["default"], "Second")
        self.e._handle("rig_profile_rename", {"old": "Second", "new": "Third"}, 0.0)
        self.assertEqual(self.e.settings.get("default_rig"), "Third")
        self.e._handle("rig_profile_delete", "Third", 0.0)
        self.assertEqual(self.e.settings.get("default_rig"), "")
        with self.assertRaises(ValueError):
            self.e._handle("rig_default", "Missing", 0.0)

    def test_the_default_rig_loads_at_start_without_reusing_a_port(self):
        """Proposal: the default loads before anything connects; another rig type skips connect-on-start once."""
        self.e._handle("rig_profile_save", {"name": "Other"}, 0.0)
        d = self.e.rig_profiles.get("Other")
        self.e.rig_profiles.save("Hexa", dict(d, rig="knauf6"))
        self.e._handle("rig_profile_load", "Default", 0.0)
        rig_before = self.e.rig
        self.e._handle("rig_default", "Hexa", 0.0)
        self.assertIs(self.e.rig, rig_before)                 # setting it switches nothing now
        self.e.settings.update(auto_connect=True, port="COM7")
        e2 = engine(self.dir)
        try:
            self.assertEqual(e2.settings.get("rig_profile"), "Hexa")
            self.assertEqual(e2.rig.kind, "knauf6")
            self.assertTrue(e2._skip_auto_connect)
            with patch("vektor.platform.win32.serial_ports", return_value=["COM7"]):
                e2._maybe_auto_connect(100.0, e2.settings.snapshot())
            self.assertFalse(e2.rig.connected)
        finally:
            e2.flight.flush()
            e2.sources.close()

    def test_saving_over_an_import_keeps_where_it_came_from(self):
        text, _ = cadgen.hexapod()
        p = self.propose(text, "hex.step")
        service.save(self.e, {"id": p["id"], "option": 0, "name": "Hex"})
        self.e.rig_profiles.save("Hex", self.e.settings.snapshot())
        self.assertEqual(self.e.rig_profiles.meta("Hex")["source"], "cad")


class Upload(Tmp):
    def test_endpoint_rules(self):
        from vektor.server.http import Server
        e = engine(self.dir)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        srv = Server(e, port)
        srv.start()
        text, _ = cadgen.hexapod()
        body = text.encode()

        def req(headers, data=body, q="?name=rig.step"):
            r = urllib.request.Request(srv.url + "api/cad/import" + q, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(r, timeout=60) as f:
                    return f.status, json.load(f)
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read() or b"{}")
        try:
            self.assertEqual(req({"Content-Type": "application/octet-stream"})[0], 403)          # no X-Vektor
            self.assertEqual(req({"Content-Type": "text/plain", "X-Vektor": "1"})[0], 403)
            st, j = req({"Content-Type": "application/octet-stream", "X-Vektor": "1"})
            self.assertEqual(st, 200)
            self.assertTrue(j["result"]["ok"])
            self.assertEqual(j["result"]["kind"], "knauf6")
            st, j = req({"Content-Type": "application/octet-stream", "X-Vektor": "1"}, q="?name=../../evil.step")
            self.assertEqual(st, 200)
            self.assertTrue(all(os.path.dirname(os.path.relpath(os.path.join(self.dir, "cad", f), self.dir)) == "cad"
                                for f in os.listdir(os.path.join(self.dir, "cad"))))
            with patch.object(service, "MAX_UPLOAD", 10):
                self.assertEqual(req({"Content-Type": "application/octet-stream", "X-Vektor": "1"})[0], 400)
            g = json.load(urllib.request.urlopen(srv.url + "api/garage"))
            self.assertIn("Default", [r["name"] for r in g["rigs"]])
        finally:
            srv.stop()
            e.flight.flush()
            e.sources.close()


if __name__ == "__main__":
    unittest.main()
