"""Rig-tailored styles: every style validates, fits the rig's travel at 100 % intensity and never raises a limit."""
import copy
import math
import random
import tempfile
import unittest

from vektor.core import profiles as P
from vektor.core import rigs_config as RC
from vektor.core import tailor as T
from vektor.core.cue import Cue
from vektor.core.settings import Settings
from vektor.core.telemetry import AXES, Sample
from vektor.rigs import sfx4_protocol as SP
from vektor.rigs.sfx4 import config_from


def base_rig(kind="sfx4", **over):
    rig = T.rig_from_settings(Settings(tempfile.mkdtemp()).snapshot())
    rig["rig"] = kind
    rig.update(over)
    return rig


class Catalogue(unittest.TestCase):
    def test_many_styles_and_all_of_them_valid(self):
        car = T.catalogue("ac", base_rig())
        air = T.catalogue("ace7", base_rig())
        self.assertGreaterEqual(len(car["styles"]), 20)
        self.assertGreaterEqual(len(air["styles"]), 10)
        self.assertIn("fighter", [s["id"] for s in air["styles"]])
        self.assertNotIn("fighter", [s["id"] for s in car["styles"]])
        for s in car["styles"] + air["styles"]:
            with self.subTest(style=s["id"]):
                self.assertEqual(P.validate_profile(s["profile"], s["profile"]["game"]), s["profile"])
                self.assertTrue(s["profile"]["preset"].startswith("s:"))
                self.assertTrue(s["report"]["ok"])

    def test_styles_mean_what_they_say(self):
        g = lambda sid: T.style_profile("ac", sid)
        avg = lambda p, k: sum(p["axes"][a][k] for a in AXES) / 6
        self.assertGreater(avg(g("aggressive"), "onset"), avg(g("comfort"), "onset"))
        self.assertGreater(avg(g("comfort"), "smoothing"), avg(g("aggressive"), "smoothing"))
        self.assertFalse(g("gentle")["axes"]["yaw"]["enabled"])
        self.assertGreater(g("rally_gravel")["axes"]["heave"]["road"], g("gt")["axes"]["heave"]["road"])
        self.assertGreater(g("drift")["axes"]["yaw"]["gain"], g("balanced")["axes"]["yaw"]["gain"])
        self.assertLess(g("vr")["axes"]["pitch"]["sustained"], g("immersion")["axes"]["pitch"]["sustained"])


class Sfx4Travel(unittest.TestCase):
    def rigs(self):
        rnd = random.Random(7)
        for _ in range(40):
            travel = rnd.choice([50, 100, 150, 200])
            c = {"length": rnd.uniform(500, 1600), "width": rnd.uniform(350, 900), "travel": travel, "margin": 5,
                 "center": travel / 2, "heave": rnd.uniform(2, travel / 2), "roll": rnd.uniform(0.5, 9), "pitch": rnd.uniform(0.5, 9)}
            yield base_rig("sfx4", sfx4_config=c)

    def test_worst_corner_fits_the_free_stroke(self):
        for rig in self.rigs():
            b = T.sfx4_budget(rig)
            for s in T.catalogue("dirt2", rig)["styles"]:
                L = s["profile"]["axes"]
                used = sum(L[a]["limit"] * b["cost_mm"][a] for a in ("heave", "pitch", "roll") if L[a]["enabled"])
                self.assertLessEqual(used, b["free_mm"] + 1e-6, (s["id"], rig["sfx4_config"]))

    def test_cue_at_full_intensity_never_needs_the_controller_to_scale(self):
        """Drive the real cueing with violent telemetry; the firmware maths never has to shrink a frame."""
        rnd = random.Random(3)
        for rig in list(self.rigs())[:12]:
            c = config_from(rig["sfx4_config"])
            for sid in ("aggressive", "rally_gravel", "formula", "hillclimb"):
                prof, _ = T.tailored("dirt2", sid, rig)
                cue = Cue()
                for i in range(1500):
                    t = i * 0.01
                    s = Sample(game="dirt2", t=t, surge_g=rnd.choice([-3, 3]) * (i % 97 < 50), sway_g=3 * math.sin(t * 7),
                               heave_g=rnd.uniform(-4, 4), pitch_deg=20 * math.sin(t), roll_deg=20 * math.cos(t * 1.3),
                               road=rnd.uniform(-1, 1), speed=40)
                    pose = cue.update(s, prof, 0.01)
                    h, r, p = (max(-1, min(1, pose[a])) * lim * 0.99999 for a, lim in (("heave", c.heave), ("roll", c.roll), ("pitch", c.pitch)))
                    _, scale = SP.corners(c, h, r, p)
                    self.assertGreaterEqual(scale, 0.999999, (sid, i))

    def test_tailoring_only_lowers_limits(self):
        rig = base_rig("sfx4", sfx4_config={"heave": 40, "pitch": 8, "roll": 8})
        prof = P.default_profile("ac")
        for a in AXES:
            prof["axes"][a]["limit"] = 0.2
        out = T.fit("ac", prof, rig)["profile"]
        for a in AXES:
            self.assertLessEqual(out["axes"][a]["limit"], 0.2)
        # everything else about your tuning is kept
        for a in AXES:
            for k in ("gain", "sustained", "onset", "smoothing", "washout"):
                self.assertEqual(out["axes"][a][k], prof["axes"][a][k])


class SixDofReach(unittest.TestCase):
    def check(self, rig):
        b = T.hex_budget(rig)
        rnd = random.Random(11)
        for s in T.catalogue("ac", rig)["styles"]:
            lim = {a: s["profile"]["axes"][a]["limit"] if s["profile"]["axes"][a]["enabled"] else 0.0 for a in AXES}
            self.assertTrue(T._corners_ok(b, lim), s["id"])
            for _ in range(60):          # anything inside the box, not just the corners
                frac = {a: rnd.uniform(-1, 1) * lim[a] for a in AXES}
                self.assertTrue(T.reachable(b["legs"], b["pivot"], b["use"], frac), (s["id"], frac))

    def test_built_in_cad_geometry(self):
        self.check(base_rig("knauf6"))

    def test_custom_geometry_entered_by_hand(self):
        lay = {"preset": "custom", "template": "rotary_out", "params": dict(RC.HEX_PARAMS, arm_length=150, rod_length=300)}
        self.check(base_rig("knauf6", hex_layout=lay))

    def test_imported_geometry(self):
        import os, sys
        sys.path.insert(0, os.path.dirname(__file__))
        import cadgen
        from vektor.cad import importer
        d = tempfile.mkdtemp()
        path = os.path.join(d, "hex.step")
        with open(path, "w") as f:
            f.write(cadgen.hexapod()[0])
        legs = importer.propose(path)["forward_options"][0]["legs"]
        self.check(base_rig("knauf6", hex_layout={"preset": "imported", "legs": legs}))

    def test_crank_solution_really_reaches(self):
        legs, pivot, _ = T.hex_geometry(base_rig("knauf6"))
        for L in legs:
            T_ = T._add(L["up"], [5, -8, 12])
            self.assertTrue(T.crank_ok(L, T_))
            c0 = T._add(L["pv"], T._scl(L["ax"], L["off"]))
            d = T._sub(T_, c0)
            A, B, Z = T._dot(d, L["e1"]), T._dot(d, L["e2"]), T._dot(d, L["ax"])
            rho = math.hypot(A, B)
            K = (A * A + B * B + Z * Z + L["arm"] ** 2 - L["rod"] ** 2) / (2 * L["arm"])
            th = math.atan2(B, A) + math.acos(K / rho)
            foot = T._add(c0, T._add(T._scl(L["e1"], L["arm"] * math.cos(th)), T._scl(L["e2"], L["arm"] * math.sin(th))))
            self.assertAlmostEqual(T._len(T._sub(T_, foot)), L["rod"], places=6)

    def test_out_of_reach_pose_is_refused(self):
        b = T.hex_budget(base_rig("knauf6", knauf6={"use": {"heave": 7.0}}))
        self.assertFalse(T.reachable(b["legs"], b["pivot"], {a: 30.0 for a in AXES}, {"pitch": 1, "roll": 1, "heave": 1}))

    def test_linear_legs_keep_the_style_limits(self):
        lay = {"preset": "custom", "template": "custom", "params": dict(RC.HEX_PARAMS, type="linear", rod_length=600, pivot_height=80)}
        rig = base_rig("knauf6", hex_layout=lay)
        prof, rep = T.tailored("ac", "balanced", rig)
        self.assertIn("stroke isn't known", rep["note"])
        self.assertEqual({prof["axes"][a]["limit"] for a in AXES}, {1.0})


class Isolated(unittest.TestCase):
    def test_runs_in_its_own_process_with_the_same_answer(self):
        rig = base_rig("sfx4", sfx4_config={"heave": 30, "pitch": 6, "roll": 6})
        a = T.call({"op": "catalogue", "game": "wrc", "rig": rig})
        b = T.catalogue("wrc", rig)
        self.assertEqual([s["profile"] for s in a["styles"]], [s["profile"] for s in b["styles"]])
        with self.assertRaises(ValueError):
            T.call({"op": "catalogue", "game": "not-a-game", "rig": rig})


if __name__ == "__main__":
    unittest.main()
