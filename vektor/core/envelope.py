"""The rig's physical envelope: whether a pose is possible for the real parts, not only for the lines in a drawing.

A Stewart platform is drawn as points joined by lines, but each line is a rod or an actuator with a joint at each
end, and every one of those parts has limits of its own:

  joints      a rod end, ball joint or universal joint only tilts so far before its housing hits the ball or the
              stud (rod end misalignment, ball joint swing, U-joint bend). Past that it binds, and forcing it
              bends the stud or snaps the housing.
  cranks      a crank arm (rotary rigs) mustn't swing too far from neutral, nor line up with its rod: fully
              stretched or folded, the rod pushes straight through the shaft and the motor can't pull it back.
  strokes     a linear actuator only extends between its shortest and longest length.
  clearance   rods, arms and actuators are solid. Two of them must never touch, even where the lines between
              their joints don't cross.
  SFX4 feet   the four actuators are bolted to the frame and stand on swivel feet; a foot only tilts so far.

check(pose) says which limit a pose breaks, if any, and limit(pose) moves a pose that breaks one back towards
neutral, along the same direction, to the last pose that keeps every part inside its range with a margin.
The engine applies limit() to every frame just before it is sent, and tailoring (tailor.py) sizes each motion
style so this guard rarely has to step in.

Joints are modelled from the neutral pose, where the rig is assembled, and each is taken to be fitted so the rod
sits in the middle of its range there: a ball joint or U-joint swings in a cone around the rod's neutral direction;
a rod end turns freely about its bolt and its limit is how far the rod leans off the bolt's square
(misalignment). On a crank the bolt runs along the shaft; elsewhere it's level and square to the rod.
"""
import math

from .telemetry import AXES

# Typical swing of each joint type either way from centre, degrees (check the part's datasheet):
#   rod_end    standard rod end / heim joint misalignment about 12-16 degrees, high-misalignment ones 25-30
#   ball       a ball joint / ball socket about 20-30 degrees
#   ujoint     a universal joint about 30-45 degrees
JOINT_TYPES = ("rod_end", "ball", "ujoint")
JOINT_DEFAULT_ANGLE = {"rod_end": 25.0, "ball": 25.0, "ujoint": 35.0}
JOINT_ANGLE_LIMITS = (2.0, 89.0)
JOINT_MARGIN = 0.95              # use at most 95 % of a joint's swing
CRANK_SWING_DEG = 80.0           # a crank may turn at most this far from its neutral angle
REACH_MARGIN = 0.98              # stay short of a fully stretched or folded crank and rod
STROKE_MARGIN = 0.03             # keep 3 % of a linear actuator's stroke free at each end
FOOT_DEFAULT = 15.0              # SFX4 foot swivel, degrees either way
TOL = 1e-6


# ---------------------------------------------------------------- vectors
def sub(a, b): return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
def add(a, b): return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
def scl(a, k): return [a[0] * k, a[1] * k, a[2] * k]
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def norm_len(a): return math.sqrt(dot(a, a))


def unit(a):
    n = norm_len(a) or 1.0
    return [a[0] / n, a[1] / n, a[2] / n]


def to_world(p):
    """Vektor frame (x left, y up, z forward) to the z-up frame the 6DOF maths uses (same as tailor/rigmath)."""
    return [-p[0], p[2], p[1]]


def rotation(pitch, roll, yaw):
    """Same rotation as rigmath.js: pitch about x, then roll about y, then yaw about z (world axes)."""
    p, r, y = math.radians(pitch), math.radians(roll), -math.radians(yaw)
    Rx = [[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]]
    Ry = [[math.cos(r), 0, -math.sin(r)], [0, 1, 0], [math.sin(r), 0, math.cos(r)]]
    Rz = [[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]]
    mul = lambda A, B: [[A[i][0] * B[0][j] + A[i][1] * B[1][j] + A[i][2] * B[2][j] for j in range(3)] for i in range(3)]
    return mul(Rz, mul(Ry, Rx))


def mat_vec(M, v):
    return [M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2],
            M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
            M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2]]


def mat_t_vec(M, v):
    return [M[0][0] * v[0] + M[1][0] * v[1] + M[2][0] * v[2],
            M[0][1] * v[0] + M[1][1] * v[1] + M[2][1] * v[2],
            M[0][2] * v[0] + M[1][2] * v[1] + M[2][2] * v[2]]


def rotate_about(v, ax, ang):
    """Rodrigues: v turned by ang (radians) about the unit axis ax."""
    c, s = math.cos(ang), math.sin(ang)
    k = dot(ax, v) * (1 - c)
    x = cross(ax, v)
    return [v[i] * c + x[i] * s + ax[i] * k for i in range(3)]


def seg_dist(p1, q1, p2, q2):
    """Shortest distance between segments p1-q1 and p2-q2."""
    d1, d2, r = sub(q1, p1), sub(q2, p2), sub(p1, p2)
    a, e, f = dot(d1, d1), dot(d2, d2), dot(d2, r)
    if a <= TOL and e <= TOL:
        return norm_len(r)
    if a <= TOL:
        s, t = 0.0, max(0.0, min(1.0, f / e))
    else:
        c = dot(d1, r)
        if e <= TOL:
            t, s = 0.0, max(0.0, min(1.0, -c / a))
        else:
            b = dot(d1, d2)
            den = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / den)) if den > TOL else 0.0
            t = (b * s + f) / e
            if t < 0:
                t, s = 0.0, max(0.0, min(1.0, -c / a))
            elif t > 1:
                t, s = 1.0, max(0.0, min(1.0, (b - c) / a))
    c1 = add(p1, scl(d1, s))
    c2 = add(p2, scl(d2, t))
    return norm_len(sub(c1, c2))


def angle_between(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(a, b)))))


# ---------------------------------------------------------------- settings
def clean_joint(v, default):
    v = v if isinstance(v, dict) else {}
    t = v.get("type") if v.get("type") in JOINT_TYPES else default["type"]
    try:
        a = float(v.get("angle", default["angle"] if t == default["type"] else JOINT_DEFAULT_ANGLE[t]))
    except (TypeError, ValueError):
        raise ValueError("Joint angles must be numbers.")
    if not math.isfinite(a):
        raise ValueError("Joint angles must be numbers.")
    return {"type": t, "angle": round(max(JOINT_ANGLE_LIMITS[0], min(JOINT_ANGLE_LIMITS[1], a)), 2)}


HEX_PARTS_LIMITS = {"leg_d": (2, 200), "arm_w": (2, 200), "clearance": (0, 100), "stroke": (5, 2000)}


def default_parts(linear):
    if linear:
        return {"lower": {"type": "ujoint", "angle": 35.0}, "upper": {"type": "ujoint", "angle": 35.0},
                "leg_d": 50.0, "arm_w": 30.0, "clearance": 5.0, "stroke": 150.0}
    return {"lower": {"type": "rod_end", "angle": 25.0}, "upper": {"type": "rod_end", "angle": 25.0},
            "leg_d": 16.0, "arm_w": 30.0, "clearance": 5.0, "stroke": 150.0}


def clean_parts(v, linear):
    """The physical parts of a hexapod: joint types and swing, rod/actuator diameter, crank width, clearance
    and (linear legs) the actuators' stroke. Raises ValueError on bad input."""
    d = default_parts(linear)
    v = v if isinstance(v, dict) else {}
    out = {"lower": clean_joint(v.get("lower"), d["lower"]), "upper": clean_joint(v.get("upper"), d["upper"])}
    for k, (lo, hi) in HEX_PARTS_LIMITS.items():
        x = v.get(k, d[k])
        try:
            x = float(x)
        except (TypeError, ValueError):
            raise ValueError("Part sizes must be numbers.")
        if not math.isfinite(x):
            raise ValueError("Part sizes must be numbers.")
        out[k] = round(max(lo, min(hi, x)), 2)
    return out


# ---------------------------------------------------------------- hexapod
class Leg:
    __slots__ = ("rotary", "pv", "lo", "up", "rod", "ax", "e1", "e2", "c0", "arm", "theta0", "d0_low", "d0_up",
                 "bolt_low", "bolt_up", "up_rel")

    def __init__(self, L, pivot):
        self.pv, self.lo, self.up = to_world(L["pivot"]), to_world(L["lower"]), to_world(L["upper"])
        self.rod = norm_len(sub(self.up, self.lo))
        self.rotary = bool(L.get("rotary", True) is not False and L.get("axis"))
        self.up_rel = sub(self.up, pivot)
        d0 = unit(sub(self.up, self.lo))
        self.d0_low = d0             # rod direction at neutral, in the lower mount's frame (arm or base)
        self.d0_up = d0              # and in the platform's frame
        if self.rotary:
            ax = unit(to_world(L["axis"]))
            h = cross([0, 0, 1], ax)
            e1 = unit(h) if norm_len(h) > 1e-6 else [1.0, 0.0, 0.0]
            e2 = unit(cross(ax, e1))
            if e2[2] < 0:
                e2 = scl(e2, -1)
            t = sub(self.lo, self.pv)
            along = dot(t, ax)
            radial = sub(t, scl(ax, along))
            self.ax, self.e1, self.e2 = ax, e1, e2
            self.c0 = add(self.pv, scl(ax, along))
            self.arm = norm_len(radial)
            self.theta0 = math.atan2(dot(radial, e2), dot(radial, e1))
            # a rod end on a crank is bolted across the arm, along the shaft, and fitted square to its rod at
            # neutral (an angled bracket or spacer), so the arm's swing turns it about its bolt
            b = sub(ax, scl(d0, dot(ax, d0)))
            self.bolt_low = unit(b) if norm_len(b) > 1e-6 else bolt_for(d0)
        else:
            self.ax = self.e1 = self.e2 = self.c0 = None
            self.arm, self.theta0 = 0.0, 0.0
            self.bolt_low = bolt_for(d0)
        self.bolt_up = bolt_for(d0)  # elsewhere: bolt level and square to the rod, so the rod swings in its upright plane

    def crank(self, T):
        """Crank angle putting the rod's lower end where the rod reaches T, on the branch nearest neutral.
        Returns (theta, foot, swing_deg, stretch) or None if the rod can't reach. stretch = |K| / rho: 1 means
        the crank and rod are in a straight line (fully stretched or folded)."""
        d = sub(T, self.c0)
        A, B, Z = dot(d, self.e1), dot(d, self.e2), dot(d, self.ax)
        rho = math.hypot(A, B)
        if rho < 1e-9 or self.arm < 1e-9:
            return None
        K = (A * A + B * B + Z * Z + self.arm ** 2 - self.rod ** 2) / (2 * self.arm)
        stretch = abs(K) / rho
        if stretch > 1.0:
            return None
        base, off = math.atan2(B, A), math.acos(K / rho)
        wrap = lambda x: math.atan2(math.sin(x), math.cos(x))
        c1, c2 = wrap(base + off - self.theta0), wrap(base - off - self.theta0)
        swing = c1 if abs(c1) <= abs(c2) else c2
        theta = self.theta0 + swing
        foot = add(self.c0, add(scl(self.e1, self.arm * math.cos(theta)), scl(self.e2, self.arm * math.sin(theta))))
        return theta, foot, math.degrees(abs(swing)), stretch


def bolt_for(d0):
    """A level bolt square to the rod's neutral direction (any level direction if the rod is vertical)."""
    b = cross(d0, [0.0, 0.0, 1.0])
    return unit(b) if norm_len(b) > 1e-6 else [1.0, 0.0, 0.0]


def joint_use(kind, d_local, d0, bolt):
    """How far a joint is swung, degrees: off-centre for a ball or U-joint, misalignment for a rod end."""
    if kind == "rod_end":
        return abs(math.degrees(math.asin(max(-1.0, min(1.0, dot(d_local, bolt))))))
    return angle_between(d_local, d0)


class HexEnvelope:
    kind = "knauf6"

    def __init__(self, legs, use, parts, source=""):
        tops = [to_world(L["upper"]) for L in legs]
        self.pivot = scl([sum(t[i] for t in tops) for i in range(3)], 1 / len(tops))
        self.legs = [Leg(L, self.pivot) for L in legs]
        self.rotary = all(L.rotary for L in self.legs)
        self.use = dict(use)
        self.parts = parts
        self.source = source
        self.gap = parts["leg_d"] + parts["clearance"]                   # rod to rod, centre lines
        self.gap_arm = (parts["leg_d"] + parts["arm_w"]) / 2 + parts["clearance"]
        lim = lambda j: j["angle"] * JOINT_MARGIN
        self.lim_low, self.lim_up = lim(parts["lower"]), lim(parts["upper"])
        self.kind_low, self.kind_up = parts["lower"]["type"], parts["upper"]["type"]
        self.stroke = parts["stroke"]
        # which pairs of parts can touch: skip pairs that share a joint (they meet there by design)
        self.pairs = []
        n = len(self.legs)
        for i in range(n):
            for j in range(i + 1, n):
                a, b = self.legs[i], self.legs[j]
                share = norm_len(sub(a.lo, b.lo)) < self.gap or norm_len(sub(a.up, b.up)) < self.gap
                if not share and seg_dist(a.lo, a.up, b.lo, b.up) >= self.gap:
                    self.pairs.append((i, j))
        self.arm_pairs = []
        if self.rotary:
            for i in range(n):
                for j in range(n):
                    if i != j and seg_dist(self.legs[i].lo, self.legs[i].up, self.legs[j].c0, self.legs[j].lo) >= self.gap_arm:
                        self.arm_pairs.append((i, j))
        # neutral clearance between parts that are already close at neutral would fail every pose: they're
        # reported once by neutral_issue() instead
        self.neutral = self.check({a: 0.0 for a in AXES})

    def phys(self, out):
        return {a: max(-1.0, min(1.0, float(out.get(a, 0.0)))) * self.use[a] * (10.0 if a in ("surge", "sway", "heave") else 1.0)
                for a in AXES}

    def solve(self, out):
        """Positions of every part at a pose (normalized -1..1). Returns (parts, reason)."""
        ph = self.phys(out)
        M = rotation(ph["pitch"], ph["roll"], ph["yaw"])
        t = [ph["sway"], ph["surge"], ph["heave"]]
        sol = []
        for k, L in enumerate(self.legs):
            T = add(add(mat_vec(M, L.up_rel), self.pivot), t)
            if L.rotary:
                c = L.crank(T)
                if c is None or c[3] > REACH_MARGIN:
                    return sol, ("reach", k, None)
                theta, foot, swing, _ = c
                if swing > CRANK_SWING_DEG:
                    return sol, ("crank", k, swing)
                sol.append((T, foot, theta))
            else:
                ln = norm_len(sub(T, L.lo))
                half = self.stroke / 2 * (1 - 2 * STROKE_MARGIN)
                if abs(ln - L.rod) > half:
                    return sol, ("stroke", k, ln - L.rod)
                sol.append((T, L.lo, 0.0))
        return (sol, M), None

    def check(self, out):
        """None if every part is inside its range at this pose, else (what, leg index, value)."""
        res, why = self.solve(out)
        if why:
            return why
        sol, M = res
        for k, L in enumerate(self.legs):
            T, foot, theta = sol[k]
            d = unit(sub(T, foot))
            # lower joint, seen from its mount: the crank arm turns with the shaft, the base doesn't move
            dl = rotate_about(d, L.ax, -(theta - L.theta0)) if L.rotary else d
            u = joint_use(self.kind_low, dl, L.d0_low, L.bolt_low)
            if u > self.lim_low:
                return ("lower joint", k, u)
            du = mat_t_vec(M, d)                         # upper joint, seen from the platform
            u = joint_use(self.kind_up, du, L.d0_up, L.bolt_up)
            if u > self.lim_up:
                return ("upper joint", k, u)
        for i, j in self.pairs:
            if seg_dist(sol[i][1], sol[i][0], sol[j][1], sol[j][0]) < self.gap:
                return ("rods touch", i, j)
        for i, j in self.arm_pairs:
            Lj = self.legs[j]
            if seg_dist(sol[i][1], sol[i][0], Lj.c0, sol[j][1]) < self.gap_arm:
                return ("rod hits arm", i, j)
        return None

    def usage(self, out):
        """Per leg: how much of each joint's swing, the crank swing and the stroke a pose uses (0..1+)."""
        res, why = self.solve(out)
        if why:
            return None
        sol, M = res
        rows = []
        for k, L in enumerate(self.legs):
            T, foot, theta = sol[k]
            d = unit(sub(T, foot))
            dl = rotate_about(d, L.ax, -(theta - L.theta0)) if L.rotary else d
            row = {"lower": joint_use(self.kind_low, dl, L.d0_low, L.bolt_low) / self.parts["lower"]["angle"],
                   "upper": joint_use(self.kind_up, mat_t_vec(M, d), L.d0_up, L.bolt_up) / self.parts["upper"]["angle"]}
            if L.rotary:
                row["crank"] = abs(math.degrees(theta - L.theta0)) / CRANK_SWING_DEG
            else:
                row["stroke"] = abs(norm_len(sub(T, L.lo)) - L.rod) / (self.stroke / 2)
            rows.append({a: round(v, 3) for a, v in row.items()})
        return rows

    def neutral_issue(self):
        return describe(self.neutral) if self.neutral else None


# ---------------------------------------------------------------- SFX4
class Sfx4Envelope:
    """The four actuators are bolted to the frame and stand on swivel feet, so the feet tilt with the frame."""
    kind = "sfx4"

    def __init__(self, cfg, foot_angle=FOOT_DEFAULT):
        self.full = {"heave": float(cfg.heave), "pitch": float(cfg.pitch), "roll": float(cfg.roll)}
        self.foot = float(foot_angle)
        self.lim = self.foot * JOINT_MARGIN
        self.neutral = None

    def tilt(self, out):
        p = math.radians(max(-1.0, min(1.0, float(out.get("pitch", 0.0)))) * self.full["pitch"])
        r = math.radians(max(-1.0, min(1.0, float(out.get("roll", 0.0)))) * self.full["roll"])
        return math.degrees(math.acos(max(-1.0, min(1.0, math.cos(p) * math.cos(r)))))

    def check(self, out):
        t = self.tilt(out)
        return ("foot", 0, t) if t > self.lim else None

    def usage(self, out):
        return [{"foot": round(self.tilt(out) / self.foot, 3)}]

    def neutral_issue(self):
        return None


# ---------------------------------------------------------------- shared
def describe(why):
    """A plain sentence for a failed check."""
    if not why:
        return ""
    what, a, b = why
    leg = f"leg {a + 1}"
    if what == "reach":
        return f"The rod on {leg} can't reach: its crank and rod would be in a straight line."
    if what == "crank":
        return f"The crank on {leg} would turn {b:.0f}°, past its {CRANK_SWING_DEG:.0f}° limit."
    if what == "stroke":
        return f"The actuator on {leg} would run out of stroke ({b:+.0f} mm from mid-stroke)."
    if what in ("lower joint", "upper joint"):
        return f"The {what} on {leg} would swing {b:.1f}°, past its limit."
    if what == "rods touch":
        return f"The rods on legs {a + 1} and {b + 1} would touch."
    if what == "rod hits arm":
        return f"The rod on leg {a + 1} would hit the crank of leg {b + 1}."
    if what == "foot":
        return f"The actuator feet would tilt {b:.1f}°, past their swivel limit."
    return str(what)


def limit(env, out, steps=10):
    """The pose itself if it's inside the envelope, else the furthest pose towards it along the same direction
    that is. Returns (pose, k, why) with k the share kept (1 = untouched) and why the limit that was hit."""
    if env is None:
        return out, 1.0, None
    why = env.check(out)
    if why is None:
        return out, 1.0, None
    if env.neutral is not None:              # the rig as built is already outside: hold neutral
        return {a: 0.0 for a in out}, 0.0, env.neutral
    lo, hi = 0.0, 1.0
    for _ in range(steps):
        mid = (lo + hi) / 2
        if env.check({a: v * mid for a, v in out.items()}) is None:
            lo = mid
        else:
            hi = mid
    return {a: v * lo for a, v in out.items()}, lo, why


def for_rig(rig):
    """The envelope for a rig (a settings-like dict: rig, hex_layout, knauf6, sfx4_config, sfx4_layout), or None
    if its geometry can't be worked out (the guard then stays out of the way; the rig's own limits still apply)."""
    from . import rigs_config as RC
    try:
        if rig.get("rig") == "sfx4":
            from ..rigs.sfx4 import config_from
            c = config_from(rig.get("sfx4_config"))
            c.validate()
            lay = RC.clean_sfx4_layout(rig.get("sfx4_layout"))
            return Sfx4Envelope(c, lay.get("foot_angle", FOOT_DEFAULT))
        legs, src, lay = RC.hex_geometry(rig.get("hex_layout"))
        from ..rigs.hexapod6 import DEFAULT_USE, FIRMWARE_RANGE
        cfg = rig.get("knauf6") or {}
        use = {a: max(0.0, min(FIRMWARE_RANGE[a], float((cfg.get("use") or {}).get(a, DEFAULT_USE[a])))) for a in AXES}
        return HexEnvelope(legs, use, lay["parts"], src)
    except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError):
        return None
