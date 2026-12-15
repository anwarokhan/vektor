"""Write small synthetic STEP assemblies for the CAD import tests (boxes only, AP214 structure)."""
import math


def _v(a):
    return "(" + ",".join(f"{x:.6f}" for x in a) + ")"


def unit(a):
    n = math.sqrt(sum(x * x for x in a)) or 1.0
    return [x / n for x in a]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


class StepWriter:
    def __init__(self, unit_entity="(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))"):
        self.lines, self.n = [], 0
        self.unit = self.add(unit_entity)
        self.ctx = self.add(f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNIT_ASSIGNED_CONTEXT((#{self.unit}))REPRESENTATION_CONTEXT('',''))")
        self.app = self.add("APPLICATION_CONTEXT('automotive design')")
        self.pctx = self.add(f"PRODUCT_CONTEXT('',#{self.app},'mechanical')")
        self.pdctx = self.add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{self.app},'design')")
        self.root_pd, self.root_rep = self._product("Rig", [])

    def add(self, s):
        self.n += 1
        self.lines.append(f"#{self.n}={s};")
        return self.n

    def placement(self, origin, z=(0, 0, 1), x=(1, 0, 0)):
        p = self.add(f"CARTESIAN_POINT('',{_v(origin)})")
        dz = self.add(f"DIRECTION('',{_v(unit(z))})")
        dx = self.add(f"DIRECTION('',{_v(unit(x))})")
        return self.add(f"AXIS2_PLACEMENT_3D('',#{p},#{dz},#{dx})")

    def _product(self, name, items):
        pr = self.add(f"PRODUCT('{name}','{name}','',(#{self.pctx}))")
        pdf = self.add(f"PRODUCT_DEFINITION_FORMATION('','',#{pr})")
        pd = self.add(f"PRODUCT_DEFINITION('design','',#{pdf},#{self.pdctx})")
        pds = self.add(f"PRODUCT_DEFINITION_SHAPE('','',#{pd})")
        ax = self.placement((0, 0, 0))
        rep = self.add(f"SHAPE_REPRESENTATION('{name}',({','.join('#' + str(i) for i in [ax] + items)}),#{self.ctx})")
        self.add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{rep})")
        return pd, (rep, ax)

    def box(self, name, centre, axes, half):
        """A part: a box with half sizes `half` along the unit vectors `axes`, centred at `centre` (mm)."""
        pts = []
        for i in (-1, 1):
            for j in (-1, 1):
                for k in (-1, 1):
                    pts.append(self.add(f"CARTESIAN_POINT('',{_v([i * half[0], j * half[1], k * half[2]])})"))
        pd, (rep, ax_local) = self._product(name, pts)
        nauo = self.add(f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{name}:{self.n}','{name}','',#{self.root_pd},#{pd},$)")
        pds = self.add(f"PRODUCT_DEFINITION_SHAPE('','',#{nauo})")
        ax_parent = self.placement(centre, axes[2], axes[0])
        idt = self.add(f"ITEM_DEFINED_TRANSFORMATION('','',#{ax_local},#{ax_parent})")
        rr = self.add(f"(REPRESENTATION_RELATIONSHIP('','',#{rep},#{self.root_rep[0]})"
                      f"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#{idt})SHAPE_REPRESENTATION_RELATIONSHIP())")
        self.add(f"CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#{rr},#{pds})")

    def segment(self, name, a, b, thick, side=None):
        """A slender box from a to b; `side` sets the direction of the middle axis."""
        d = [b[i] - a[i] for i in range(3)]
        L = math.sqrt(sum(x * x for x in d))
        u = unit(d)
        s = unit(side) if side else unit(cross(u, [0, 0, 1] if abs(u[2]) < 0.9 else [1, 0, 0]))
        s = unit([s[i] - sum(s[j] * u[j] for j in range(3)) * u[i] for i in range(3)])
        w = cross(u, s)
        c = [(a[i] + b[i]) / 2 for i in range(3)]
        self.box(name, c, [u, s, w], [L / 2, thick[0], thick[1]])

    def text(self):
        return ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('rig.step','',(''),(''),'','','');\n"
                "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n" + "\n".join(self.lines) + "\nENDSEC;\nEND-ISO-10303-21;\n")


def hex_legs(p):
    """Same geometry as rigs_config.hex_legs, in CAD axes with Z up (x = right, y = forward), mm."""
    out = []
    rotary = p.get("type", "rotary") == "rotary"
    sign = 1 if p.get("arm_dir", "out") == "out" else -1
    for k in range(3):
        phi = math.radians(p["rotation"] + 120 * k)
        perp = [math.cos(phi), -math.sin(phi), 0.0]
        for s in (-1, 1):
            b = phi + s * math.radians(p["base_angle"])
            piv = [p["base_radius"] * math.sin(b), p["base_radius"] * math.cos(b), p["pivot_height"]]
            low = [piv[i] + s * sign * p["arm_length"] * perp[i] for i in range(3)] if rotary else list(piv)
            g = phi + s * math.radians(p["top_angle"])
            up = [p["top_radius"] * math.sin(g), p["top_radius"] * math.cos(g), 0.0]
            h = math.hypot(up[0] - low[0], up[1] - low[1])
            up[2] = low[2] + math.sqrt(p["rod_length"] ** 2 - h * h)
            out.append({"pivot": piv, "axis": [math.sin(phi), math.cos(phi), 0.0], "lower": low, "upper": up})
    top = min(L["upper"][2] for L in out)
    for L in out:
        L["upper"][2] = top
    return out


ROTARY = {"type": "rotary", "base_radius": 300.0, "base_angle": 20.0, "pivot_height": 230.0, "arm_length": 175.0,
          "arm_dir": "out", "rod_length": 320.0, "top_radius": 400.0, "top_angle": 12.0, "rotation": 0.0}
LINEAR = {"type": "linear", "base_radius": 420.0, "base_angle": 18.0, "pivot_height": 80.0, "arm_length": 0.0,
          "rod_length": 640.0, "top_radius": 330.0, "top_angle": 14.0, "rotation": 0.0}


def hexapod(p=ROTARY, up="z", named=True, cockpit=False, big_upper=False):
    """A hexapod model: base and top plates, motors, crank arms, ball joints and rods; with cockpit=True, an
    upper rig on top: a frame 1400 x 600 centred 200 mm ahead of the platform centre and a seat behind."""
    legs = hex_legs(p)
    rot = (lambda v: [v[0], v[2], -v[1]]) if up == "y" else (lambda v: list(v))     # Y-up CAD: forward -> -Z
    w = StepWriter()
    nm = (lambda a, b: a) if named else (lambda a, b: b)
    X, Y, Z = rot([1, 0, 0]), rot([0, 1, 0]), rot([0, 0, 1])
    w.box(nm("Base plate", "Body1"), rot([0, 0, 6]), [X, Y, Z], [520, 520, 6])
    top_h = legs[0]["upper"][2]
    w.box(nm("Top plate", "Body2"), rot([0, 0, top_h + 30]), [X, Y, Z], [460, 460, 8])
    for L in legs:
        if p["type"] == "rotary":
            ax = L["axis"]
            w.box(nm("Motor gearbox", "Body3"), rot([L["pivot"][i] - ax[i] * 95 for i in range(3)]),
                  [rot(ax), rot(cross(ax, [0, 0, 1])), Z], [95, 45, 45])
            d = unit([L["lower"][i] - L["pivot"][i] for i in range(3)])
            a = [L["pivot"][i] - d[i] * 15 for i in range(3)]
            b = [L["lower"][i] + d[i] * 15 for i in range(3)]
            w.segment(nm("Crank arm", "Body4"), rot(a), rot(b), (15, 6), side=rot(cross(ax, d)))
        w.box(nm("Ball joint", "Body5"), rot(L["lower"]), [X, Y, Z], [20, 20, 20])
        w.box(nm("Ball joint", "Body5"), rot(L["upper"]), [X, Y, Z], [20, 20, 20])
        w.segment(nm("Rod", "Body6") if p["type"] == "rotary" else nm("Linear actuator", "Body6"), rot(L["lower"]), rot(L["upper"]),
                  (8, 8) if p["type"] == "rotary" else (30, 30))
    if cockpit:
        w.box(nm("Upper frame", "Body7"), rot([0, 200, top_h + 38 + 40]), [X, Y, Z], [300, 700, 40])
        w.box(nm("Seat", "Body8"), rot([0, -150, top_h + 38 + 80 + 260]), [X, Y, Z], [260, 280, 260])
    if big_upper:   # a full rig: a wide, heavy upper rig with plates bigger than the base (monitor shelf, deck)
        w.box(nm("Monitor shelf", "Body9"), rot([0, 300, top_h + 900]), [X, Y, Z], [900, 400, 10])
        w.box(nm("Seat", "Body8"), rot([0, -150, top_h + 38 + 80 + 260]), [X, Y, Z], [260, 280, 260])
        w.box(nm("Deck", "Body10"), rot([0, 0, top_h + 60]), [X, Y, Z], [700, 800, 12])
    return w.text(), legs


def sfx4(length=1000.0, width=600.0, casing=430.0, stroke_in_name=True):
    """Four actuators upright at the corners, a cockpit frame on top and a floor plate."""
    w = StepWriter()
    w.box("Floor", [0, 0, 5], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [700, 900, 5])
    for x in (-width / 2, width / 2):
        for y in (-length / 2, length / 2):
            w.box("SFX-100 actuator" if stroke_in_name else "Actuator", [x, y, 40 + casing / 2], [[0, 0, 1], [1, 0, 0], [0, 1, 0]], [casing / 2, 50, 50])
    w.box("Cockpit frame", [0, 150, 40 + casing + 120], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [360, 800, 40])
    w.box("Seat", [0, -120, 40 + casing + 420], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [260, 280, 260])
    return w.text()


def upper_rig(monitors=True, named=True):
    """An upper rig on its own, Y-up like Fusion and SolidWorks: a 40 x 40 / 80 x 40 aluminium profile frame,
    a seat at the back, a wheel and pedals at the front, and three monitors on a bar above the wheel."""
    w = StepWriter()
    X, Y, Z = [1, 0, 0], [0, 1, 0], [0, 0, 1]            # Y up, +Z forward, +X to the driver's left
    nm = (lambda a: a) if named else (lambda a: "Component")
    for x in (-280, 280):                                  # long rails, 80 x 40 on edge
        w.segment(nm("Profile 8040 rail"), [x, 40, -700], [x, 40, 700], (20, 40), side=X)
    for z in (-660, -200, 300, 660):                       # cross members 40 x 40
        w.segment(nm("Profile 4040 cross"), [-260, 20, z], [260, 20, z], (20, 20), side=Y)
    for x in (-280, 280):                                  # uprights for the wheel deck
        w.segment(nm("Profile 4040 upright"), [x, 80, 250], [x, 600, 250], (20, 20), side=X)
    w.segment(nm("Profile 4040 deck"), [-260, 620, 250], [260, 620, 250], (20, 20), side=Y)
    w.box("Racing seat", [0, 420, -450], [Y, X, Z], [380, 270, 300])
    w.box("Steering wheel", [0, 700, 120], [X, Y, Z], [150, 140, 30])
    w.box("Pedal set", [0, 160, 560], [X, Z, Y], [190, 160, 120])
    if monitors:
        w.segment("Monitor stand bar", [-700, 900, 330], [700, 900, 330], (20, 20), side=Y)
        w.box("Monitor centre", [0, 950, 300], [X, Y, Z], [360, 210, 30])
        for s in (-1, 1):
            d = unit([1, 0, -s * 0.8]) if s > 0 else unit([1, 0, 0.8])
            w.box("Monitor side", [s * 650, 950, 0], [d, Y, cross(d, Y)], [360, 210, 30])
    return w.text()
