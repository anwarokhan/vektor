"""The drawing maths in vektor/ui/rigmath.js must agree with the Python rig drivers (run with Node)."""
import json
import math
import os
import random
import shutil
import subprocess
import tempfile
import unittest

from vektor.core import rigs_config as RC
from vektor.rigs.hexapod6 import Knauf6Rig
from vektor.rigs.sfx4 import SFX4Rig

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "vektor", "ui", "rigmath.js")
NODE = shutil.which("node")
AXES = ("surge", "sway", "heave", "pitch", "roll", "yaw")

RUNNER = r"""
require(process.argv[2]);
const M = globalThis.RigMath, cases = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8'));
const out = {sfx4: [], knauf: [], hex: [], signs: {}, ik: {}};
for (const c of cases.sfx4) out.sfx4.push(M.sfx4Pose(c.pose, c.cfg, null));
for (const c of cases.knauf) out.knauf.push(M.knaufPose(c.pose, c.cfg));
for (const p of cases.hex) out.hex.push(M.hexLegs(p));
// signs of the platform transform: front point, right point
const T = phys => M.transform(phys, [0, 0, 0]);
out.signs = {
  pitch_front_z: T({pitch: 5}).at([0, 1000, 0])[2], roll_right_z: T({roll: 5}).at([1000, 0, 0])[2],
  yaw_front_x: T({yaw: 5}).at([0, 1000, 0])[0], surge_y: T({surge: 10}).at([0, 0, 0])[1],
  sway_x: T({sway: 10}).at([0, 0, 0])[0], heave_z: T({heave: 10}).at([0, 0, 0])[2],
};
// rotary IK over a sweep of poses: rod length held, no NaN, continuous crank angle
let worstRod = 0, worstJump = 0, nan = 0, unreachable = 0;
for (const p of cases.hex.filter(p => p.type === 'rotary')) {
  const legs = M.hexLegs(p).map(M.prepLeg), k0 = p.arm_length / 184;      // sweep scaled to the rig's size
  const top = legs.map(L => L.up), c = top.reduce((s, v) => M.add(s, M.scl(v, 1 / top.length)), [0, 0, 0]);
  let prev = legs.map(L => L.theta);
  for (let i = 0; i <= 400; i++) {
    const t = i / 400 * 2 * Math.PI;
    const phys = {pitch: 6 * Math.sin(t), roll: 5 * Math.sin(2 * t), yaw: 4 * Math.cos(t), heave: 25 * k0 * Math.sin(3 * t), surge: 20 * k0 * Math.cos(2 * t), sway: 15 * k0 * Math.sin(t)};
    const X = M.transform(phys, c);
    legs.forEach((L, k) => {
      const s = M.solveCrank(L, X.at(L.up));
      if (!Number.isFinite(s.theta) || s.foot.some(v => !Number.isFinite(v))) nan++;
      if (!s.reach) unreachable++;
      else {
        worstRod = Math.max(worstRod, s.rodError);
        if (i > 0) worstJump = Math.max(worstJump, Math.abs(Math.atan2(Math.sin(s.theta - prev[k]), Math.cos(s.theta - prev[k]))));
      }
      prev[k] = L.theta = s.theta;
    });
  }
  // an impossible pose: no NaN, flagged as out of reach
  const far = M.transform({heave: 5000}, c);
  legs.forEach(L => { const s = M.solveCrank(L, far.at(L.up)); if (s.reach) unreachable -= 1000; if (!Number.isFinite(s.theta)) nan++; });
}
out.ik = {worstRod, worstJump, nan, unreachable, sweepUnreachable: unreachable};
process.stdout.write(JSON.stringify(out));
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class RigMathParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rnd = random.Random(7)
        cls.cases = {"sfx4": [], "knauf": [], "hex": []}
        cls.expect = {"sfx4": [], "knauf": []}
        cfgs = [dict(length=1000, width=600, travel=100, margin=5, center=50, pulses_per_mm=200, max_velocity=10,
                     max_acceleration=50, heave=10, roll=1, pitch=1, invert=0, calibrated=True),
                dict(length=1319, width=675, travel=150, margin=8, center=75, pulses_per_mm=20, max_velocity=200,
                     max_acceleration=1500, heave=40, roll=6, pitch=7, invert=5, calibrated=True)]
        for i in range(60):
            cfg = cfgs[i % 2]
            pose = {a: rnd.uniform(-1.2, 1.2) for a in AXES}
            rig = SFX4Rig({"sfx4_config": cfg})
            cls.cases["sfx4"].append({"pose": pose, "cfg": cfg})
            cls.expect["sfx4"].append(rig.preview(pose))
        for i in range(60):
            order = list(AXES)
            rnd.shuffle(order)
            cfg = {"order": order, "use": {a: rnd.uniform(0, 30) for a in AXES},
                   "invert": {a: rnd.random() < 0.3 for a in AXES}, "rate_hz": 100}
            pose = {a: rnd.uniform(-1.2, 1.2) for a in AXES}
            rig = Knauf6Rig({"knauf6": cfg})
            cls.cases["knauf"].append({"pose": pose, "cfg": {"order": rig.order, "use": rig.use, "invert": rig.invert}})
            cls.expect["knauf"].append(rig.preview(pose))
        cls.cases["hex"] = [dict(t["params"]) for t in RC.HEX_TEMPLATES.values()] + [dict(RC.HEX_PARAMS)]
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "cases.json")
        with open(path, "w") as f:
            json.dump(cls.cases, f)
        script = os.path.join(folder, "run.js")
        with open(script, "w") as f:
            f.write(RUNNER)
        res = subprocess.run([NODE, script, JS, path], capture_output=True, text=True, timeout=60)
        if res.returncode:
            raise AssertionError(res.stderr)
        cls.got = json.loads(res.stdout)

    def test_sfx4_actuators_match_the_driver(self):
        for exp, got in zip(self.expect["sfx4"], self.got["sfx4"]):
            self.assertEqual(len(got["actuators"]), 4)
            for a, b in zip(exp["actuators"], got["actuators"]):
                self.assertAlmostEqual(a, b, places=1)          # the driver rounds to 0.01 mm
            self.assertAlmostEqual(exp["scale"], got["scale"], places=2)
            self.assertAlmostEqual(exp["device"]["heave_mm"], got["device"]["heave"], places=1)
            self.assertAlmostEqual(exp["device"]["pitch_deg"], got["device"]["pitch"], places=2)

    def test_6dof_lanes_and_units_match_the_driver(self):
        for exp, got in zip(self.expect["knauf"], self.got["knauf"]):
            self.assertEqual(exp["lanes"], got["lanes"])
            for axis, v in exp["device"].items():
                self.assertAlmostEqual(v, got["device"][axis], places=2)

    def test_hex_legs_match_rigs_config(self):
        for p, got in zip(self.cases["hex"], self.got["hex"]):
            try:
                exp = RC.hex_legs(p)
            except ValueError:
                self.assertFalse(all(L["reach"] for L in got))
                continue
            for e, g in zip(exp, got):
                for key in ("pivot", "lower", "upper"):
                    for a, b in zip(e[key], g[key]):
                        self.assertAlmostEqual(a, b, places=6)

    def test_sign_conventions(self):
        s = self.got["signs"]
        self.assertGreater(s["pitch_front_z"], 0, "positive pitch raises the front")
        self.assertGreater(s["roll_right_z"], 0, "positive roll raises the driver's right")
        self.assertGreater(s["yaw_front_x"], 0, "positive yaw turns the nose right")
        self.assertGreater(s["surge_y"], 0)
        self.assertGreater(s["sway_x"], 0)
        self.assertGreater(s["heave_z"], 0)

    def test_sfx4_signs_on_the_actuators(self):
        cfg = self.cases["sfx4"][1]["cfg"]
        for axis, check in (("pitch", lambda p: p[0] > p[2] and p[1] > p[3]), ("roll", lambda p: p[1] > p[0] and p[3] > p[2]),
                            ("heave", lambda p: all(x > cfg["center"] for x in p))):
            pose = {a: 0.0 for a in AXES}
            pose[axis] = 0.5
            got = SFX4Rig({"sfx4_config": cfg}).preview(pose)["actuators"]
            self.assertTrue(check(got), f"{axis}: {got}")

    def test_rotary_ik_keeps_rods_rigid_and_continuous(self):
        ik = self.got["ik"]
        self.assertEqual(ik["nan"], 0)
        self.assertLess(ik["worstRod"], 1e-6, "rod length error in mm")
        self.assertLess(ik["worstJump"], math.radians(3), "crank angle jumps between neighbouring poses")
        self.assertGreaterEqual(ik["unreachable"], 0, "an impossible pose must be flagged as out of reach")


if __name__ == "__main__":
    unittest.main()
