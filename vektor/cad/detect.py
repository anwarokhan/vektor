"""Recognise a motion rig in CAD parts and turn it into Vektor geometry.

Input: part occurrences with oriented boxes (from step.py or the Fusion exporter). Output: a proposal
the user reviews before anything is saved:

  6DOF rotary  six crank arms and six rods: motor pivots, shaft axes, rod ends at the arm tips, top joints
  6DOF linear  six actuators: base joints and top joints
  SFX4         four linear actuators standing at the corners of a rectangle

The search is geometric (equal rod lengths, joints in two planes, repeated parts), with part names as
hints only, so renamed or unusual models still work. Every number comes with the evidence it came from;
nothing here talks to a controller.
"""
import itertools
import math
import re

JOINT_WORDS = re.compile(r"ball|joint|rod.?end|heim|spher|u.?joint|uni.?ball|rose|cross|spider|universal|cardan|gimbal|trunnion", re.I)
# parts that sit beside a joint centre rather than at it: the forks of a U-joint, brackets
NOT_JOINT_WORDS = re.compile(r"yoke|clevis|fork|bracket|mount|plate|nut|bolt|screw|washer", re.I)
ARM_WORDS = re.compile(r"arm|crank|lever|horn", re.I)
DRIVE_WORDS = re.compile(r"motor|servo|gear|reducer|planetary|stepper", re.I)
ACT_WORDS = re.compile(r"actuator|sfx|ball.?screw|linear|profile|extrusion|piston|cylinder", re.I)


def sub(a, b): return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
def add(a, b): return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
def scl(a, k): return [a[0] * k, a[1] * k, a[2] * k]
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def norm(a): return math.sqrt(dot(a, a))
def unit(a):
    n = norm(a) or 1.0
    return [a[0] / n, a[1] / n, a[2] / n]
def mean(pts): return [sum(p[i] for p in pts) / len(pts) for i in range(3)]


class Part:
    """One occurrence: name, oriented box in world space (mm)."""
    def __init__(self, name, product, centre, axes, half, depth=1, leaf=True, cyl=None, path=""):
        self.name, self.product, self.c, self.depth, self.leaf, self.path = name, product, centre, depth, leaf, path or name
        order = sorted(range(3), key=lambda i: -half[i])
        self.axes = [unit(axes[i]) for i in order]          # longest first
        self.half = [half[i] for i in order]
        self.cyl = cyl or []
        self.vtx = lambda: []                      # world vertices on demand (STEP import sets this)
        self.size = 2 * self.half[0]

    def sig(self):
        return tuple(round(2 * h / 3) for h in self.half)

    def ends(self):
        return add(self.c, scl(self.axes[0], self.half[0])), sub(self.c, scl(self.axes[0], self.half[0]))

    def low(self, up):
        """Lowest point of the box along `up` (mm)."""
        return dot(self.c, up) - sum(abs(dot(a, up)) * h for a, h in zip(self.axes, self.half))

    def label(self):
        return self.name or self.product

    def hinted(self, words):
        return bool(words.search(self.path) or words.search(self.product or ""))


def groups(parts, n, lo, hi):
    """Repeated parts: same box (mirrored copies included), n or 2n of them, size lo..hi mm."""
    bysig = {}
    for p in parts:
        if lo <= p.size <= hi:
            bysig.setdefault(p.sig(), []).append(p)
    out = []
    for g in bysig.values():
        # drop copies sitting on top of each other (a sub-assembly and its single child)
        uniq = []
        for p in g:
            if all(norm(sub(p.c, q.c)) > 2.0 for q in uniq):
                uniq.append(p)
        if len(uniq) in (n, 2 * n):
            out.append(uniq)
    return out


def best_matching(lows, ups, slender=()):
    """Pair 6 lower with 6 upper points so every pair is (nearly) the same length. A symmetric rig has several
    such pairings (turn it by 120° and the lengths still match), so prefer the one a slender part (the rod or
    actuator) actually spans, then the shortest. Returns (spread, pairs, L)."""
    cands = []
    for perm in itertools.permutations(range(6)):
        d = [norm(sub(ups[perm[i]], lows[i])) for i in range(6)]
        L = sum(d) / 6
        cands.append((max(abs(x - L) for x in d), perm, L))
    smin = min(c[0] for c in cands)
    near = [c for c in cands if c[0] <= smin + max(1.0, 0.005 * c[2])]

    def spanned(perm, L):
        n = 0
        for i in range(6):
            a, b = lows[i], ups[perm[i]]
            for p in slender:
                if not 0.5 * L <= p.size <= 1.4 * L:
                    continue
                e1, e2 = p.ends()
                gap = min(max(norm(sub(e1, a)), norm(sub(e2, b))), max(norm(sub(e2, a)), norm(sub(e1, b))))
                if gap < 0.15 * L + 15:
                    n += 1
                    break
        return n
    # a model whose parts aren't quite mated (a rod end a few mm off its rod) can make a wrong pairing the most
    # even one: also weigh pairings a little less even that the rods or actuators really span
    loose = [c for c in sorted(cands, key=lambda c: c[0])[:60] if c[0] <= max(3.0, 0.15 * c[2])]
    pool = near + [c for c in loose if c not in near]
    tol = lambda c: max(1.0, 0.02 * c[2])
    spread, perm, L = max(pool, key=lambda c: (spanned(c[1], c[2]), -round(c[0] / tol(c)), -c[2]))
    return spread, [(i, perm[i]) for i in range(6)], L


def guess_up(vectors):
    """The CAD axis that points up: the one most aligned with the given lower->upper vectors."""
    m = unit(mean(vectors))
    k = max(range(3), key=lambda i: abs(m[i]))
    up = [0.0, 0.0, 0.0]
    up[k] = 1.0 if m[k] > 0 else -1.0
    return up


def frame(up, fwd, origin):
    """CAD -> Vektor (X = driver's left, Y = up, Z = forward), mm."""
    f = unit(sub(fwd, scl(up, dot(fwd, up))))
    left = cross(up, f)
    def to(p):
        d = sub(p, origin)
        return [round(dot(d, left), 2), round(dot(d, up), 2), round(dot(d, f), 2)]
    def vec(v):
        return [round(dot(v, left), 5), round(dot(v, up), 5), round(dot(v, f), 5)]
    return to, vec


def _spanned(lows, ups, pairs, L, slender):
    """How many leg pairs have a slender part (rod, actuator body or tube) lying along them."""
    n = 0
    for i, j in pairs:
        a, b = lows[i], ups[j]
        d = unit(sub(b, a))
        for p in slender:
            if not 0.25 * L <= p.size <= 1.4 * L or abs(dot(p.axes[0], d)) < 0.97:
                continue
            off = sub(p.c, a)
            if norm(sub(off, scl(d, dot(off, d)))) < max(15.0, 0.12 * L) and -0.1 * L <= dot(off, d) <= 1.1 * norm(sub(b, a)):
                n += 1
                break
    return n


def _along(p, a, b):
    """Is part p lying along the leg a-b, between its joints (an actuator's body or tube)?"""
    d = sub(b, a)
    n = norm(d)
    u = scl(d, 1 / n)
    if abs(dot(p.axes[0], u)) < 0.8:
        return False
    off = sub(p.c, a)
    t = dot(off, u)
    return 0.05 * n < t < 0.95 * n and norm(sub(off, scl(u, t))) < max(20.0, 0.12 * n)


def _capped(lows, ups, pairs, L, slender):
    """How many leg pairs have a rod whose two ends sit right at the two joints (the joints are rod ends)."""
    n = 0
    tol = max(8.0, 0.06 * L)
    for i, j in pairs:
        a, b = lows[i], ups[j]
        for p in slender:
            if not 0.5 * L <= p.size <= 1.3 * L:
                continue
            e1, e2 = p.ends()
            if min(max(norm(sub(e1, a)), norm(sub(e2, b))), max(norm(sub(e2, a)), norm(sub(e1, b)))) < tol:
                n += 1
                break
    return n


def _cluster_by_height(pts, up, tol=6.0):
    rows = []
    for p in sorted(pts, key=lambda q: dot(q, up)):
        h = dot(p, up)
        if rows and abs(rows[-1][0] - h) <= tol:
            rows[-1][1].append(p)
            rows[-1][0] = sum(dot(q, up) for q in rows[-1][1]) / len(rows[-1][1])
        else:
            rows.append([h, [p]])
    return rows


def up_axis(parts):
    """Which CAD axis is up: the thin direction of the biggest flat parts (base plate, frame, floor)."""
    votes = [0.0, 0.0, 0.0]
    for p in sorted(parts, key=lambda q: -q.half[0] * q.half[1])[:8]:
        if p.half[2] < 0.35 * p.half[1]:
            a = p.axes[2]
            k = max(range(3), key=lambda i: abs(a[i]))
            votes[k] += p.half[0] * p.half[1]
    if max(votes) <= 0:
        return None
    k = max(range(3), key=lambda i: votes[i])
    up = [0.0, 0.0, 0.0]
    up[k] = 1.0
    return up


def _ring_ok(pts, up):
    c = mean(pts)
    x, y = _perp(up)
    flat = [(dot(sub(p, c), x), dot(sub(p, c), y)) for p in pts]
    r = [math.hypot(*f) for f in flat]
    if min(r) < 40:
        return False
    sxx = sum(f[0] * f[0] for f in flat) / 6
    syy = sum(f[1] * f[1] for f in flat) / 6
    sxy = sum(f[0] * f[1] for f in flat) / 6
    lam = (sxx + syy) / 2 - math.sqrt(((sxx - syy) / 2) ** 2 + sxy * sxy)
    return lam > 30 ** 2                       # spread round the centre, not in a line


def detect_hexapod(parts):
    """Find six legs. Returns a proposal dict or None."""
    pts = []
    for g in groups(parts, 6, 8, 160):
        hint = any(p.hinted(JOINT_WORDS) for p in g)
        for p in g:
            pts.append((p.c, hint, p))
    if len(pts) < 12:
        return None
    hinted = {id(p[2]): p[1] for p in pts}
    unhinted = {id(p[2]) for p in pts if p[2].hinted(NOT_JOINT_WORDS) and not p[1]}
    owner = {tuple(round(v, 3) for v in p[0]): p[2] for p in pts}
    up0 = up_axis(parts)
    axes = [up0] if up0 else [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]
    best = None
    sig_of = {tuple(round(v, 3) for v in p[0]): p[2].sig() for p in pts}
    slender = [p for p in parts if p.half[0] >= 2.5 * p.half[1]]
    # A model saved part way through a move has its joints at slightly different heights (cranks turned,
    # platform tilted): try a tight grouping first, then looser ones
    seen_rows = set()
    for up, tol in [(a, t) for t in (6.0, 25.0, 60.0) for a in axes]:
        rows = []
        for h, row in _cluster_by_height([p[0] for p in pts], up, tol):
            if len(row) == 6:
                rows.append([h, row])
                continue
            # other repeated parts at the same height (motors beside the lower joints): split the row by part type
            by = {}
            for q in row:
                by.setdefault(sig_of.get(tuple(round(v, 3) for v in q)), []).append(q)
            rows += [[sum(dot(q, up) for q in g) / 6, g] for g in by.values() if len(g) == 6]
        if tol > 6.0:
            # each kind of repeated part on its own: six copies are one row, twelve are a lower and an upper six
            # (rod ends at both ends of the rods), however much a posed model has moved them
            by = {}
            for q, _, part in pts:
                by.setdefault(part.sig(), []).append(q)
            for g in by.values():
                g = sorted(g, key=lambda q: dot(q, up))
                for row in ([g] if len(g) == 6 else [g[:6], g[6:]] if len(g) == 12 else []):
                    rows.append([sum(dot(q, up) for q in row) / 6, row])
        for ra, rb in itertools.combinations(rows, 2):
            key = (tuple(up), frozenset(tuple(round(v, 3) for v in q) for q in ra[1] + rb[1]))
            if key in seen_rows:
                continue                          # already scored at a tighter grouping
            seen_rows.add(key)
            lo, hi = (ra, rb) if ra[0] < rb[0] else (rb, ra)
            spread, pairs, L = best_matching(lo[1], hi[1], slender)
            if not (80 <= L <= 2500):
                continue
            if spread > max(3.0, 0.02 * L):
                # linear actuators in a posed model are at different lengths; accept that only when an actuator
                # really runs between every pair of joints
                if spread > 0.3 * L or _spanned(lo[1], hi[1], pairs, L, slender) < 6:
                    continue
            rise = hi[0] - lo[0]
            if rise < 0.4 * L or not (_ring_ok(lo[1], up) and _ring_ok(hi[1], up)):
                continue
            own = [owner.get(tuple(round(v, 3) for v in q)) for q in lo[1] + hi[1]]
            hint = sum(1 for o in own if o is not None and hinted.get(id(o)))
            anti = sum(1 for o in own if o is not None and id(o) in unhinted)
            size_ok = sum(1 for o in own if o is not None and 25 <= o.size <= 120)
            span = _spanned(lo[1], hi[1], pairs, L, slender)       # a rod or actuator really joins each pair
            capped = _capped(lo[1], hi[1], pairs, L, slender)      # ... and ends right at both joints
            uneven = 40 * min(spread, 5.0) + 10 * max(0.0, spread - 5.0)
            score = rise + 0.2 * L - uneven + 25 * hint - 25 * anti + 8 * size_ok + 30 * span + 60 * capped
            if best is None or score > best[0]:
                best = (score, up, lo[1], hi[1], pairs, L, hint)
    if best is None:
        return None
    _, up, lows, ups, pairs, L, best_hint = best
    # Which way is up. The base plate sits under the joints: the biggest flat part inside the ring's footprint
    # (not anywhere in the model: a full rig's upper frame has bigger plates, above the platform). A Y-up or Z-up
    # model (nearly every CAD program) is only turned over if most of the model's volume agrees.
    k = max(range(3), key=lambda i: abs(up[i]))
    if k in (1, 2) and up[k] < 0:                  # start from the CAD program's own up
        up = scl(up, -1)
        lows, ups = ups, lows
        pairs = [(j, i) for i, j in pairs]
    cen = mean(lows + ups)
    x, y = _perp(up)
    reach = max(math.hypot(dot(sub(q, cen), x), dot(sub(q, cen), y)) for q in lows + ups)
    flat = [q for q in parts if q.leaf and q.half[2] < 0.3 * q.half[1]
            and math.hypot(dot(sub(q.c, cen), x), dot(sub(q.c, cen), y)) < 1.2 * reach]
    big = max(flat or parts, key=lambda q: q.half[0] * q.half[1])
    flip = dot(sub(mean(ups), big.c), up) < 0      # the base plate is above the top joints
    if k in (1, 2) and flip:                       # ... and most of the model's volume is below them too
        mid = (dot(mean(lows), up) + dot(mean(ups), up)) / 2
        solid = [q for q in parts if q.leaf]
        flip = sum(_volume(q) for q in solid if dot(q.c, up) < mid) > sum(_volume(q) for q in solid if dot(q.c, up) > mid)
    if flip:
        up = scl(up, -1)
        lows, ups = ups, lows
        pairs = [(j, i) for i, j in pairs]
    spread = max(abs(norm(sub(ups[j], lows[i])) - L) for i, j in pairs)
    legs, evidence, warnings = [], [f"6 rods {L:.1f} mm long, all within {spread:.1f} mm"], []
    if spread > max(3.0, 0.02 * L):
        warnings.append(f"The model was saved part way through a move: the legs differ by up to {spread:.0f} mm. "
                        "Vektor takes the platform as it sits in the model as the neutral pose; set the model to its "
                        "home position before exporting if that isn't level.")
    arms = [g for g in groups(parts, 6, 40, 700)]
    drives = [g for g in groups(parts, 6, 60, 900) if any(DRIVE_WORDS.search(p.label()) for p in g)]
    leg_dirs = [unit(sub(ups[j], lows[i])) for i, j in pairs]
    for i, j in pairs:
        lo, hi = lows[i], ups[j]
        leg = {"lower": lo, "upper": hi, "rotary": False}
        along = unit(sub(hi, lo))
        # the arm that ends at this lower joint
        arm = None
        for g in arms:
            for p in g:
                if norm(sub(p.c, lo)) < 0.3 * p.size + 5:
                    continue                      # the joint itself, or a bolt through it
                e1, e2 = p.ends()
                near = min(norm(sub(e1, lo)), norm(sub(e2, lo)))
                if near > max(25.0, 0.3 * p.size) or p.size > 0.95 * L or p.half[0] < 1.8 * p.half[1]:
                    continue
                if any(_along(p, lows[ii], ups[jj]) for ii, jj in pairs):
                    continue                      # lying along a leg, between its joints: an actuator body, not a crank
                if p.size < 0.22 * L:
                    continue                      # far shorter than any crank for this rod: a joint or a clamp
                score = 100 * p.hinted(ARM_WORDS) + p.size - 2 * near
                if arm is None or score > arm[0]:
                    arm = (score, p)
        if arm:
            p = arm[1]
            e1, e2 = p.ends()
            far = e1 if norm(sub(e1, lo)) > norm(sub(e2, lo)) else e2
            # the shaft runs along the arm's thinnest axis; a motor or gearbox lined up with it is better still
            axis = p.axes[2]
            pivot = add(far, scl(unit(sub(p.c, far)), p.half[1]))
            for g in drives:
                for d in g:
                    a = d.axes[0]
                    off = sub(pivot, d.c)
                    dist = norm(sub(off, scl(a, dot(off, a))))
                    if dist < 0.6 * max(p.half[1], 20) * 2 and abs(dot(a, axis)) > 0.7:
                        axis = a
                        pivot = add(d.c, scl(a, dot(off, a)))
            if dot(axis, sub(mean(ups), pivot)) < 0:
                axis = scl(axis, -1)
            r = sub(lo, pivot)
            arm_len = norm(sub(r, scl(axis, dot(r, axis))))
            if 10 <= arm_len <= 0.9 * L:
                leg.update({"rotary": True, "pivot": pivot, "axis": axis, "arm": p.label(), "arm_len": arm_len})
        legs.append(leg)
    rotary = sum(1 for g in legs if g["rotary"])
    if 0 < rotary < 6:
        warnings.append(f"Crank arms found for {rotary} of 6 legs; the others are treated as linear legs. Check the result.")
    if rotary == 6:
        evidence.append(f"6 crank arms, {sum(g['arm_len'] for g in legs) / 6:.1f} mm on average")
    evidence.append("Heights are measured from the lowest point of the model")
    # origin on the floor under the platform centre
    floor = min(p.low(up) for p in parts if p.leaf)        # an assembly's own box can be far off; its parts aren't
    c = mean(ups)
    origin = sub(c, scl(up, dot(c, up) - floor))
    # forward options: towards each top-joint pair and the gaps between them
    ring = sorted(ups, key=lambda q: math.atan2(dot(sub(q, c), _perp(up)[0]), dot(sub(q, c), _perp(up)[1])))
    return {"kind": "knauf6", "subtype": "rotary" if rotary == 6 else "linear", "up": up, "origin": origin,
            "centre": c, "legs": legs, "rod_len": L, "ring": ring, "evidence": evidence, "warnings": warnings,
            "confidence": round(min(1.0, 0.45 + 0.25 * bool(best_hint) + (0.2 if rotary in (0, 6) else 0) + (0.1 if L > 0 else 0)), 2)}


def _perp(up):
    a = [1.0, 0.0, 0.0] if abs(up[0]) < 0.9 else [0.0, 1.0, 0.0]
    x = unit(cross(up, a))
    return x, unit(cross(x, up))


def detect_sfx4(parts):
    """Four actuators standing up at the corners of a rectangle."""
    best = None
    for g in groups(parts, 4, 150, 1500):
        if len(g) != 4:
            continue
        axes = [p.axes[0] for p in g]
        if min(abs(dot(axes[0], a)) for a in axes) < 0.97:
            continue                               # not parallel
        if g[0].half[0] < 2.2 * g[0].half[1]:
            continue                               # not long and slender
        up = guess_up([scl(a, 1 if dot(a, axes[0]) > 0 else -1) for a in axes])
        if abs(dot(up, axes[0])) < 0.9:
            continue                               # not standing up
        pts = [p.c for p in g]
        x, y = _perp(up)
        flat = [(dot(p, x), dot(p, y)) for p in pts]
        cx, cy = sum(f[0] for f in flat) / 4, sum(f[1] for f in flat) / 4
        d = sorted(math.hypot(f[0] - cx, f[1] - cy) for f in flat)
        if d[0] < 50 or d[-1] - d[0] > 0.15 * d[-1]:
            continue                               # not a rectangle round a centre
        hint = sum(1 for p in g if ACT_WORDS.search(p.label()))
        score = hint + g[0].size / 1000
        if best is None or score > best[0]:
            best = (score, g, up)
    if best is None:
        return None
    _, g, up = best
    # Which way is up along the actuators: CAD models are nearly always built upright in their own Y-up
    # (SolidWorks, Fusion) or Z-up (Onshape, Inventor, FreeCAD) world, so start from that. Turn it over only if
    # both most of the other parts and most of their volume sit below the actuators' middle (the frame and seat
    # are above them); an X-up model goes by volume alone.
    k = max(range(3), key=lambda i: abs(up[i]))
    if k in (1, 2):
        up = [0.0, 0.0, 0.0]
        up[k] = 1.0
    others = [p for p in parts if p not in g and p.size > 200 and p.leaf]
    below = [p for p in others if dot(sub(p.c, g[0].c), up) < 0]
    vol_below = sum(_volume(p) for p in below)
    vol_all = sum(_volume(p) for p in others) or 1.0
    by_count, by_vol = len(below) > len(others) / 2, vol_below > vol_all / 2
    if others and ((k in (1, 2) and by_count and by_vol) or (k == 0 and by_vol)):
        up = scl(up, -1)
    floor = min(p.low(up) for p in parts if p.leaf)
    c = mean([p.c for p in g])
    origin = sub(c, scl(up, dot(c, up) - floor))
    stroke = None
    for p in g:
        m = re.search(r"sfx.?(100|150)", p.label(), re.I)
        if m:
            stroke = int(m.group(1))
    evidence = [f"4 matching actuators, {g[0].size:.0f} mm long, standing upright at the corners of a rectangle",
                "Heights are measured from the lowest point of the model"]
    warnings = [] if stroke else ["Stroke isn't in the model: set the actuator stroke you actually have (SFX-100 is 100 mm)."]
    return {"kind": "sfx4", "subtype": "sfx4", "up": up, "origin": origin, "centre": c, "actuators": g,
            "casing": g[0].size, "stroke": stroke or 100, "evidence": evidence, "warnings": warnings,
            "confidence": round(min(1.0, 0.55 + 0.1 * (stroke is not None) + 0.05 * min(4, sum(1 for p in g if ACT_WORDS.search(p.label())))), 2)}


def to_vektor_hex(det, forward_deg=0.0):
    """Proposal -> legs in Vektor's frame, plus fitted custom-layout numbers and a cockpit guess."""
    up, c = det["up"], det["centre"]
    x, y = _perp(up)
    a0 = math.radians(forward_deg)
    fwd = add(scl(x, math.sin(a0)), scl(y, math.cos(a0)))
    to, vec = frame(up, fwd, det["origin"])
    legs = []
    for L in det["legs"]:
        leg = {"lower": to(L["lower"]), "upper": to(L["upper"]), "rod_len": round(norm(sub(L["upper"], L["lower"])), 2)}
        if L["rotary"]:
            leg.update({"pivot": to(L["pivot"]), "axis": vec(L["axis"]), "arm_len": round(L["arm_len"], 2), "rotary": True})
        else:
            leg.update({"pivot": to(L["lower"]), "axis": None, "arm_len": 0.0, "rotary": False})
        legs.append(leg)
    # order legs round the centre so pairs sit next to each other
    legs.sort(key=lambda L: math.atan2(L["upper"][0], L["upper"][2]))
    return legs, fit_params(legs)


def fit_params(legs):
    """Closest Vektor custom hexapod numbers for measured legs (for editing later), with the fit error."""
    rotary = all(L.get("rotary") for L in legs)
    ang = lambda p: math.degrees(math.atan2(p[0], p[2]))
    ups = [L["upper"] for L in legs]
    piv = [L["pivot"] for L in legs]
    pr = sum(math.hypot(p[0], p[2]) for p in piv) / 6
    tr = sum(math.hypot(p[0], p[2]) for p in ups) / 6
    # pair the top joints: each with its nearest neighbour
    order = sorted(range(6), key=lambda i: ang(ups[i]))
    best = None
    for start in (0, 1):
        pairs = [(order[(start + 2 * k) % 6], order[(start + 2 * k + 1) % 6]) for k in range(3)]
        gap = sum(abs((ang(ups[a]) - ang(ups[b]) + 180) % 360 - 180) for a, b in pairs)
        if best is None or gap < best[0]:
            best = (gap, pairs)
    pairs = best[1]
    centres = [ang(scl(add(ups[a], ups[b]), 0.5)) for a, b in pairs]
    rotation = min(centres, key=abs)
    top_angle = sum(abs((ang(ups[a]) - ang(ups[b]) + 180) % 360 - 180) / 2 for a, b in pairs) / 3
    base_angle = sum(abs(((ang(piv[a]) - ang(piv[b]) + 180) % 360 - 180)) / 2 for a, b in pairs) / 3
    p = {"type": "rotary" if rotary else "linear",
         "base_radius": round(pr, 1), "base_angle": round(base_angle, 1),
         "pivot_height": round(sum(q[1] for q in piv) / 6, 1),
         "arm_length": round(sum(L.get("arm_len", 0) for L in legs) / 6, 1) if rotary else 184.0,
         "arm_dir": "out", "rod_length": round(sum(L["rod_len"] for L in legs) / 6, 1),
         "top_radius": round(tr, 1), "top_angle": round(top_angle, 1), "rotation": round(rotation, 1)}
    if rotary:      # do the arms point away from or towards their partner?
        a, b = pairs[0]
        mid = scl(add(piv[a], piv[b]), 0.5)
        la = sub(legs[a]["lower"], piv[a])
        p["arm_dir"] = "out" if dot(la, sub(piv[a], mid)) > 0 else "in"
    return p


def to_vektor_sfx4(det, flip=False):
    up = det["up"]
    g = det["actuators"]
    x, y = _perp(up)
    pts = [p.c for p in g]
    flat = [(dot(sub(p, det["centre"]), x), dot(sub(p, det["centre"]), y)) for p in pts]
    # forward runs along the longer side of the rectangle
    span_x = max(f[0] for f in flat) - min(f[0] for f in flat)
    span_y = max(f[1] for f in flat) - min(f[1] for f in flat)
    fwd = y if span_y >= span_x else x
    if flip:
        fwd = scl(fwd, -1)
    to, _ = frame(up, fwd, det["origin"])
    loc = [to(p) for p in pts]
    named = {}
    for p in loc:
        side = "l" if p[0] > 0 else "r"
        end = "f" if p[2] > 0 else "r"
        named[end + side] = [round(p[0], 1), round(p[2], 1)]
    if len(named) != 4:
        raise ValueError("The four actuators don't sit at four separate corners.")
    # frame bottom: the lowest big part above the actuators' middle
    mid = sum(p[1] for p in loc) / 4
    return {"positions": named, "mirror": all(abs(named["fl"][0] + named["fr"][0]) < 3 and abs(named["fl"][1] - named["fr"][1]) < 3
                                              and abs(named["rl"][0] + named["rr"][0]) < 3 and abs(named["rl"][1] - named["rr"][1]) < 3 for _ in [0]),
            "mount_height": round(max(50.0, min(1500.0, mid)), 1), "casing_length": round(max(150.0, min(1200.0, det["casing"])), 1),
            "motor_on_top": True}


# ---------------------------------------------------------------- the rest of the model
def _box_corners(p):
    out = []
    for i in (-1, 1):
        for j in (-1, 1):
            for k in (-1, 1):
                out.append(add(p.c, add(scl(p.axes[0], i * p.half[0]), add(scl(p.axes[1], j * p.half[1]), scl(p.axes[2], k * p.half[2])))))
    return out


def _high(p, up):
    return dot(p.c, up) + sum(abs(dot(a, up)) * h for a, h in zip(p.axes, p.half))


def _volume(p):
    return 8.0 * max(p.half[0], 0.5) * max(p.half[1], 0.5) * max(p.half[2], 0.5)


def classify(parts, det):
    """Sort each solid part into "motion" (the legs or actuators and what moves them), "platform" (the top
    the legs carry), "upper" (the upper rig mounted on top: frame, seat, wheel deck, pedals) or "base" (the
    floor frame under it all). Returns {id(part): kind}."""
    up, kinds = det["up"], {}
    solid = [p for p in parts if p.leaf]
    if det["kind"] == "sfx4":
        acts = det["actuators"]
        moving = {id(p) for p in acts}
        a_low = min(p.low(up) for p in acts)
        a_high = max(_high(p, up) for p in acts)
        cut = a_low + 0.15 * acts[0].size             # above the feet: carried by the actuators (bolted to their casings)
        x, y = _perp(up)
        for p in solid:
            if id(p) in moving:
                kinds[id(p)] = "motion"
                continue
            near = min(math.hypot(dot(sub(p.c, a.c), x), dot(sub(p.c, a.c), y)) for a in acts)
            h = dot(p.c, up)
            if near < 90 and p.size < 0.8 * acts[0].size and a_low - 20 <= h <= a_high - 15:
                # motor, rod end or clamp on an actuator (a frame rail resting on its top belongs to the frame)
                kinds[id(p)] = "motion"
            else:
                kinds[id(p)] = "upper" if dot(p.c, up) > cut else "base"
        return kinds
    c, ups = det["centre"], det["ring"]
    top_h = sum(dot(q, up) for q in ups) / len(ups)
    low_h = sum(dot(L["lower"], up) for L in det["legs"]) / len(det["legs"])
    x, y = _perp(up)
    reach = max(math.hypot(dot(sub(q, c), x), dot(sub(q, c), y)) for q in ups)
    for p in solid:
        lo, hi = p.low(up), _high(p, up)
        far = max(max(abs(dot(sub(q, c), x)), abs(dot(sub(q, c), y))) for q in _box_corners(p))
        span = math.hypot(dot(sub(p.c, c), x), dot(sub(p.c, c), y)) + p.half[0]      # a round plate's box corners overstate it
        ch = dot(p.c, up)
        if top_h - 40 <= ch <= top_h + 150 and p.half[2] <= 30 and span <= 1.6 * reach and p.half[1] >= 0.5 * reach:
            kinds[id(p)] = "platform"                 # the top plate the joints hang from
        elif lo >= top_h + 25:
            kinds[id(p)] = "upper"
        elif abs(dot(p.c, up) - top_h) <= 60 and hi - lo <= 120:
            # flat parts at the top joints: the platform, unless they reach well past the joints (a cockpit rail)
            kinds[id(p)] = "platform" if far <= 1.35 * reach else "upper"
        elif hi <= low_h - 30 or (hi <= low_h + 40 and far > 1.2 * reach):
            kinds[id(p)] = "base"
        else:
            kinds[id(p)] = "motion"
    return kinds


def group_parts(parts, kinds):
    """Group solid parts the way the model does (the component directly under the top assembly, or the part
    name for parts sitting directly in it), split by kind so each group is all one kind.
    Returns [(name, kind, [parts])], largest first, at most 60."""
    groups = {}
    for p in parts:
        if not p.leaf:
            continue
        segs = [s for s in (p.path or "").split("/") if s]
        name = (segs[1] if len(segs) >= 3 else (p.product or p.name or "Part")).strip() or "Part"
        groups.setdefault((name, kinds.get(id(p), "motion")), []).append(p)
    out = sorted(((n, k, g) for (n, k), g in groups.items()), key=lambda t: -sum(_volume(q) for q in t[2]))
    if len(out) > 60:
        rest = out[59:]
        out = out[:59] + [("Other parts", "base", [q for _, _, g in rest for q in g])]
    return out


def option_frame(det, deg):
    """The CAD -> Vektor transform for one of the proposal's forward choices."""
    up = det["up"]
    x, y = _perp(up)
    if det["kind"] == "sfx4":
        flat = [(dot(sub(p.c, det["centre"]), x), dot(sub(p.c, det["centre"]), y)) for p in det["actuators"]]
        span_x = max(f[0] for f in flat) - min(f[0] for f in flat)
        span_y = max(f[1] for f in flat) - min(f[1] for f in flat)
        fwd = y if span_y >= span_x else x
        if abs(deg - 180.0) < 1:
            fwd = scl(fwd, -1)
    else:
        a0 = math.radians(deg)
        fwd = add(scl(x, math.sin(a0)), scl(y, math.cos(a0)))
    return frame(up, fwd, det["origin"])[0]


def measure(group, to):
    """Box, volume and volume-weighted centre of some parts in Vektor's frame (mm)."""
    pts = [to(q) for p in group for q in _box_corners(p)]
    vol = sum(_volume(p) for p in group)
    cen = [sum(_volume(p) * to(p.c)[i] for p in group) / vol for i in range(3)] if vol else to(group[0].c)
    return {"lo": [round(min(q[i] for q in pts), 1) for i in range(3)], "hi": [round(max(q[i] for q in pts), 1) for i in range(3)],
            "vol": round(vol / 1e6, 3), "c": [round(v, 1) for v in cen]}


def upper_rig(measured, frame=None):
    """Cockpit size, placement and centre of mass from the measured upper-rig groups (Vektor frame: x left,
    y up, z forward, origin on the floor under the platform centre). The size and placement come from `frame`
    (the groups that aren't monitors and their stand) when given; the centre of mass from all of them.
    None if there are none."""
    ms = [m for m in measured if m and m["vol"] > 0]
    if not ms:
        return None
    fs = [m for m in (frame or []) if m and m["vol"] > 0] or ms
    lo = [min(m["lo"][i] for m in fs) for i in range(3)]
    hi = [max(m["hi"][i] for m in fs) for i in range(3)]
    vol = sum(m["vol"] for m in ms)
    com = [sum(m["vol"] * m["c"][i] for m in ms) / vol for i in range(3)]
    fwd, side = (lo[2] + hi[2]) / 2, (lo[0] + hi[0]) / 2
    return {"length": round(hi[2] - lo[2], 1), "width": round(hi[0] - lo[0], 1), "forward": round(fwd, 1), "side": round(side, 1),
            "height": round(max(0.0, lo[1]), 1), "com_forward": round(com[2] - fwd, 1), "com_side": round(com[0] - side, 1),
            "com_height": round(max(0.0, com[1] - lo[1]), 1), "mount": "model", "com_from": "model"}
