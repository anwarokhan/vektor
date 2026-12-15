"""A small STEP (ISO 10303-21) reader: the assembly tree, where each part sits, and its outline.

Pure Python and standard library. It doesn't build surfaces; it collects, for every part occurrence:
  * its name and product name,
  * its placement in the assembly (4x4 transform, millimetres),
  * the box around the part in the part's own axes (from the B-rep's points),
  * cylinder axes and sphere or torus centres found in its faces (useful for shafts and ball joints).
That is enough to recognise actuators, crank arms, rods and joints in a motion-rig model.
Works on AP203/AP214/AP242 files from Fusion, SolidWorks, Onshape, Inventor and FreeCAD.
"""
import math
import re

_ENT = re.compile(r"#(\d+)\s*=\s*((?:[^;']|'(?:[^']|'')*')*);")
_REF = re.compile(r"#(\d+)")
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?"
_TRIPLE = re.compile(r"\(\s*(" + _NUM + r")\s*,\s*(" + _NUM + r")\s*(?:,\s*(" + _NUM + r")\s*)?\)")
# entity types that lead from a shape to its points; everything else is ignored while walking geometry
_WALK = ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "CLOSED_SHELL", "OPEN_SHELL", "ADVANCED_FACE", "FACE_SURFACE",
         "FACE_OUTER_BOUND", "FACE_BOUND", "EDGE_LOOP", "ORIENTED_EDGE", "EDGE_CURVE", "VERTEX_POINT",
         "SHELL_BASED_SURFACE_MODEL", "GEOMETRIC_CURVE_SET", "GEOMETRIC_SET", "MAPPED_ITEM", "REPRESENTATION_MAP",
         "ADVANCED_BREP_SHAPE_REPRESENTATION", "MANIFOLD_SURFACE_SHAPE_REPRESENTATION", "SHAPE_REPRESENTATION",
         "FACETED_BREP", "POLY_LOOP", "CARTESIAN_POINT", "CYLINDRICAL_SURFACE", "SPHERICAL_SURFACE", "TOROIDAL_SURFACE",
         "B_SPLINE_CURVE_WITH_KNOTS", "SURFACE_CURVE", "SEAM_CURVE", "TRIMMED_CURVE", "CIRCLE", "ELLIPSE")


class StepError(ValueError):
    pass


def _strings(args):
    return re.findall(r"'((?:[^']|'')*)'", args)


def _name(s):
    s = s.replace("''", "'")
    # \X\hh and \X2\hhhh..\X0\ encodings
    s = re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"\\X2\\((?:[0-9A-Fa-f]{4})+)\\X0\\", lambda m: "".join(chr(int(m.group(1)[i:i + 4], 16)) for i in range(0, len(m.group(1)), 4)), s)
    return _fix_codepage(s.strip())


def _fix_codepage(s):
    """Some CAD programs write names in the PC's own code page (Chinese GBK, Cyrillic 1251, Japanese Shift-JIS)
    instead of STEP's escapes, so they arrive as accented gibberish. Real Western names are mostly plain ASCII
    with the odd accent; when most letters aren't, try the common code pages and keep one that reads as one
    script."""
    hi = [c for c in s if 127 < ord(c) < 256]
    if not hi or any(ord(c) > 255 for c in s):
        return s
    letters = [c for c in s if c.isalpha()]
    if len(hi) < 0.4 * max(1, len(letters)):
        return s
    try:
        raw = s.encode("latin-1")
    except UnicodeEncodeError:
        return s
    best = None
    for cp, block in (("utf-8", None), ("gbk", (0x4E00, 0x9FFF)), ("cp1251", (0x0400, 0x04FF)), ("shift_jis", (0x3040, 0x9FFF))):
        try:
            t = raw.decode(cp)
        except UnicodeDecodeError:
            continue
        wide = [c for c in t if ord(c) > 127]
        if not wide:
            continue
        good = sum(1 for c in wide if (block is None and c.isalpha()) or (block and block[0] <= ord(c) <= block[1])
                   or c in "\u3000\uff08\uff09\uff0c\u3001\u2014\u00b7\uff1a")
        score = good / len(wide)
        if cp == "gbk":       # everyday Chinese sits in GB2312's first level (lead bytes B0-D7); Cyrillic read as GBK doesn't
            common = sum(1 for c in wide if 0xB0 <= c.encode("gbk")[0] <= 0xD7)
            score *= 0.5 + 0.5 * common / len(wide)
        if score > 0.9 and (best is None or score > best[0]):
            best = (score, t)
    return best[1] if best else s


def _mat_mul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _apply(M, p):
    return [M[0][0] * p[0] + M[0][1] * p[1] + M[0][2] * p[2] + M[0][3],
            M[1][0] * p[0] + M[1][1] * p[1] + M[1][2] * p[2] + M[1][3],
            M[2][0] * p[0] + M[2][1] * p[1] + M[2][2] * p[2] + M[2][3]]


def _rot(M, v):
    return [M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2], M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
            M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2]]


def _inverse(M):
    R = [[M[j][i] for j in range(3)] for i in range(3)]          # orthonormal rotation
    t = [M[0][3], M[1][3], M[2][3]]
    ti = [-(R[i][0] * t[0] + R[i][1] * t[1] + R[i][2] * t[2]) for i in range(3)]
    return [R[0] + [ti[0]], R[1] + [ti[1]], R[2] + [ti[2]], [0, 0, 0, 1]]


IDENTITY = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]


class Step:
    def __init__(self, text):
        i, j = text.find("DATA;"), text.rfind("ENDSEC;")
        if i < 0 or j < i or not text.lstrip().startswith("ISO-10303-21"):
            raise StepError("This isn't a STEP file (ISO 10303-21).")
        self.raw = {int(m.group(1)): m.group(2).strip() for m in _ENT.finditer(text, i + 5, j)}
        if not self.raw:
            raise StepError("The STEP file has no data.")
        self.type = {k: self._type(v) for k, v in self.raw.items()}
        self.scale = self._units()
        self._pts = {}

    @staticmethod
    def _type(v):
        if v.startswith("("):
            return "(" + " ".join(re.findall(r"([A-Z_][A-Z0-9_]*)\s*\(", v)) + ")"
        k = v.find("(")
        return v[:k].strip() if k > 0 else v

    def refs(self, k):
        return [int(x) for x in _REF.findall(self.raw.get(k, ""))]

    def of_type(self, *names):
        return [k for k, t in self.type.items() if t in names]

    # ---------- units: everything is returned in millimetres
    def _units(self):
        for k, t in self.type.items():
            if t.startswith("(") and "LENGTH_UNIT" in t:
                v = self.raw[k]
                if "CONVERSION_BASED_UNIT" in t:
                    name = (_strings(v) or [""])[0].upper()
                    if "INCH" in name:
                        return 25.4
                    if "FOOT" in name:
                        return 304.8
                if "SI_UNIT" in t:
                    m = re.search(r"SI_UNIT\s*\(\s*(\.\w+\.|\$)\s*,\s*\.METRE\.", v)
                    prefix = (m.group(1) if m else "$").strip(".")
                    return {"MILLI": 1.0, "CENTI": 10.0, "DECI": 100.0, "$": 1000.0, "": 1000.0, "MICRO": 0.001, "KILO": 1e6}.get(prefix, 1.0)
        return 1.0

    # ---------- basic geometry
    def point(self, k):
        if k not in self._pts:
            m = _TRIPLE.search(self.raw[k])
            if not m:
                raise StepError(f"bad point #{k}")
            self._pts[k] = [float(m.group(1)) * self.scale, float(m.group(2)) * self.scale, float(m.group(3) or 0) * self.scale]
        return self._pts[k]

    def direction(self, k):
        m = _TRIPLE.search(self.raw[k])
        v = [float(m.group(1)), float(m.group(2)), float(m.group(3) or 0)]
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def placement(self, k):
        """AXIS2_PLACEMENT_3D -> 4x4 matrix (columns: x, y, z axes; last column: origin, mm)."""
        r = self.refs(k)
        o = self.point(r[0])
        z = self.direction(r[1]) if len(r) > 1 and self.type.get(r[1]) == "DIRECTION" else [0.0, 0.0, 1.0]
        xd = self.direction(r[2]) if len(r) > 2 and self.type.get(r[2]) == "DIRECTION" else ([1.0, 0.0, 0.0] if abs(z[0]) < 0.9 else [0.0, 1.0, 0.0])
        d = sum(a * b for a, b in zip(xd, z))
        x = [a - d * b for a, b in zip(xd, z)]
        n = math.sqrt(sum(v * v for v in x)) or 1.0
        x = [v / n for v in x]
        y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
        return [[x[0], y[0], z[0], o[0]], [x[1], y[1], z[1], o[1]], [x[2], y[2], z[2], o[2]], [0, 0, 0, 1]]

    # ---------- products and the assembly tree
    def assembly(self):
        """List of occurrences: dict(path, name, product, depth, M (world, mm), pd, leaf)."""
        product_name = {}
        for k in self.of_type("PRODUCT"):
            s = _strings(self.raw[k])
            product_name[k] = _name(s[0] if s else f"#{k}") or _name(s[1] if len(s) > 1 else "")
        pdf_product = {}
        for k in self.of_type("PRODUCT_DEFINITION_FORMATION", "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE"):
            r = [x for x in self.refs(k) if self.type.get(x) == "PRODUCT"]
            if r:
                pdf_product[k] = r[0]
        pd_name = {}
        for k in self.of_type("PRODUCT_DEFINITION", "PRODUCT_DEFINITION_WITH_ASSOCIATED_DOCUMENTS"):
            r = [x for x in self.refs(k) if x in pdf_product]
            pd_name[k] = product_name.get(pdf_product.get(r[0]), f"#{k}") if r else f"#{k}"
        # product definition -> its shape representation
        pds_of = {}
        for k in self.of_type("PRODUCT_DEFINITION_SHAPE"):
            r = self.refs(k)
            if r:
                pds_of[k] = r[0]
        pd_rep = {}
        for k in self.of_type("SHAPE_DEFINITION_REPRESENTATION"):
            r = self.refs(k)
            if len(r) >= 2 and pds_of.get(r[0]) in pd_name:
                pd_rep[pds_of[r[0]]] = r[1]
        # occurrence transforms
        nauo = {}
        for k in self.of_type("NEXT_ASSEMBLY_USAGE_OCCURRENCE"):
            s = _strings(self.raw[k])
            r = [x for x in self.refs(k) if x in pd_name]
            if len(r) >= 2:
                nauo[k] = {"parent": r[0], "child": r[1], "name": _name(s[1] if len(s) > 1 else "") or _name(s[0] if s else ""), "M": IDENTITY}
        for k in self.of_type("CONTEXT_DEPENDENT_SHAPE_REPRESENTATION"):
            r = self.refs(k)
            if len(r) < 2:
                continue
            rel, pds = r[0], r[1]
            n = pds_of.get(pds)
            if n not in nauo:
                continue
            rr = self.raw.get(rel, "")
            m = re.search(r"REPRESENTATION_RELATIONSHIP\s*\(\s*(?:'[^']*'|\$)\s*,\s*(?:'[^']*'|\$)\s*,\s*#(\d+)\s*,\s*#(\d+)", rr)
            t = re.search(r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION\s*\(\s*#(\d+)", rr)
            if not (m and t):
                continue
            rep1, rep2 = int(m.group(1)), int(m.group(2))
            idt = self.refs(int(t.group(1)))
            if len(idt) < 2:
                continue
            a1, a2 = self.placement(idt[0]), self.placement(idt[1])
            child_rep = pd_rep.get(nauo[n]["child"])
            # the transform maps the child's placement onto the parent's; which item is which depends on the
            # order of the two representations
            if child_rep == rep2 and child_rep != rep1:
                a1, a2 = a2, a1
            nauo[n]["M"] = _mat_mul(a2, _inverse(a1))
        # SolidWorks names every occurrence NAUO<n>: call it after its part instead, numbered like Fusion does
        count = {}
        for k in sorted(nauo):
            n = nauo[k]
            if not n["name"] or re.fullmatch(r"NAUO\d+", n["name"]):
                base = pd_name.get(n["child"], "") or "Part"
                count[base] = count.get(base, 0) + 1
                n["name"] = f"{base}:{count[base]}"
        children = {}
        for k, n in nauo.items():
            children.setdefault(n["parent"], []).append(k)
        roots = [p for p in pd_name if p not in {n["child"] for n in nauo.values()}]
        roots = [r for r in roots if r in children] or roots
        out = []

        def walk(pd, M, path, depth, name):
            kids = children.get(pd, [])
            out.append({"path": path, "name": name, "product": pd_name.get(pd, ""), "depth": depth, "M": M, "pd": pd,
                        "leaf": not kids, "rep": pd_rep.get(pd)})
            if depth > 12:
                return
            for k in kids:
                n = nauo[k]
                walk(n["child"], _mat_mul(M, n["M"]), path + "/" + (n["name"] or pd_name.get(n["child"], "")), depth + 1,
                     n["name"] or pd_name.get(n["child"], ""))
        for r in roots:
            walk(r, IDENTITY, pd_name.get(r, ""), 0, pd_name.get(r, ""))
        return out

    # ---------- what a part's shape contains (local coordinates)
    def shape_summary(self, rep):
        """Box, point count, cylinders and sphere/torus centres reachable from a shape representation."""
        if not hasattr(self, "_srr"):
            self._srr = {}
            for k in self.of_type("SHAPE_REPRESENTATION_RELATIONSHIP"):
                r = self.refs(k)
                if len(r) >= 2:
                    self._srr.setdefault(r[0], set()).add(r[1])
                    self._srr.setdefault(r[1], set()).add(r[0])
        reps = {rep} | self._srr.get(rep, set())
        lo, hi = [math.inf] * 3, [-math.inf] * 3
        cyl, sph, arcs, vtx, vseen = [], [], [], [], set()
        seen, stack, n = set(), list(reps), 0
        while stack:
            k = stack.pop()
            if k in seen:
                continue
            seen.add(k)
            t = self.type.get(k, "")
            if t == "CARTESIAN_POINT":
                p = self.point(k)
                n += 1
                for i in range(3):
                    if p[i] < lo[i]:
                        lo[i] = p[i]
                    if p[i] > hi[i]:
                        hi[i] = p[i]
                continue
            if t == "EDGE_CURVE":                     # a round edge's extent, not just its end points (added below)
                r = self.refs(k)
                if len(r) >= 3:
                    g = r[2]
                    if self.type.get(g) in ("SURFACE_CURVE", "SEAM_CURVE") and self.refs(g):
                        g = self.refs(g)[0]
                    if self.type.get(g) in ("CIRCLE", "ELLIPSE"):
                        rc = self.refs(g)
                        nums = [float(x) * self.scale for x in re.findall(_NUM, self.raw[g].split("#" + str(rc[0]))[-1])] if rc else []
                        if rc and nums:
                            a = nums[0]
                            b = nums[1] if self.type[g] == "ELLIPSE" and len(nums) > 1 else a
                            same = not re.search(r",\s*\.F\.\s*\)\s*;?\s*$", self.raw[k])
                            arcs.append((rc[0], a, b, r[0], r[1], same))
                    elif g not in seen:
                        stack.append(r[2])            # splines: their control points bound them
                for v in r[:2]:                       # the edge's end points: the part's true corners
                    if v not in vseen and len(vtx) < 6000:
                        vseen.add(v)
                        vr = self.refs(v)
                        if vr and self.type.get(vr[0]) == "CARTESIAN_POINT":
                            vtx.append(self.point(vr[0]))
                stack.extend(r[:2])
                continue
            if t in ("CIRCLE", "ELLIPSE"):
                continue
            if t in ("CYLINDRICAL_SURFACE", "SPHERICAL_SURFACE", "TOROIDAL_SURFACE"):
                r = self.refs(k)
                nums = re.findall(_NUM, self.raw[k].split("#" + str(r[0]))[-1]) if r else []
                rad = float(nums[0]) * self.scale if nums else 0.0
                P = self.placement(r[0])
                o, ax = [P[0][3], P[1][3], P[2][3]], [P[0][2], P[1][2], P[2][2]]
                (cyl if t == "CYLINDRICAL_SURFACE" else sph).append({"p": o, "d": ax, "r": rad, "kind": t[:3]})
                continue
            if t not in _WALK and k not in reps:
                continue
            stack.extend(self.refs(k))
        if n == 0:
            return None
        # Round edges reach past their end points: add the furthest points of each arc that lie on the arc itself
        # (the edge runs counter-clockwise round the curve from start to end, or the other way if not same sense)
        for pk, a, b, v1, v2, same in arcs:
            P = self.placement(pk)
            c, ex, ey = [P[i][3] for i in range(3)], [P[i][0] for i in range(3)], [P[i][1] for i in range(3)]

            def ang(v):
                p = self.point(self.refs(v)[0]) if self.refs(v) else c
                d = [p[i] - c[i] for i in range(3)]
                return math.atan2(sum(d[i] * ey[i] for i in range(3)) / (b or 1), sum(d[i] * ex[i] for i in range(3)) / (a or 1))
            if v1 == v2:
                start, span = 0.0, 2 * math.pi
            else:
                t1, t2 = ang(v1), ang(v2)
                if not same:
                    t1, t2 = t2, t1
                start, span = t1, (t2 - t1) % (2 * math.pi)
            for q_ang in (0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi):
                if (q_ang - start) % (2 * math.pi) > span + 1e-9:
                    continue
                u, v = a * math.cos(q_ang), b * math.sin(q_ang)
                q = [c[i] + ex[i] * u + ey[i] * v for i in range(3)]
                n += 1
                for i in range(3):
                    lo[i], hi[i] = min(lo[i], q[i]), max(hi[i], q[i])
        return {"lo": lo, "hi": hi, "points": n, "cyl": cyl[:200], "sph": sph[:60], "vtx": vtx}


def load(path):
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return Step(text)


def parts(step):
    """Occurrences with their local shape summary and world placement. Sub-assemblies get the union box of
    their children, in their own axes."""
    occ = step.assembly()
    cache = {}
    for o in occ:
        if o["leaf"] and o["rep"] is not None:
            if o["rep"] not in cache:
                cache[o["rep"]] = step.shape_summary(o["rep"])
            o["shape"] = cache[o["rep"]]
        else:
            o["shape"] = None
    by_path = {o["path"]: o for o in occ}
    # sub-assembly boxes, deepest first
    for o in sorted(occ, key=lambda x: -x["depth"]):
        if o["leaf"]:
            continue
        kids = [c for c in occ if c["depth"] == o["depth"] + 1 and c["path"].startswith(o["path"] + "/") and c.get("shape")]
        if not kids:
            continue
        inv = _inverse(o["M"])
        lo, hi, npts = [math.inf] * 3, [-math.inf] * 3, 0
        for c in kids:
            L = _mat_mul(inv, c["M"])
            s = c["shape"]
            for x in (s["lo"][0], s["hi"][0]):
                for y in (s["lo"][1], s["hi"][1]):
                    for z in (s["lo"][2], s["hi"][2]):
                        p = _apply(L, [x, y, z])
                        for i in range(3):
                            lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
            npts += s["points"]
        o["shape"] = {"lo": lo, "hi": hi, "points": npts, "cyl": [], "sph": []}
    del by_path
    return occ


def world_box(o):
    """Oriented box in world space: centre, three unit axes, three half sizes (mm)."""
    s, M = o["shape"], o["M"]
    c = _apply(M, [(a + b) / 2 for a, b in zip(s["lo"], s["hi"])])
    axes = [[M[0][i], M[1][i], M[2][i]] for i in range(3)]
    half = [(b - a) / 2 for a, b in zip(s["lo"], s["hi"])]
    return c, axes, half


def world_vertices(o):
    """The part's edge end points in world space (mm), for measuring its true cross-section."""
    s, M = o.get("shape") or {}, o["M"]
    return [_apply(M, p) for p in s.get("vtx", [])]


def world_features(o):
    s, M = o["shape"], o["M"]
    cyl = [{"p": _apply(M, c["p"]), "d": _rot(M, c["d"]), "r": c["r"]} for c in s.get("cyl", [])]
    sph = [{"p": _apply(M, c["p"]), "r": c["r"], "kind": c["kind"]} for c in s.get("sph", [])]
    return cyl, sph
