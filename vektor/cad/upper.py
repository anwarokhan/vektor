"""The upper rig in a CAD model, part by part: aluminium extrusion, monitors and their mount, seat, wheel, pedals.

Vektor draws the upper rig from these when a model has them:
  extrusion   T-slot aluminium profile (20/30/40/45 series, square or rectangular, e.g. 40x40, 80x40) is found
              from its cross-section, measured on the part's own corners so a bar turned in its sketch still
              reads true, and from names (T-slotted, framing, extrusion, profile, 4524N, 80/20, Misumi...).
              Each bar is drawn as real profile: its section with the slots, along its length.
  screens     monitors (by name, or flat panels in a row at eye height) and everything holding them up: the
              bars and plates that touch them or each other above the monitors' lower edge.
  fittings    seat, wheel, wheel base, pedals, shifter, handbrake, button boxes and plates, as boxes with a kind,
              so the viewer can draw each as what it is.

A model whose frame isn't extrusion keeps Vektor's own drawing of the frame (sized from the model) and still
gets its screens. Everything here is display only: it never changes motion.
"""
import math
import re

from . import detect as D

EXT_WORDS = re.compile(r"t.?slot|slotted|framing|extru|profile|4524n|47065t|8020|80/20|misumi|v.?slot|\bitem\b|"
                       r"aluminium|aluminum|\balu\b|型材|铝|профил", re.I)
MONITOR_WORDS = re.compile(r"monitor|screen|display|\blcd\b|\boled\b|\btv\b|显示器|屏|монитор|экран", re.I)
SEAT_WORDS = re.compile(r"seat|sparco|recaro|bucket|bride|座椅|сиден|кресл", re.I)
WHEELBASE_WORDS = re.compile(r"wheel.?base|direct.?drive|\bdd\d|\br(5|9|12|16|21)\b|csl|simucube|podium|base.?mount|motor", re.I)
WHEEL_WORDS = re.compile(r"steering|\bwheel\b|\brim\b|方向盘|руль", re.I)
NOT_WHEEL = re.compile(r"caster|castor|万向轮|轮子|колес", re.I)
PEDAL_WORDS = re.compile(r"pedal|踏板|педал", re.I)
SHIFT_WORDS = re.compile(r"shift|h.?pattern|sequential|换挡|кпп", re.I)
HANDBRAKE_WORDS = re.compile(r"hand.?brake|e.?brake|手刹|ручник", re.I)
ACCESSORY_WORDS = re.compile(r"button|tablet|kindle|ipad|dash|e.?stop|flag|switch|keyboard|mouse", re.I)

SERIES = (40.0, 45.0, 30.0, 20.0)       # the coarsest pitch that fits: 40 x 40 is one 40 slot a side, not 2 x 2 of 20
TOL = 1.6                     # mm, on a profile's outer size


def std_section(a, b):
    """(series, n_a, n_b) if a x b is a standard profile section (each side a whole number of slot pitches)."""
    for s in SERIES:
        na, nb = round(a / s), round(b / s)
        if 1 <= na <= 4 and 1 <= nb <= 4 and abs(a - na * s) <= TOL and abs(b - nb * s) <= TOL and na * nb <= 8:
            return s, na, nb
    return None


def _hull(pts):
    pts = sorted(set((round(x, 3), round(y, 3)) for x, y in pts))
    if len(pts) < 3:
        return pts
    cross = lambda o, a, b: (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    for p in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], p) <= 0:
            hi.pop()
        hi.append(p)
    return lo[:-1] + hi[:-1]


def min_rect(pts):
    """Smallest rectangle round 2D points: (w, h, angle of the w side, centre)."""
    H = _hull(pts)
    if len(H) < 3:
        return None
    best = None
    for i in range(len(H)):
        x0, y0 = H[i]
        x1, y1 = H[(i + 1) % len(H)]
        a = math.atan2(y1 - y0, x1 - x0)
        c, s = math.cos(a), math.sin(a)
        us = [x * c + y * s for x, y in H]
        vs = [-x * s + y * c for x, y in H]
        w, h = max(us) - min(us), max(vs) - min(vs)
        if best is None or w * h < best[0] - 1e-9:
            mu, mv = (max(us) + min(us)) / 2, (max(vs) + min(vs)) / 2
            best = (w * h, w, h, a, (mu * c - mv * s, mu * s + mv * c))
    return best[1:]


def profile_of(p):
    """If the part is a length of profile: (axis, a, b, half_len, centre, u) in CAD world space, else None.
    a is the section side along u, b along axis x u."""
    if p.half[0] < 2.2 * p.half[1] or p.half[0] < 40:
        return None
    ax = p.axes[0]
    st = std_section(2 * p.half[1], 2 * p.half[2])
    if st:
        return ax, 2 * p.half[1], 2 * p.half[2], p.half[0], p.c, p.axes[1], st
    # the box may be turned in the bar's own sketch: measure the section on its corners
    vt = p.vtx()
    if len(vt) < 8:
        return None
    e1 = p.axes[1]
    e2 = D.cross(ax, e1)
    flat = [(D.dot(D.sub(q, p.c), e1), D.dot(D.sub(q, p.c), e2)) for q in vt]
    r = min_rect(flat)
    if not r:
        return None
    w, h, ang, (cu, cv) = r
    st = std_section(w, h)
    if not st:
        return None
    along = [D.dot(D.sub(q, p.c), ax) for q in vt]
    half_len, mid = (max(along) - min(along)) / 2, (max(along) + min(along)) / 2
    u = D.add(D.scl(e1, math.cos(ang)), D.scl(e2, math.sin(ang)))
    c = D.add(p.c, D.add(D.scl(ax, mid), D.add(D.scl(e1, cu), D.scl(e2, cv))))
    return ax, w, h, half_len, c, u, st


KIND_WORDS = {"screen": MONITOR_WORDS, "seat": SEAT_WORDS, "pedals": PEDAL_WORDS, "handbrake": HANDBRAKE_WORDS,
              "shifter": SHIFT_WORDS, "wheelbase": WHEELBASE_WORDS, "wheel": WHEEL_WORDS, "accessory": ACCESSORY_WORDS}


def fitting_key(p, k):
    """Which fitting a part belongs to: the highest component in its path named like the fitting (each of three
    monitors is its own "Model Monitor:n", wherever the whole upper rig sits in the assembly), else its parent."""
    segs = [s for s in (p.path or "").split("/") if s]
    for i in range(1, len(segs)):
        if KIND_WORDS[k].search(segs[i]):
            return "/".join(segs[:i + 1])
    return "/".join(segs[:-1]) or (p.product or p.name or "Part")


def plate_outline(p, most=32):
    """A flat part's real outline (a gusset is a triangle, not its box): the corners of its outline in the
    plate's own axes, mm from its centre, simplified to at most `most` points. None if it can't be measured."""
    vt = p.vtx()
    if len(vt) < 3:
        return None
    flat = [(D.dot(D.sub(q, p.c), p.axes[0]), D.dot(D.sub(q, p.c), p.axes[1])) for q in vt]
    H = _hull(flat)
    if len(H) < 3:
        return None
    while len(H) > most:          # drop the corner that changes the outline least
        areas = []
        for i in range(len(H)):
            a, b, c = H[i - 1], H[i], H[(i + 1) % len(H)]
            areas.append(abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])))
        H.pop(min(range(len(H)), key=lambda i: areas[i]))
    area = abs(sum(H[i - 1][0] * H[i][1] - H[i][0] * H[i - 1][1] for i in range(len(H)))) / 2
    if area > 0.9 * 4 * p.half[0] * p.half[1]:
        return None               # it's the rectangle its box already draws
    return [[round(x, 1), round(y, 1)] for x, y in H]


def kind_of(p):
    lab = (p.path or "") + " " + (p.product or "")
    leaf = (p.path or "").split("/")[-1] + " " + (p.product or "")
    if MONITOR_WORDS.search(lab):
        return "screen"
    if SEAT_WORDS.search(lab):
        return "seat"
    if PEDAL_WORDS.search(lab):
        return "pedals"
    if HANDBRAKE_WORDS.search(lab):
        return "handbrake"
    if SHIFT_WORDS.search(lab):
        return "shifter"
    if WHEELBASE_WORDS.search(leaf) and not NOT_WHEEL.search(lab):
        return "wheelbase"
    if WHEEL_WORDS.search(lab) and not NOT_WHEEL.search(lab):
        return "wheel"
    if ACCESSORY_WORDS.search(lab):
        return "accessory"
    return None


def _top_group(p):
    segs = [s for s in (p.path or "").split("/") if s]
    return segs[1] if len(segs) >= 2 else (p.product or p.name or "Part")


def gather(parts):
    """Group the parts of a model into the fittings they belong to (a seat, a wheel, a pedal set is one thing
    made of many parts) and find the profile. Returns (members, fittings, loose), all in CAD world space:
    members [(part, profile)], fittings [(kind, [parts])], loose [parts]."""
    members, by_fit, loose = [], {}, []
    for p in parts:
        if not p.leaf:
            continue
        k = kind_of(p)
        if k:
            # a fitting is the top-level component it sits in (Moza R9 Base Mount Plate:1/Moza R9:1 -> one base)
            by_fit.setdefault((k, fitting_key(p, k)), []).append(p)
            continue
        prof = profile_of(p)
        if prof:
            members.append((p, prof))
        else:
            loose.append(p)
    fittings = []
    for (k, _), ps in by_fit.items():
        if k in ("seat", "wheel", "pedals"):
            c, axes, half = _box_of(ps)
            if half[2] < 0.2 * half[1]:
                k = "plate"                       # a seat mounting plate, not the seat
        fittings.append((k, ps))
    # one seat: the biggest; anything else called a seat is a bracket or plate
    seats = sorted([i for i, (k, _) in enumerate(fittings) if k == "seat"], key=lambda i: -sum(D._volume(p) for p in fittings[i][1]))
    for i in seats[1:]:
        fittings[i] = ("part", fittings[i][1])
    return members, fittings, loose


def is_extrusion(members, loose):
    """A frame is extrusion if enough bars have a standard section, or they're named as profile."""
    if not members:
        return False
    named = sum(1 for p, _ in members if p.hinted(EXT_WORDS))
    total = sum(2 * m[3] for _, m in members)
    other = sum(2 * p.half[0] for p in loose if p.half[0] >= 2.2 * p.half[1] and p.size > 150)
    return named >= 2 or (len(members) >= 4 and total >= 0.6 * (total + other))


def _box_of(parts):
    """One oriented box round several parts, in the axes of the biggest of them (CAD world)."""
    big = max(parts, key=D._volume)
    axes = big.axes
    pts = [q for p in parts for q in D._box_corners(p)]
    lo = [min(D.dot(q, a) for q in pts) for a in axes]
    hi = [max(D.dot(q, a) for q in pts) for a in axes]
    c = D.add(D.add(D.scl(axes[0], (lo[0] + hi[0]) / 2), D.scl(axes[1], (lo[1] + hi[1]) / 2)), D.scl(axes[2], (lo[2] + hi[2]) / 2))
    return c, axes, [(h - l) / 2 for l, h in zip(lo, hi)]


def _gap(a, b):
    """Rough gap between two oriented boxes (mm): centre distance minus each box's reach towards the other."""
    d = D.sub(b[0], a[0])
    n = D.norm(d)
    if n < 1e-6:
        return -1.0
    u = D.scl(d, 1 / n)
    ra = sum(abs(D.dot(ax, u)) * h for ax, h in zip(a[1], a[2]))
    rb = sum(abs(D.dot(ax, u)) * h for ax, h in zip(b[1], b[2]))
    return n - ra - rb


def screens_and_mount(up, members, fittings, loose):
    """Ids of every part that is a monitor or holds the monitors up."""
    mons = [ps for k, ps in fittings if k == "screen"]
    if not mons:
        # no names: flat panels, 450-1300 x 250-750 mm, two or more side by side at the same height
        cands = [p for p in loose if p.half[2] < 0.15 * p.half[0] and 225 <= p.half[0] <= 650 and 125 <= p.half[1] <= 375]
        rows = {}
        for p in cands:
            rows.setdefault(round(D.dot(p.c, up) / 60), []).append(p)
        best = max(rows.values(), key=len, default=[])
        if len(best) >= 2:
            mons = [[p] for p in best]
    if not mons:
        return set()
    boxes = {}
    for ps in mons:
        for p in ps:
            boxes[id(p)] = (p.c, p.axes, p.half)
    floor = min(p.low(up) for ps in mons for p in ps)
    ids = set(boxes)
    cand = [p for p, _ in members] + loose + [q for k, ps in fittings if k in ("accessory",) for q in ps]
    grow = True
    while grow:
        grow = False
        for p in cand:
            if id(p) in ids or p.low(up) < floor - 25:
                continue
            b = (p.c, p.axes, p.half)
            if any(_gap(b, boxes[i]) <= 12 for i in list(ids)):
                ids.add(id(p))
                boxes[id(p)] = b
                grow = True
    return ids


def build(parts, to, up, cad_up=None):
    """Every upper-rig part as something Vektor can draw, in Vektor's frame (mm, x left, y up, z forward) for the
    given CAD -> Vektor transform. Returns a list of items, each with the id() of its part(s) so the caller can
    sort them into the review's groups: [(part_ids, item)]."""
    members, fittings, loose = gather(parts)
    ext = is_extrusion(members, loose)
    scr = screens_and_mount(up, members, fittings, loose)
    vec = lambda v: D.sub(to(v), to([0.0, 0.0, 0.0]))
    r1 = lambda v: [round(x, 1) for x in v]
    r4 = lambda v: [round(x, 4) for x in v]
    out = []
    for p, (ax, a, b, hl, c, u, st) in members:
        A, B = to(D.sub(c, D.scl(ax, hl))), to(D.add(c, D.scl(ax, hl)))
        it = {"t": "bar", "a": r1(A), "b": r1(B), "w": round(a, 1), "h": round(b, 1), "u": r4(D.unit(vec(u))), "s": st[0]}
        if not ext:
            it["t"] = "box"
            it.update(k="frame", c=r1(to(c)), ax=[r4(D.unit(vec(ax))), r4(D.unit(vec(u))), r4(D.unit(vec(D.cross(ax, u))))],
                      half=[round(hl, 1), round(a / 2, 1), round(b / 2, 1)])
            for k in ("a", "b", "w", "h", "u", "s"):
                it.pop(k)
        if id(p) in scr:
            it["g"] = "screens"
        out.append(([id(p)], it))
    for k, ps in fittings:
        c, axes, half = _box_of(ps)
        if max(half) < 6:
            continue                                   # a screw that happens to sit in a fitting's folder
        it = {"t": "box", "k": k, "c": r1(to(c)), "ax": [r4(D.unit(vec(x))) for x in axes], "half": [round(h, 1) for h in half]}
        if k == "screen" or any(id(p) in scr for p in ps):
            it["g"] = "screens"
        out.append(([id(p) for p in ps], it))
    for p in loose:
        if p.size < 12:
            continue                                   # bolts, nuts, washers: too small to matter in the view
        k = "plate" if p.half[2] < 0.2 * p.half[1] and p.half[1] > 25 else "part"
        it = {"t": "box", "k": k, "c": r1(to(p.c)), "ax": [r4(D.unit(vec(x))) for x in p.axes], "half": [round(h, 1) for h in p.half]}
        if k == "plate":
            poly = plate_outline(p)
            if poly:
                it["poly"] = poly
        if id(p) in scr:
            it["g"] = "screens"
        out.append(([id(p)], it))
    return out, ext


def item_box(it):
    """Lowest and highest corner of an item (Vektor frame)."""
    if it["t"] == "bar":
        a, b, u = it["a"], it["b"], it["u"]
        d = [b[i] - a[i] for i in range(3)]
        n = sum(x * x for x in d) ** 0.5 or 1.0
        ax = [x / n for x in d]
        v = [ax[1] * u[2] - ax[2] * u[1], ax[2] * u[0] - ax[0] * u[2], ax[0] * u[1] - ax[1] * u[0]]
        e = [abs(u[i]) * it["w"] / 2 + abs(v[i]) * it["h"] / 2 for i in range(3)]
        return [min(a[i], b[i]) - e[i] for i in range(3)], [max(a[i], b[i]) + e[i] for i in range(3)]
    c, ax, h = it["c"], it["ax"], it["half"]
    ext = [sum(abs(ax[j][i]) * h[j] for j in range(3)) for i in range(3)]
    return [c[i] - ext[i] for i in range(3)], [c[i] + ext[i] for i in range(3)]


def assemble(items, extrusion, name=""):
    """The upper-rig model from the chosen items: positions relative to the frame's own reference (x and z from
    the middle of the frame, y from its bottom), the frame's size, and whether it is extrusion. The screens are
    left out of the frame's size so a wide triple-monitor stand doesn't make the frame look wider."""
    if not items:
        return None
    # the frame's own box: its profile bars when it's extrusion (a handbrake or shifter hanging off one side
    # mustn't move the centre line), else everything but the screens
    frame = ([it for it in items if it["t"] == "bar" and it.get("g") != "screens"] if extrusion else []) or \
        [it for it in items if it.get("g") != "screens"] or items
    boxes = [item_box(it) for it in frame]
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]
    ref = [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2]
    sh = lambda v: [round(v[0] - ref[0], 1), round(v[1] - ref[1], 1), round(v[2] - ref[2], 1)]
    out = []
    for it in items:
        it = dict(it)
        for k in ("a", "b", "c"):
            if k in it:
                it[k] = sh(it[k])
        out.append(it)
    out.sort(key=lambda it: (it.get("g") == "screens", it["t"] != "bar"))
    return {"v": 1, "name": str(name)[:80], "extrusion": bool(extrusion),
            "size": {"length": round(hi[2] - lo[2], 1), "width": round(hi[0] - lo[0], 1), "height": round(hi[1] - lo[1], 1)},
            "ref": [round(x, 1) for x in ref], "screens": any(it.get("g") == "screens" for it in items), "items": out[:2500]}


# ---------------------------------------------------------------- a model that is only an upper rig
def detect_upper(parts):
    """A model with no motion platform: an upper rig on its own (frame, seat, wheel, pedals...). Works out which
    way is up and which way is forward. Returns a proposal dict like detect_hexapod's, or None."""
    solid = [p for p in parts if p.leaf]
    if len(solid) < 3:
        return None
    members, fittings, loose = gather(solid)
    kinds = {k for k, _ in fittings}
    ext = is_extrusion(members, loose)
    if not (ext or kinds & {"seat", "wheel", "wheelbase", "pedals"}):
        return None
    k = _up_index(members, fittings, solid)
    up = [0.0, 0.0, 0.0]
    up[k] = 1.0
    # monitors and seat backs are above the frame: if most of the volume is below the middle, it's upside down
    mid = (min(p.low(up) for p in solid) + max(D._high(p, up) for p in solid)) / 2
    vol = lambda ps: sum(D._volume(p) for p in ps)
    if k == 0 and vol([p for p in solid if D.dot(p.c, up) > mid]) < vol([p for p in solid if D.dot(p.c, up) < mid]) * 0.5:
        up = D.scl(up, -1)
    x, y = D._perp(up)
    cen = D.mean([p.c for p in solid])
    # forward: from the seat towards the pedals (or the wheel); else along the longest horizontal spread
    fit = {k: D.mean([q.c for q in ps]) for k, ps in fittings}
    fwd = None
    for a, b in (("seat", "pedals"), ("seat", "wheel"), ("seat", "wheelbase"), ("wheel", "pedals")):
        if a in fit and b in fit:
            d = D.sub(fit[b], fit[a])
            d = D.sub(d, D.scl(up, D.dot(d, up)))
            if D.norm(d) > 100:
                fwd = D.unit(d)
                # a frame is built square to the model's axes: take the nearest one, with the seat-to-pedals sign
                k2 = max((i for i in range(3) if i != k), key=lambda i: abs(fwd[i]))
                if abs(fwd[k2]) > 0.8:
                    fwd = [0.0, 0.0, 0.0]
                    fwd[k2] = 1.0 if d[k2] > 0 else -1.0
                break
    evidence = []
    if fwd is None:
        pts = [p.c for p in solid]
        sx = max(D.dot(q, x) for q in pts) - min(D.dot(q, x) for q in pts)
        sy = max(D.dot(q, y) for q in pts) - min(D.dot(q, y) for q in pts)
        fwd = y if sy >= sx else x
    else:
        evidence.append("Forward is from the seat towards the " + ("pedals" if "pedals" in fit else "wheel"))
    floor = min(p.low(up) for p in solid)
    origin = D.sub(cen, D.scl(up, D.dot(cen, up) - floor))
    found = sorted(kinds - {"accessory"})
    evidence.insert(0, (f"{len(members)} lengths of aluminium profile" if ext else "A frame that isn't aluminium profile") +
                    (", " + ", ".join(found) if found else ""))
    return {"kind": "upper", "subtype": "extrusion" if ext else "frame", "up": up, "origin": origin, "centre": origin,
            "fwd": fwd, "evidence": evidence, "warnings": [], "extrusion": ext,
            "confidence": round(min(1.0, 0.5 + 0.1 * len(found) + 0.2 * ext), 2)}


def _up_index(members, fittings, solid):
    """Which CAD axis is up for an upper rig on its own. Monitors stand upright (their height is up); otherwise a
    frame is mostly horizontal bars, so up is the axis the fewest metres of bar run along; otherwise the thin
    direction of the biggest flat parts."""
    snap = lambda v: max(range(3), key=lambda i: abs(v[i]))
    mons = [p for k, ps in fittings if k == "screen" for p in ps]
    if mons:
        votes = [0.0, 0.0, 0.0]
        for p in mons:
            votes[snap(p.axes[1])] += p.half[0] * p.half[1]
        return max(range(3), key=lambda i: votes[i])
    if len(members) >= 4:
        run = [0.0, 0.0, 0.0]
        for p, m in members:
            run[snap(m[0])] += m[3]
        order = sorted(range(3), key=lambda i: run[i])
        if run[order[0]] < 0.7 * run[order[1]]:
            return order[0]
    up = D.up_axis(solid)
    return snap(up) if up else 1


def upper_frame(det, flip):
    f = D.scl(det["fwd"], -1) if flip else det["fwd"]
    return D.frame(det["up"], f, det["origin"])[0]
