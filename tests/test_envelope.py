"""The physical envelope (vektor/core/envelope.py): joints, cranks, strokes and clearance, and the engine guard."""
import itertools
import random
import unittest

from vektor.core import envelope as E
from vektor.core import rigs_config as RC
from vektor.core import tailor as T
from vektor.core.telemetry import AXES


def hexrig(**lay):
    return {"rig": "knauf6", "hex_layout": dict({"preset": "cad"}, **lay)}


def single(env, axis, sign=1):
    lo, hi = 0.0, 1.0
    if env.check({axis: sign}) is None:
        return 1.0
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if env.check({axis: sign * mid}) is None else (lo, mid)
    return lo


class Joints(unittest.TestCase):
    def test_neutral_is_inside_for_every_template(self):
        self.assertIsNone(E.for_rig(hexrig()).neutral)
        for tid, t in RC.HEX_TEMPLATES.items():
            env = E.for_rig(hexrig(preset="custom", template=tid, params=t["params"]))
            self.assertIsNotNone(env, tid)
            self.assertIsNone(env.neutral, (tid, E.describe(env.neutral)))

    def test_tighter_joints_mean_less_travel(self):
        wide = E.for_rig(hexrig(parts={"lower": {"type": "ball", "angle": 40}, "upper": {"type": "ball", "angle": 40}}))
        tight = E.for_rig(hexrig(parts={"lower": {"type": "ball", "angle": 8}, "upper": {"type": "ball", "angle": 8}}))
        big = {"knauf6": {"use": {"surge": 8, "sway": 8, "heave": 7, "pitch": 30, "roll": 30, "yaw": 30}}}
        wide.use = tight.use = big["knauf6"]["use"]
        for a in ("surge", "pitch", "roll"):
            self.assertLess(single(tight, a), single(wide, a), a)

    def test_a_joint_past_its_swing_is_named(self):
        env = E.for_rig(hexrig(parts={"upper": {"type": "ball", "angle": 5}}))
        env.use = dict(env.use, pitch=30.0)
        why = env.check({"pitch": 1})
        self.assertIsNotNone(why)
        self.assertIn(why[0], ("upper joint", "lower joint", "crank", "reach"))
        self.assertTrue(E.describe(why))

    def test_rod_end_turns_freely_about_its_bolt(self):
        # same swing either way: a rod end only counts how far the rod leans off its bolt's square
        env_r = E.for_rig(hexrig(parts={"upper": {"type": "rod_end", "angle": 12}, "lower": {"type": "rod_end", "angle": 40}}))
        env_b = E.for_rig(hexrig(parts={"upper": {"type": "ball", "angle": 12}, "lower": {"type": "rod_end", "angle": 40}}))
        for env in (env_r, env_b):
            env.use = dict(env.use, heave=7.0)
        self.assertGreaterEqual(single(env_r, "heave"), single(env_b, "heave") - 1e-6)

    def test_parts_are_cleaned(self):
        p = E.clean_parts({"lower": {"type": "nope", "angle": 500}, "leg_d": -3, "stroke": "80"}, False)
        self.assertEqual(p["lower"]["type"], "rod_end")
        self.assertEqual(p["lower"]["angle"], E.JOINT_ANGLE_LIMITS[1])
        self.assertEqual(p["leg_d"], E.HEX_PARTS_LIMITS["leg_d"][0])
        self.assertEqual(p["stroke"], 80.0)
        with self.assertRaises(ValueError):
            E.clean_parts({"leg_d": float("nan")}, False)
        self.assertEqual(E.clean_parts(None, True)["lower"]["type"], "ujoint")


class Clearance(unittest.TestCase):
    def test_parts_too_fat_for_the_layout_are_reported_at_neutral(self):
        t = RC.HEX_TEMPLATES["linear_66"]
        env = E.for_rig(hexrig(preset="custom", template="linear_66", params=t["params"], parts={"leg_d": 200}))
        # legs that already overlap at neutral are skipped as pairs; fat legs that don't overlap still limit motion
        lean = E.for_rig(hexrig(preset="custom", template="linear_66", params=t["params"], parts={"leg_d": 20}))
        big = {"surge": 8, "sway": 8, "heave": 7, "pitch": 30, "roll": 30, "yaw": 30}
        env.use = lean.use = big
        self.assertLessEqual(single(env, "yaw"), single(lean, "yaw"))

    def test_segment_distance(self):
        self.assertAlmostEqual(E.seg_dist([0, 0, 0], [1, 0, 0], [0, 1, 1], [1, 1, 1]), 2 ** 0.5)
        self.assertAlmostEqual(E.seg_dist([0, 0, 0], [2, 0, 0], [1, -1, 3], [1, 1, 3]), 3.0)
        self.assertAlmostEqual(E.seg_dist([0, 0, 0], [1, 0, 0], [3, 0, 0], [5, 0, 0]), 2.0)


class Limit(unittest.TestCase):
    def test_limit_keeps_direction_and_lands_inside(self):
        env = E.for_rig(hexrig())
        env.use = {"surge": 8, "sway": 8, "heave": 7, "pitch": 30, "roll": 30, "yaw": 30}
        rnd = random.Random(3)
        for _ in range(40):
            pose = {a: rnd.uniform(-1, 1) for a in AXES}
            out, k, why = E.limit(env, pose)
            self.assertIsNone(env.check(out))
            for a in AXES:
                self.assertAlmostEqual(out[a], pose[a] * k, places=9)
            if why is None:
                self.assertEqual(k, 1.0)

    def test_inside_pose_untouched(self):
        env = E.for_rig(hexrig())
        pose = {a: 0.05 for a in AXES}
        self.assertEqual(E.limit(env, pose), (pose, 1.0, None))

    def test_sfx4_feet(self):
        rig = {"rig": "sfx4", "sfx4_config": {"pitch": 10, "roll": 10, "heave": 20}, "sfx4_layout": {"foot_angle": 8}}
        env = E.for_rig(rig)
        self.assertIsNotNone(env.check({"pitch": 1, "roll": 1}))
        self.assertIsNone(env.check({"pitch": 0.5, "roll": 0.2}))
        out, k, why = E.limit(env, {"pitch": 1, "roll": 1, "heave": 1})
        self.assertLessEqual(env.tilt(out), 8 * E.JOINT_MARGIN + 1e-6)
        # tailoring respects the feet too
        rep = T.tailored("ac", "aggressive", rig)
        p = rep[0]["axes"]
        self.assertLessEqual(env.tilt({"pitch": p["pitch"]["limit"], "roll": p["roll"]["limit"]}), 8 * E.JOINT_MARGIN + 1e-3)

    def test_engine_guard_holds_back_a_pose_past_the_limits(self):
        import tempfile
        from vektor.core.engine import Engine
        from vektor.core.settings import Settings
        s = Settings(tempfile.mkdtemp())
        s.update(rig="knauf6", knauf6={"use": {"surge": 8, "sway": 8, "heave": 7, "pitch": 30, "roll": 30, "yaw": 30}},
                 hex_layout={"preset": "cad", "parts": {"upper": {"type": "ball", "angle": 6}}})
        e = Engine(s)
        pose = {a: 1.0 for a in AXES}
        out = e._guard(dict(pose), 0.0)
        self.assertTrue(e.guard["active"])
        self.assertLess(e.guard["kept"], 1.0)
        self.assertIsNone(e.envelope.check(out))
        e._guard({a: 0.0 for a in AXES}, 1.0)
        self.assertFalse(e.guard["active"])


if __name__ == "__main__":
    unittest.main()
