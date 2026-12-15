"""Rig-tailored motion styles: about twenty ways a game can feel, each sized to the rig's own travel.

A style is a recipe (comfortable, GT, formula, rally gravel, drift, fighter jet...). Tailoring then decides
how much of the rig's range each axis may use (the profile's per-axis "limit"), so that at 100 % intensity the
axes together never ask for more travel than the rig has:

  SFX4    heave, pitch and roll share the same four actuators. Each axis's full-scale demand in millimetres
          of actuator travel comes from the calibration (heave mm, pitch and roll degrees over the actuator
          spacing); the limits are shared out so the worst corner never exceeds the free stroke, and the
          controller never has to scale a frame down.
  6DOF    all six axes share the six legs. Using the rig's geometry (built-in CAD, your custom numbers or an
          imported model) every combination of axes at their limits is checked with the crank inverse
          kinematics, with margin to full extension and a bounded crank swing.

The result is an ordinary profile: the same validated values the Tune page edits. Nothing is saved or sent
until you apply it, the cueing maths is unchanged, and tailoring only ever lowers a limit, never raises one.
"""
import copy
import itertools
import json
import math
import os

from . import profiles as P
from . import rigs_config as RC
from .telemetry import AXES

HERE = os.path.dirname(os.path.abspath(__file__))
HEX_CAD = os.path.join(os.path.dirname(HERE), "ui", "assets", "hex_cad.json")
TRANS = ("surge", "sway", "yaw")
RESERVE = 0.05                    # keep 5 % of the free stroke unused at the worst corner
CRANK_SWING_DEG = 80.0            # a crank may turn at most this far from its neutral angle
REACH_MARGIN = 0.98               # stay short of a fully stretched or folded crank and rod

# id: name, blurb, base family, applies to (car/aircraft), strength, punch (onset), sustain (tilt), terrain,
#     bumps, road, softness (+ smoother), return (+ quicker washout), translations (surge/sway/yaw), deadband,
#     per-axis extras (multipliers), axes turned off
_S = [
    ("comfort", "Comfort", "Soft and steady for long sessions. Big moves arrive gently, small ones are filtered out.",
     "game", ("car", "aircraft"), 0.65, 0.6, 0.85, 1.0, 0.6, 0.5, 0.22, 0.0, 0.7, 0.02, {}, ()),
    ("balanced", "Balanced", "An all-rounder close to Vektor's own defaults. A good place to start.",
     "game", ("car", "aircraft"), 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0, {}, ()),
    ("aggressive", "Aggressive", "Strong, sharp and quick. Every weight shift shows, with less filtering.",
     "game", ("car", "aircraft"), 1.3, 1.45, 1.05, 1.0, 1.2, 1.1, -0.15, 0.1, 1.2, 0.0, {}, ()),
    ("immersion", "Immersion", "Cinematic: big, smooth movements that favour the feeling of speed over sharp detail.",
     "game", ("car", "aircraft"), 1.1, 0.75, 1.35, 1.2, 1.0, 1.0, 0.08, -0.08, 1.0, 0.0, {}, ()),
    ("feedback", "Competitive feedback", "Grip information first: quick onset cues at turn-in and braking, less tilt, little filtering.",
     "game", ("car", "aircraft"), 1.0, 1.4, 0.6, 0.7, 1.1, 1.1, -0.15, 0.15, 1.0, 0.0, {}, ()),
    ("vr", "VR", "Lower delay and less tilt, so the motion matches the horizon you see in the headset.",
     "game", ("car", "aircraft"), 1.0, 1.15, 0.7, 1.0, 1.0, 1.0, -0.1, 0.05, 1.0, 0.0, {}, ()),
    ("gentle", "Easy on the stomach", "Slow, low and predictable for anyone who gets motion sick. Yaw is off.",
     "game", ("car", "aircraft"), 0.6, 0.45, 0.8, 0.8, 0.5, 0.3, 0.3, 0.1, 0.3, 0.04, {}, ("yaw",)),
    ("demo", "Demo ride", "Smooth and showy for visitors and first rides: generous body movement, no harsh kicks.",
     "game", ("car", "aircraft"), 0.8, 0.9, 1.2, 1.1, 0.8, 0.6, 0.1, 0.0, 0.8, 0.01, {}, ()),
    ("gt", "GT and endurance", "Long sustained braking and cornering loads, like a GT car on slicks lap after lap.",
     "circuit", ("car",), 1.05, 0.9, 1.2, 0.9, 0.9, 0.8, -0.02, -0.05, 0.9, 0.0, {}, ()),
    ("formula", "Formula and open-wheel", "Stiff and immediate: sharp turn-in, hard braking and kerbs straight through the seat.",
     "circuit", ("car",), 1.15, 1.35, 1.1, 0.6, 1.25, 0.7, -0.12, 0.1, 1.0, 0.0, {"pitch": {"sustained": 1.15}}, ()),
    ("touring", "Road car", "Softer springs: more body roll and dive, a little float over crests.",
     "circuit", ("car",), 0.85, 0.75, 1.25, 1.1, 0.9, 0.9, 0.12, -0.05, 0.85, 0.0, {"roll": {"sustained": 1.15}}, ()),
    ("street", "Street cruising", "Relaxed driving with plenty of road texture and gentle weight transfer.",
     "circuit", ("car",), 0.8, 0.7, 1.0, 1.1, 0.9, 1.15, 0.1, 0.0, 0.8, 0.01, {}, ()),
    ("drift", "Drift", "Yaw and slide cues up front: you feel the rear step out and the car rotate.",
     "circuit", ("car",), 1.1, 1.2, 1.1, 1.0, 1.0, 1.0, -0.05, 0.05, 1.25,
     0.0, {"yaw": {"gain": 1.35, "onset": 1.2}, "sway": {"onset": 1.3}, "roll": {"sustained": 1.15}}, ()),
    ("karting", "Karting", "No suspension: quick and buzzy, lots of texture, very little body roll.",
     "circuit", ("car",), 1.1, 1.3, 0.55, 0.5, 1.2, 1.4, -0.12, 0.15, 1.0, 0.0, {}, ()),
    ("oval", "Oval and banking", "Long sustained cornering and banked turns, steady rather than busy.",
     "circuit", ("car",), 1.0, 0.8, 1.0, 1.25, 0.9, 0.8, 0.05, -0.05, 1.0, 0.0,
     {"roll": {"sustained": 1.3}, "pitch": {"sustained": 0.7}, "sway": {"onset": 1.2}}, ()),
    ("hillclimb", "Hillclimb and time attack", "Crests, compressions and hard launches, with the road's shape in the seat.",
     "circuit", ("car",), 1.2, 1.3, 1.0, 1.3, 1.3, 1.0, -0.1, 0.05, 1.0, 0.0, {}, ()),
    ("classic", "Classic car", "Old, soft suspension: lean, dive and squat, and a busier ride.",
     "circuit", ("car",), 0.9, 0.7, 1.3, 1.1, 1.1, 1.2, 0.1, -0.05, 0.85, 0.0, {}, ()),
    ("rally_gravel", "Rally gravel", "Loose surfaces: plenty of terrain and texture, big body movement, slides you can feel.",
     "rally", ("car",), 1.05, 1.0, 0.9, 1.15, 1.25, 1.35, -0.05, 0.05, 1.0, 0.0, {}, ()),
    ("rally_tarmac", "Rally tarmac", "Grippy stages: sharp weight transfer and kerb cuts, less surface noise.",
     "rally", ("car",), 1.1, 1.2, 1.0, 1.0, 1.0, 0.7, -0.08, 0.05, 1.0, 0.0, {}, ()),
    ("rallycross", "Rallycross", "Short and violent: jumps, mixed surfaces and contact.",
     "rally", ("car",), 1.15, 1.35, 0.95, 1.0, 1.15, 1.0, -0.1, 0.1, 1.05, 0.0, {}, ()),
    ("offroad", "Off-road and trucks", "Heavy and slow: big terrain angles, soft movements, little buzz.",
     "rally", ("car",), 0.9, 0.6, 0.9, 1.4, 1.2, 0.8, 0.2, -0.05, 0.7, 0.0, {}, ()),
    ("fighter", "Fighter jet", "Fast attitude changes and strong onset for dogfights and low-level runs.",
     "flight", ("aircraft",), 1.2, 1.3, 1.0, 1.15, 1.1, 1.0, -0.1, 0.05, 1.0, 0.0, {}, ()),
    ("cruise", "Cruise flight", "Gentle banking and light turbulence for long flights.",
     "flight", ("aircraft",), 0.7, 0.6, 1.0, 1.0, 0.6, 1.0, 0.15, 0.0, 0.6, 0.01, {}, ()),
]
STYLES = {s[0]: s for s in _S}
LIMITS = {"gain": (0, 2), "sustained": (0, 1), "onset": (0, 1), "terrain": (0, 1), "bumps": (0, 1),
          "road": (0, 1), "smoothing": (0, 1), "washout": (0, 1), "limit": (0, 1), "deadband": (0, 0.3), "response": (0, 1)}


def _clamp(k, v):
    lo, hi = LIMITS[k]
    return round(min(hi, max(lo, v)), 3)


def _base(family, game):
    if family == "game":
        return P.default_profile(game)
    axes = {"circuit": P._circuit, "rally": P._rally, "flight": P._flight}[family]()
    return {"version": 1, "game": game, "preset": "sport", "overall": 1.0, "axes": axes}


def style_profile(game, style_id):
    """The untailored profile for a style (limits as the style leaves them)."""
    sid, name, blurb, family, kinds, strength, punch, sustain, terrain, bumps, road, soft, ret, trans, dead, extra, off = STYLES[style_id]
    prof = _base(family, game)
    for axis in AXES:
        a = prof["axes"][axis]
        a["gain"] = _clamp("gain", a["gain"] * (trans if axis in TRANS else 1.0) * extra.get(axis, {}).get("gain", 1.0))
        a["sustained"] = _clamp("sustained", a["sustained"] * sustain * extra.get(axis, {}).get("sustained", 1.0))
        a["onset"] = _clamp("onset", a["onset"] * punch * extra.get(axis, {}).get("onset", 1.0))
        a["terrain"] = _clamp("terrain", a["terrain"] * terrain)
        a["bumps"] = _clamp("bumps", a["bumps"] * bumps)
        a["road"] = _clamp("road", a["road"] * road)
        a["smoothing"] = _clamp("smoothing", a["smoothing"] + soft * (0.6 if axis == "heave" else 1.0))
        a["washout"] = _clamp("washout", a["washout"] + ret)
        a["deadband"] = _clamp("deadband", dead)
        a["enabled"] = axis not in off
    prof["overall"] = round(min(2.0, max(0.0, strength)), 3)
    prof["preset"] = ("s:" + sid)[:16]
    return prof


def emphasis(prof, axis):
    """How much a style leans on an axis: its active components times its strength."""
    a = prof["axes"][axis]
    if not a.get("enabled", True):
        return 0.0
    if axis in ("pitch", "roll"):
        w = a["sustained"] + 0.7 * a["onset"] + 0.6 * a["terrain"]
    elif axis == "heave":
        w = a["bumps"] + 0.6 * a["road"]
    else:
        w = a["onset"]
    return max(0.0, w * a["gain"] * prof.get("overall", 1.0))


def _weights(prof, axes):
    """Emphasis per axis, with a floor so an axis the style barely uses still gets some room if you turn it up."""
    w = {a: emphasis(prof, a) for a in axes}
    top = max(w.values()) or 1.0
    return {a: (max(w[a], 0.15 * top) if prof["axes"][a].get("enabled", True) else 0.0) for a in axes}


def _share(weights, cost, budget):
    """Largest limits (0..1) with limit_a proportional to weight_a (capped at 1) and sum(limit_a * cost_a) <= budget."""
    active = [a for a in weights if weights[a] > 0 and cost.get(a, 0) > 0]
    if not active:
        return {a: 1.0 for a in weights}
    top = max(weights[a] for a in active)
    lim = lambda s: {a: min(1.0, s * weights[a] / top) if a in active else 1.0 for a in weights}
    used = lambda L: sum(L[a] * cost[a] for a in active)
    if used(lim(1e9)) <= budget:
        return lim(1e9)
    lo, hi = 0.0, 1e9
    hi = 1.0
    while used(lim(hi)) < budget:
        hi *= 2
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if used(lim(mid)) <= budget else (lo, mid)
    return lim(lo)


# ---------------------------------------------------------------- SFX4
def sfx4_budget(rig):
    from ..rigs.sfx4 import config_from
    c = config_from(rig.get("sfx4_config"))
    c.validate()
    up, down = c.travel - c.margin - c.center, c.center - c.margin
    cost = {"heave": c.heave, "pitch": c.length / 2 * math.tan(math.radians(c.pitch)),
            "roll": c.width / 2 * math.tan(math.radians(c.roll))}
    return {"kind": "sfx4", "free_mm": round(min(up, down), 2), "cost_mm": {k: round(v, 2) for k, v in cost.items()},
            "full": {"heave": c.heave, "pitch": c.pitch, "roll": c.roll}, "config": c}


def tailor_sfx4(prof, b):
    w = _weights(prof, ("heave", "pitch", "roll"))
    budget = b["free_mm"] * (1 - RESERVE)
    lim = _share(w, b["cost_mm"], budget)
    for a in ("heave", "pitch", "roll"):
        prof["axes"][a]["limit"] = _clamp("limit", min(prof["axes"][a]["limit"], math.floor(lim[a] * 1000) / 1000))
    worst = sum(prof["axes"][a]["limit"] * b["cost_mm"][a] for a in ("heave", "pitch", "roll") if prof["axes"][a]["enabled"])
    reach = {a: round(prof["axes"][a]["limit"] * b["full"][a], 2) if prof["axes"][a]["enabled"] else 0.0 for a in ("heave", "pitch", "roll")}
    return {"reach": reach, "units": {"heave": "mm", "pitch": "°", "roll": "°"}, "worst_mm": round(worst, 1),
            "free_mm": b["free_mm"], "ok": worst <= b["free_mm"] + 1e-6,
            "note": f"Worst corner at 100% intensity uses {worst:.1f} of {b['free_mm']:.1f} mm of free stroke, so the "
                    f"controller never has to scale a frame down."}


# ---------------------------------------------------------------- 6DOF
def _to_world(P_):
    return [-P_[0], P_[2], P_[1]]


def _sub(a, b): return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
def _add(a, b): return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
def _scl(a, k): return [a[0] * k, a[1] * k, a[2] * k]
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
def _len(a): return math.sqrt(_dot(a, a))
def _norm(a):
    n = _len(a) or 1.0
    return [a[0] / n, a[1] / n, a[2] / n]


def _rotation(pitch, roll, yaw):
    """Same rotation as rigmath.js: pitch about x, then roll about y, then yaw about z (world axes)."""
    p, r, y = math.radians(pitch), math.radians(roll), -math.radians(yaw)
    Rx = [[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]]
    Ry = [[math.cos(r), 0, -math.sin(r)], [0, 1, 0], [math.sin(r), 0, math.cos(r)]]
    Rz = [[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]]
    mul = lambda A, B: [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return mul(Rz, mul(Ry, Rx))


def prep_leg(L):
    pv, lo, up = _to_world(L["pivot"]), _to_world(L["lower"]), _to_world(L["upper"])
    leg = {"rotary": bool(L.get("rotary", True) is not False and L.get("axis")), "pv": pv, "lo": lo, "up": up, "rod": _len(_sub(up, lo))}
    if leg["rotary"]:
        ax = _norm(_to_world(L["axis"]))
        h = _cross([0, 0, 1], ax)
        e1 = _norm(h) if _len(h) > 1e-6 else [1.0, 0.0, 0.0]
        e2 = _norm(_cross(ax, e1))
        if e2[2] < 0:
            e2 = _scl(e2, -1)
        t = _sub(lo, pv)
        along = _dot(t, ax)
        radial = _sub(t, _scl(ax, along))
        leg.update(ax=ax, e1=e1, e2=e2, off=along, arm=_len(radial), theta0=math.atan2(_dot(radial, e2), _dot(radial, e1)))
    return leg


def crank_ok(leg, T):
    c0 = _add(leg["pv"], _scl(leg["ax"], leg["off"]))
    d = _sub(T, c0)
    A, B, Z = _dot(d, leg["e1"]), _dot(d, leg["e2"]), _dot(d, leg["ax"])
    rho = math.hypot(A, B)
    if rho < 1e-9 or leg["arm"] < 1e-9:
        return False
    K = (A * A + B * B + Z * Z + leg["arm"] ** 2 - leg["rod"] ** 2) / (2 * leg["arm"])
    if abs(K) > REACH_MARGIN * rho:
        return False
    base, off = math.atan2(B, A), math.acos(max(-1.0, min(1.0, K / rho)))
    wrap = lambda x: math.atan2(math.sin(x), math.cos(x))
    swing = min(abs(wrap(base + off - leg["theta0"])), abs(wrap(base - off - leg["theta0"])))
    return math.degrees(swing) <= CRANK_SWING_DEG


def hex_geometry(rig):
    lay = RC.clean_hex_layout(rig.get("hex_layout"))
    if lay["preset"] == "custom":
        legs, src = RC.hex_legs(lay["params"]), "your custom numbers"
    elif lay["preset"] == "imported":
        legs, src = lay["legs"], "your imported model"
    else:
        with open(HEX_CAD, encoding="utf-8") as f:
            legs, src = json.load(f)["legs"], "the built-in CAD model"
    prepped = [prep_leg(L) for L in legs]
    tops = [L["up"] for L in prepped]
    pivot = _scl([sum(t[i] for t in tops) for i in range(3)], 1 / len(tops))
    return prepped, pivot, src


def knauf_use(rig):
    from ..rigs.hexapod6 import DEFAULT_USE, FIRMWARE_RANGE
    cfg = rig.get("knauf6") or {}
    return {a: max(0.0, min(FIRMWARE_RANGE[a], float((cfg.get("use") or {}).get(a, DEFAULT_USE[a])))) for a in AXES}


def reachable(legs, pivot, use, frac):
    """Is the platform pose for these normalized axis values (−1..1) within every leg's reach?"""
    phys = {a: frac.get(a, 0.0) * use[a] * (10.0 if a in ("surge", "sway", "heave") else 1.0) for a in AXES}
    M = _rotation(phys["pitch"], phys["roll"], phys["yaw"])
    t = [phys["sway"], phys["surge"], phys["heave"]]
    for L in legs:
        if not L["rotary"]:
            continue
        p = _sub(L["up"], pivot)
        T = _add(_add([sum(M[i][k] * p[k] for k in range(3)) for i in range(3)], pivot), t)
        if not crank_ok(L, T):
            return False
    return True


def hex_budget(rig):
    legs, pivot, src = hex_geometry(rig)
    use = knauf_use(rig)
    rotary = all(L["rotary"] for L in legs)
    single = {}
    for a in AXES:
        if not rotary:
            single[a] = 1.0
            continue
        cap = 1.0
        for sgn in (-1, 1):
            lo, hi = 0.0, 1.0
            if reachable(legs, pivot, use, {a: sgn}):
                continue
            for _ in range(30):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if reachable(legs, pivot, use, {a: sgn * mid}) else (lo, mid)
            cap = min(cap, lo)
        single[a] = round(cap, 4)
    return {"kind": "knauf6", "legs": legs, "pivot": pivot, "use": use, "single": single, "source": src, "rotary": rotary}


def _corners_ok(b, lim):
    legs, pivot, use = b["legs"], b["pivot"], b["use"]
    act = [a for a in AXES if lim[a] > 0]
    for signs in itertools.product((-1, 1), repeat=len(act)):
        if not reachable(legs, pivot, use, {a: s * lim[a] for a, s in zip(act, signs)}):
            return False
    return True


def tailor_hex(prof, b):
    lim0 = {a: prof["axes"][a]["limit"] if prof["axes"][a]["enabled"] else 0.0 for a in AXES}
    if not b["rotary"]:
        reach = {a: round(lim0[a] * b["use"][a], 2) for a in AXES}
        return {"reach": reach, "units": {a: ("cm" if a in ("surge", "sway", "heave") else "°") for a in AXES}, "ok": True,
                "note": "Linear legs: the leg stroke isn't known, so the limits come from the style only."}
    w = _weights(prof, AXES)
    top = max(w.values()) or 1.0
    cand = lambda s: {a: min(lim0[a], 0.98 * b["single"][a], s * w[a] / top) if lim0[a] > 0 else 0.0 for a in AXES}
    if _corners_ok(b, cand(1e9)):
        lim = cand(1e9)
    else:
        lo, hi = 0.0, 1.0 / max(1e-6, min([w[a] / top for a in AXES if w[a] > 0] or [1.0]))
        for _ in range(18):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if _corners_ok(b, cand(mid)) else (lo, mid)
        lim = cand(lo)
    for a in AXES:
        if prof["axes"][a]["enabled"]:
            prof["axes"][a]["limit"] = _clamp("limit", math.floor(lim[a] * 1000) / 1000)
    reach = {a: round(prof["axes"][a]["limit"] * b["use"][a], 2) if prof["axes"][a]["enabled"] else 0.0 for a in AXES}
    return {"reach": reach, "units": {a: ("cm" if a in ("surge", "sway", "heave") else "°") for a in AXES},
            "ok": _corners_ok(b, {a: prof["axes"][a]["limit"] if prof["axes"][a]["enabled"] else 0.0 for a in AXES}),
            "note": f"Every combination of all six axes at their limits keeps each crank within {CRANK_SWING_DEG:.0f}° of "
                    f"neutral and short of full stretch, checked on {b['source']}."}


# ---------------------------------------------------------------- catalogue
def budget(rig):
    return sfx4_budget(rig) if rig.get("rig") == "sfx4" else hex_budget(rig)


def summary(b):
    if b["kind"] == "sfx4":
        c = b["cost_mm"]
        return {"kind": "sfx4", "free_mm": b["free_mm"], "cost_mm": c,
                "text": f"{b['free_mm']:.0f} mm of free stroke each way. At full scale heave uses {c['heave']:.1f} mm, "
                        f"pitch {c['pitch']:.1f} mm and roll {c['roll']:.1f} mm of it."}
    s = b["single"]
    word = {a: f"{s[a] * b['use'][a]:.1f}{' cm' if a in ('surge', 'sway', 'heave') else '°'}" for a in AXES}
    return {"kind": "knauf6", "single": s, "use": b["use"], "source": b["source"],
            "text": ("Alone, each axis can reach: " + ", ".join(f"{a} {word[a]}" for a in AXES) + f" (from {b['source']}).")
            if b["rotary"] else "Linear legs: reach isn't modelled."}


def tailored(game, style_id, rig, b=None):
    b = b or budget(rig)
    prof = style_profile(game, style_id)
    rep = tailor_sfx4(prof, b) if b["kind"] == "sfx4" else tailor_hex(prof, b)
    prof = P.validate_profile(prof, game)
    return prof, rep


def catalogue(game, rig):
    """Every style that fits the game, tailored to the rig: [{id, name, blurb, profile, report}]."""
    kind = P.GAMES.get(game, ("", "car", ""))[1]
    b = budget(rig)
    out = []
    for sid, s in STYLES.items():
        if kind not in s[4]:
            continue
        prof, rep = tailored(game, sid, rig, b)
        out.append({"id": sid, "name": s[1], "blurb": s[2], "profile": prof, "report": rep})
    return {"game": game, "rig": summary(b), "styles": out}


def rig_from_settings(s):
    return {k: s.get(k) for k in RC.PROFILE_KEYS}


def fit(game, profile, rig):
    """Keep your own tuning and only lower the limits this rig needs."""
    prof = P.validate_profile(profile, game)
    b = budget(rig)
    rep = tailor_sfx4(prof, b) if b["kind"] == "sfx4" else tailor_hex(prof, b)
    return {"profile": P.validate_profile(prof, game), "report": rep, "rig": summary(b)}


def run(req):
    if req.get("op") == "ghost":                   # compare two profiles on a recording (vektor/core/ghost.py)
        from . import ghost
        profs = [P.validate_profile(p, req.get("game") or "ac") for p in req["profiles"]]
        return ghost.compare(req["path"], profs, req["names"], [a for a in req["axes"] if a in AXES])
    game = str(req.get("game") or "ac")
    if game not in P.GAMES:
        raise ValueError("Unknown game")
    rig = req.get("rig") or {}
    if req.get("op") == "fit":
        return fit(game, req.get("profile") or {}, rig)
    return catalogue(game, rig)


def call(req, timeout=60):
    """Run the search in a separate low-priority process, so the motion engine's timing never competes with it."""
    import subprocess
    from ..platform import proc
    import sys
    root = os.path.dirname(os.path.dirname(HERE))
    flags = 0x00004000 | 0x08000000 if os.name == "nt" else 0       # below-normal priority, no console window
    try:
        res = subprocess.run(proc.module_cmd("vektor.core.tailor"), input=json.dumps(req), cwd=root,
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True,
                             timeout=timeout, creationflags=flags, preexec_fn=(lambda: os.nice(10)) if os.name != "nt" else None)
    except subprocess.TimeoutExpired:
        raise ValueError("Working out the styles took too long.")
    try:
        out = json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ValueError("Couldn't work out the styles: " + ((res.stderr or "").strip().splitlines() or ["unknown error"])[-1][:200])
    if not out.get("ok"):
        raise ValueError(out.get("error") or "Couldn't work out the styles.")
    return out["result"]


def main():
    import sys
    try:
        out = {"ok": True, "result": run(json.load(sys.stdin))}
    except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError) as e:
        out = {"ok": False, "error": str(e)}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
