"""Rig geometry (actuator placement, hexapod layout) and named rig profiles.

A rig profile is everything about the physical rig: which rig, the SFX4 calibration, where the four
actuators sit, the 6DOF output settings and the hexapod layout. Profiles live in
%APPDATA%\\Vektor\\rigs\\<name>.json. "Default" always exists.
"""
import copy
import json
import math
import os
import re

from .envelope import clean_parts

HEX_CAD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "assets", "hex_cad.json")

PROFILE_KEYS = ("rig", "sfx4_config", "sfx4_layout", "knauf6", "hex_layout")
DEFAULT_NAME = "Default"

# ---------------------------------------------------------------- 4DOF actuator placement
# Positions are in the cockpit frame's coordinates (mm): x = left of the frame centre line (+ = driver's
# left), z = along the frame (+ = forward; 0 is the frame model origin, front cross rail at +577,
# rear one at -742). Default: actuators on the outside of the two long rails.
SFX4_LAYOUT = {
    "positions": {"fl": [337.5, 330.0], "fr": [-337.5, 330.0], "rl": [337.5, -670.0], "rr": [-337.5, -670.0]},
    "mirror": True,
    "mount_height": 280.0,      # bottom of the frame above the floor at neutral, mm
    "casing_length": 430.0,     # aluminium actuator casing, mm
    "motor_on_top": True,
    "foot_angle": 15.0,         # how far each actuator's swivel foot tilts either way, degrees
}


def clean_sfx4_layout(v):
    out = copy.deepcopy(SFX4_LAYOUT)
    v = v or {}
    pos = v.get("positions") or {}
    for k in ("fl", "fr", "rl", "rr"):
        p = pos.get(k)
        if isinstance(p, (list, tuple)) and len(p) == 2:
            x, z = float(p[0]), float(p[1])
            if not (math.isfinite(x) and math.isfinite(z)) or abs(x) > 2000 or abs(z) > 3000:
                raise ValueError("Actuator positions must be within 2 m sideways and 3 m along the frame.")
            out["positions"][k] = [round(x, 1), round(z, 1)]
    out["mirror"] = bool(v.get("mirror", out["mirror"]))
    if out["mirror"]:
        p = out["positions"]
        p["fr"] = [-p["fl"][0], p["fl"][1]]
        p["rr"] = [-p["rl"][0], p["rl"][1]]
    for k, lo, hi in (("mount_height", 50, 1500), ("casing_length", 150, 1200), ("foot_angle", 2, 89)):
        if k in v:
            x = float(v[k])
            if not math.isfinite(x):
                raise ValueError("Actuator sizes must be numbers.")
            out[k] = max(lo, min(hi, x))
    out["motor_on_top"] = bool(v.get("motor_on_top", True))
    if v.get("cockpit"):
        p = out["positions"]
        span = (p["fl"][1] + p["fr"][1]) / 2 - (p["rl"][1] + p["rr"][1]) / 2
        out["cockpit"] = clean_cockpit(v["cockpit"], {"length": round(abs(span) + 470.0, 1), "width": 560.0, "forward": 95.0, "side": 0.0})
    return out


def sfx4_spacing(layout):
    """Front/rear and left/right spacing for the SFX4 firmware, plus a warning if the four
    actuators don't form a rectangle (the firmware's motion maths assumes one)."""
    p = layout["positions"]
    zf = (p["fl"][1] + p["fr"][1]) / 2
    zr = (p["rl"][1] + p["rr"][1]) / 2
    wf = p["fl"][0] - p["fr"][0]
    wr = p["rl"][0] - p["rr"][0]
    length = zf - zr
    width = (wf + wr) / 2
    off = max(abs(p["fl"][1] - p["fr"][1]), abs(p["rl"][1] - p["rr"][1]), abs(wf - wr),
              abs((p["fl"][0] + p["fr"][0]) - (p["rl"][0] + p["rr"][0])))
    warning = None
    if length <= 0 or width <= 0:
        warning = "Front actuators must be ahead of the rear ones, and left ones to the left of the right ones."
    elif off > 2.0:
        warning = (f"The actuators are {off:.0f} mm off a rectangle. The SFX4 firmware works out each actuator "
                   "from one length and one width, so motion will be approximate. Line them up as a rectangle "
                   "for exact motion.")
    centre = [round((p["fl"][0] + p["fr"][0] + p["rl"][0] + p["rr"][0]) / 4, 1), round((zf + zr) / 2, 1)]
    return {"length": round(length, 1), "width": round(width, 1), "centre": centre, "warning": warning}


# ---------------------------------------------------------------- hexapod layouts
# "cad" (shown as "Standard rotary") uses the legs measured from the Hexapod_7.25_Planetary_Gearboxes model.
# "custom" builds a hexapod from a few numbers: three leg pairs, 120 degrees apart.
#   rotary: each leg is a motor with a crank arm and a rod
#   linear: each leg is a linear actuator from a base joint straight to a top joint (classic Stewart)
# Angles are measured around the middle from each pair's centre line (0 = a pair at the front).
HEX_PARAMS = {
    "type": "rotary",
    "base_radius": 360.0,      # base joints / motor shafts, distance from the middle, mm
    "base_angle": 12.5,        # each base joint this many degrees either side of its pair centre
    "pivot_height": 226.0,     # base joint / motor shaft height above the floor, mm
    "arm_length": 184.0,       # crank arm, mm (rotary only; 7.25 in)
    "arm_dir": "out",          # crank arms point away from (out) or towards (in) their pair partner
    "rod_length": 323.0,       # rod (rotary) or leg at mid stroke (linear), joint centre to centre, mm
    "top_radius": 423.0,       # top joints, distance from the middle, mm
    "top_angle": 11.6,         # each top joint this many degrees either side of its pair centre
    "rotation": 0.0,           # turn the whole hexapod, degrees
}
HEX_LIMITS = {"base_radius": (40, 1200), "base_angle": (0, 60), "pivot_height": (0, 800), "arm_length": (10, 500),
              "rod_length": (50, 1500), "top_radius": (30, 1200), "top_angle": (0, 90), "rotation": (-180, 180)}
# The cockpit frame bolted on top: its size and where its centre sits relative to the hexapod centre.
# Defaults are the 4040 frame model (1359 x 605 mm, centre 290 mm ahead of the platform centre).
HEX_COCKPIT = {"length": 1360.0, "width": 605.0, "forward": 290.0, "side": 0.0}
COCKPIT_LIMITS = {"length": (50, 3500), "width": (50, 1600), "forward": (-1500, 1500), "side": (-800, 800)}
# The upper rig (cockpit frame, seat, wheel deck, pedals) and its centre of mass. Size and position say where
# its centre sits relative to the motion platform's centre (hexapod: middle of the top joints; SFX4: middle of
# the four actuators). The centre of mass is measured on the upper rig itself: forward and left of its centre,
# and up from the bottom of its frame. How it's placed:
#   model   as the imported CAD model has it (still editable: editing makes it "manual")
#   manual  as entered
#   com     centred on the centre of mass: the platform's centre sits right under it
# None of this changes motion: it's what Vektor draws and the balance it reports.
COM_LIMITS = {"com_forward": (-2000, 2000), "com_side": (-1000, 1000), "com_height": (0, 2000),
              "height": (0, 3000)}       # height: bottom of the upper rig above the floor, when the model gives it
MOUNTS = ("model", "manual", "com")


def clean_cockpit(v, base=None):
    """Cockpit size, position, centre of mass and mounting mode. Raises ValueError on bad input."""
    out = dict(HEX_COCKPIT if base is None else base)       # mount and centre of mass only appear once given
    v = v or {}
    for k, (lo, hi) in COCKPIT_LIMITS.items():
        if k in v and v[k] is not None:
            x = float(v[k])
            if not math.isfinite(x):
                raise ValueError("Cockpit sizes must be numbers.")
            out[k] = max(lo, min(hi, x))
    for k, (lo, hi) in COM_LIMITS.items():
        if k in v:
            if v[k] is None or v[k] == "":
                out[k] = None
                continue
            x = float(v[k])
            if not math.isfinite(x):
                raise ValueError("The centre of mass must be numbers.")
            out[k] = round(max(lo, min(hi, x)), 1)
    if "mount" in v:
        if v["mount"] not in MOUNTS:
            raise ValueError("Pick how the upper rig is placed: as in the model, as entered, or on the centre of mass.")
        out["mount"] = v["mount"]
    if out.get("mount") == "com":
        if out.get("com_forward") is None or out.get("com_side") is None:
            raise ValueError("Enter the upper rig's centre of mass (forward and left) to place it from that.")
        out["forward"] = max(COCKPIT_LIMITS["forward"][0], min(COCKPIT_LIMITS["forward"][1], -out["com_forward"])) + 0.0
        out["side"] = max(COCKPIT_LIMITS["side"][0], min(COCKPIT_LIMITS["side"][1], -out["com_side"])) + 0.0
    if v.get("com_from") in ("model", "manual"):
        out["com_from"] = v["com_from"]
    # an upper-rig model from a CAD import (upper_models.py), drawn in place of the generic one; None removes it
    if "model" in v:
        mid = v.get("model")
        if mid is None or mid == "":
            out.pop("model", None)
            out.pop("model_name", None)
        elif isinstance(mid, str) and re.fullmatch(r"[0-9a-f]{12}", mid):
            out["model"] = mid
            out["model_name"] = str(v.get("model_name") or out.get("model_name") or "")[:80]
        else:
            raise ValueError("That upper-rig model isn't valid.")
    return out


def balance(cockpit, spacing=None):
    """Where the centre of mass sits over the platform: offsets in mm and, for an SFX4 (spacing given),
    the share of the weight on the front and the left actuators by the lever rule. None without a COM."""
    if not cockpit or cockpit.get("com_forward") is None or cockpit.get("com_side") is None:
        return None
    fwd = float(cockpit.get("forward", 0)) + cockpit["com_forward"]
    left = float(cockpit.get("side", 0)) + cockpit["com_side"]
    out = {"ahead_mm": round(fwd, 1), "left_mm": round(left, 1)}
    if spacing and spacing.get("length", 0) > 0 and spacing.get("width", 0) > 0:
        out["front_pct"] = round(max(0.0, min(100.0, 50 + 100 * fwd / spacing["length"])), 1)
        out["left_pct"] = round(max(0.0, min(100.0, 50 + 100 * left / spacing["width"])), 1)
    return out


def _tpl(name, note, cockpit, **params):
    return {"name": name, "note": note, "params": dict(HEX_PARAMS, **params), "cockpit": dict(HEX_COCKPIT, **cockpit)}


# Ready-made layouts for common builds, each with typical numbers for the legs and the cockpit on top,
# so picking one gives a complete starting point. Fine-tune the numbers to your rig afterwards.
HEX_TEMPLATES = {
    "rotary_out": _tpl("Rotary, arms out",
                       "Six motors in three pairs with 7.25 in arms swinging away from each other. Vektor's standard rotary layout, measured from a full-size CAD model.",
                       {}),
    "rotary_in": _tpl("Rotary, arms in",
                      "Motors spread wider round the base with the arms swinging towards their partner. Common on home-built rotary rigs.",
                      {"length": 1300.0, "width": 600.0, "forward": 250.0},
                      base_angle=38.0, arm_dir="in", top_radius=380.0, top_angle=20.0, rod_length=340.0),
    "rotary_wide": _tpl("Rotary, wide top",
                        "A top frame wider than the base for a big cockpit. More roll and pitch per degree of arm, a little less stiff.",
                        {"length": 1450.0, "width": 680.0, "forward": 250.0},
                        base_radius=320.0, base_angle=10.0, top_radius=520.0, top_angle=8.0, rod_length=360.0),
    "rotary_desk": _tpl("Rotary, desktop servo model",
                        "A small hobby-servo Stewart platform about 20 cm across, with 30 mm horns and 125 mm push rods.",
                        {"length": 220.0, "width": 180.0, "forward": 0.0},
                        base_radius=95.0, base_angle=14.0, pivot_height=45.0, arm_length=30.0, rod_length=125.0,
                        top_radius=80.0, top_angle=10.0),
    "linear_66": _tpl("Linear actuators, 6-6 crossed",
                      "Six linear actuators from a wide base to a smaller top, each pair crossing over. The usual full-size 6DOF layout.",
                      {"length": 1400.0, "width": 650.0, "forward": 200.0},
                      type="linear", base_radius=560.0, base_angle=10.0, pivot_height=60.0, rod_length=720.0,
                      top_radius=360.0, top_angle=48.0),
    "linear_63": _tpl("Linear actuators, 6-3 (triangle top)",
                      "Six actuators meeting in pairs at three top joints. Stiff and simple to build.",
                      {"length": 1400.0, "width": 650.0, "forward": 200.0},
                      type="linear", base_radius=560.0, base_angle=12.0, pivot_height=60.0, rod_length=720.0,
                      top_radius=330.0, top_angle=60.0),
    "linear_33": _tpl("Linear actuators, 3-3 (triangle base and top)",
                      "Pairs share joints at both ends: three base joints and three top joints, the classic octahedral layout.",
                      {"length": 1400.0, "width": 650.0, "forward": 150.0},
                      type="linear", base_radius=600.0, base_angle=0.0, pivot_height=60.0, rod_length=760.0,
                      top_radius=340.0, top_angle=60.0),
}
HEX_LAYOUT = {"preset": "cad", "template": "rotary_out", "params": dict(HEX_PARAMS), "cockpit": dict(HEX_COCKPIT)}


def clean_legs(legs):
    """Six measured legs from a CAD import (Vektor frame, mm). Only used to draw the rig."""
    if not isinstance(legs, list) or len(legs) != 6:
        raise ValueError("An imported hexapod needs exactly six legs.")
    out = []
    for L in legs:
        leg = {}
        for k in ("pivot", "lower", "upper"):
            p = L.get(k)
            if not (isinstance(p, (list, tuple)) and len(p) == 3):
                raise ValueError("Each imported leg needs pivot, lower and upper points.")
            p = [float(x) for x in p]
            if not all(math.isfinite(x) and abs(x) <= 5000 for x in p):
                raise ValueError("Imported leg points must be within 5 m of the centre.")
            leg[k] = [round(x, 2) for x in p]
        ax = L.get("axis")
        if L.get("rotary") and isinstance(ax, (list, tuple)) and len(ax) == 3:
            a = [float(x) for x in ax]
            n = math.sqrt(sum(x * x for x in a))
            if not (math.isfinite(n) and n > 1e-6):
                raise ValueError("A crank leg needs a shaft direction.")
            leg["axis"], leg["rotary"] = [round(x / n, 6) for x in a], True
        else:
            leg["axis"], leg["rotary"] = None, False
        leg["arm_len"] = round(float(L.get("arm_len") or 0.0), 2)
        leg["rod_len"] = round(math.dist(leg["lower"], leg["upper"]), 2)
        out.append(leg)
    return out


def clean_hex_layout(v):
    v = v or {}
    out = copy.deepcopy(HEX_LAYOUT)
    if v.get("preset") in ("cad", "custom", "imported"):
        out["preset"] = v["preset"]
    if out["preset"] == "imported":
        out["legs"] = clean_legs(v.get("legs"))
    if v.get("template") in HEX_TEMPLATES or v.get("template") == "custom":
        out["template"] = v["template"]
    params = dict(v.get("params") or {})
    # layouts saved before angles were used (pair gap in mm, top spread)
    if "pair_gap" in params and "base_angle" not in params:
        br = float(params.get("base_radius", HEX_PARAMS["base_radius"]))
        params["base_angle"] = math.degrees(math.atan2(float(params["pair_gap"]) / 2, br))
    if "top_spread" in params and "top_angle" not in params:
        params["top_angle"] = params["top_spread"]
    for k, (lo, hi) in HEX_LIMITS.items():
        if k in params:
            x = float(params[k])
            if not math.isfinite(x):
                raise ValueError("Hexapod numbers must be numbers.")
            out["params"][k] = max(lo, min(hi, x))
    if params.get("type") in ("rotary", "linear"):
        out["params"]["type"] = params["type"]
    if params.get("arm_dir") in ("out", "in"):
        out["params"]["arm_dir"] = params["arm_dir"]
    out["cockpit"] = clean_cockpit(v.get("cockpit"), out["cockpit"])
    out["parts"] = clean_parts(v.get("parts"), hex_is_linear(out))
    return out


def hex_is_linear(lay):
    if lay["preset"] == "imported":
        return not all(L.get("rotary") for L in lay["legs"])
    if lay["preset"] == "custom":
        return lay["params"].get("type") == "linear"
    return False


def hex_geometry(v):
    """(legs, where they came from, cleaned layout) for a hex layout: the built-in model, custom numbers or an
    imported model's legs."""
    lay = clean_hex_layout(v)
    if lay["preset"] == "custom":
        return hex_legs(lay["params"]), "your custom numbers", lay
    if lay["preset"] == "imported":
        return lay["legs"], "your imported model", lay
    with open(HEX_CAD, encoding="utf-8") as f:
        return json.load(f)["legs"], "the built-in CAD model", lay


def hex_legs(params):
    """Legs for a custom layout (mm): base joint / motor pivot, shaft axis (rotary), lower end of the
    rod or leg, and top joint. Raises ValueError if a leg can't reach its top joint."""
    p = params
    rotary = p.get("type", "rotary") == "rotary"
    arm_sign = 1 if p.get("arm_dir", "out") == "out" else -1
    if rotary and arm_sign < 0 and p["base_radius"] * math.sin(math.radians(p["base_angle"])) <= p["arm_length"]:
        raise ValueError("The crank arms cross over each other. With arms pointing towards their partner, spread each pair "
                         "further apart (bigger base joint angle or radius) or use shorter arms.")
    legs = []
    for k in range(3):
        phi = math.radians(p["rotation"] + 120 * k)
        radial = (math.sin(phi), 0.0, math.cos(phi))
        perp = (math.cos(phi), 0.0, -math.sin(phi))
        for s in (-1, 1):
            b = phi + s * math.radians(p["base_angle"])
            piv = [p["base_radius"] * math.sin(b), p["pivot_height"], p["base_radius"] * math.cos(b)]
            if rotary:
                low = [piv[i] + s * arm_sign * p["arm_length"] * perp[i] for i in range(3)]
            else:
                low = list(piv)
            g = phi + s * math.radians(p["top_angle"])
            up = [p["top_radius"] * math.sin(g), 0.0, p["top_radius"] * math.cos(g)]
            horiz = math.hypot(up[0] - low[0], up[2] - low[2])
            if horiz >= p["rod_length"]:
                raise ValueError("The rods or legs are too short to reach the top joints with this layout.")
            up[1] = low[1] + math.sqrt(p["rod_length"] ** 2 - horiz ** 2)
            legs.append({"pivot": piv, "axis": list(radial) if rotary else None, "lower": low, "upper": up,
                         "arm_len": p["arm_length"] if rotary else 0.0, "rod_len": p["rod_length"]})
    top_y = min(L["upper"][1] for L in legs)
    for L in legs:      # all top joints at one height (the lowest every rod reaches)
        L["upper"][1] = top_y
    return legs


# ---------------------------------------------------------------- profiles
def safe_name(name):
    name = str(name or "").strip()
    if not re.fullmatch(r"[\w \-.()']{1,40}", name):
        raise ValueError("Profile names can use letters, numbers, spaces and - . ( ) ' (up to 40 characters).")
    return name


class RigProfiles:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)

    def path(self, name):
        return os.path.join(self.folder, safe_name(name) + ".json")

    def names(self):
        out = [f[:-5] for f in os.listdir(self.folder) if f.endswith(".json")]
        out.sort(key=lambda n: (n != DEFAULT_NAME, n.lower()))
        if DEFAULT_NAME not in out:
            out.insert(0, DEFAULT_NAME)
        return out

    def exists(self, name):
        return os.path.isfile(self.path(name))

    def get(self, name):
        with open(self.path(name), encoding="utf-8") as f:
            data = json.load(f)
        return {k: data[k] for k in PROFILE_KEYS if k in data}

    def meta(self, name):
        """Where a rig came from (manual, template or CAD import) and when; {} if unknown."""
        try:
            with open(self.path(name), encoding="utf-8") as f:
                m = json.load(f).get("meta")
            return m if isinstance(m, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, name, data, meta=None):
        tmp = self.path(name) + ".tmp"
        doc = {k: data.get(k) for k in PROFILE_KEYS}
        old = self.meta(name) if self.exists(name) else {}
        doc["meta"] = dict(old, **(meta or {}))
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
        os.replace(tmp, self.path(name))

    def delete(self, name):
        if safe_name(name) == DEFAULT_NAME:
            raise ValueError("The Default profile can't be deleted.")
        os.remove(self.path(name))

    def rename(self, old, new):
        if safe_name(old) == DEFAULT_NAME:
            raise ValueError("The Default profile can't be renamed. Save it under a new name instead.")
        if self.exists(new):
            raise ValueError(f"A profile called {new} already exists.")
        os.replace(self.path(old), self.path(new))
