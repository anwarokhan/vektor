"""Tuning profiles: one per game, stored as JSON, with presets on top.

Every tuning value is 0..1 or a percentage-like multiplier so the UI sliders map directly.
Cueing (cue.py) converts them into filter corners and gains.
"""
import copy
import json
import os
from .telemetry import AXES

AXIS_DEFAULT = {
    "enabled": True,
    "gain": 1.0,        # Strength, 0..2
    "sustained": 0.0,   # Acceleration feel (slow tilt from held acceleration), 0..1
    "onset": 0.0,       # Onset punch (quick kick when acceleration changes), 0..1
    "terrain": 0.0,     # Road / aircraft angle follow, 0..1
    "bumps": 0.0,       # Vertical bumps (heave only), 0..1
    "road": 0.0,        # Road texture from suspension (heave only), 0..1
    "smoothing": 0.35,  # 0 = raw, 1 = very soft
    "washout": 0.3,     # How quickly translation returns to centre, 0..1
    "limit": 1.0,       # Share of the rig's range this axis may use, 0..1
    "deadband": 0.0,    # Ignore tiny movements, 0..0.3
    "response": 0.0,    # Curve: 0 linear, 1 soft centre
    "invert": False,
}

GAMES = {
    # key: (display name, kind, short name)
    "ac":   ("Assetto Corsa", "car", "AC"),
    "acc":  ("Assetto Corsa Competizione", "car", "ACC"),
    "dirt2": ("DiRT Rally 2.0", "car", "DR2"),
    "wrc":  ("EA SPORTS WRC", "car", "WRC"),
    "f1":   ("F1 25", "car", "F1"),
    "ace7": ("Ace Combat 7: Skies Unknown", "aircraft", "AC7"),
    "ace8": ("Ace Combat 8: Wings of Theve", "aircraft", "AC8"),
    "test": ("Test signal", "car", "TEST"),
    "replay": ("Replay", "car", "REC"),
}


def _axes(**over):
    axes = {a: copy.deepcopy(AXIS_DEFAULT) for a in AXES}
    for axis, values in over.items():
        axes[axis].update(values)
    return axes


def _circuit():
    return _axes(
        pitch=dict(sustained=0.75, onset=0.3, terrain=0.2, smoothing=0.35),
        roll=dict(sustained=0.65, onset=0.25, terrain=0.2, smoothing=0.35),
        heave=dict(bumps=0.5, road=0.25, smoothing=0.15, washout=0.35),
        surge=dict(onset=0.6, washout=0.35, smoothing=0.3),
        sway=dict(onset=0.5, washout=0.35, smoothing=0.3),
        yaw=dict(onset=0.4, washout=0.4, smoothing=0.35, gain=0.8),
    )


def _rally():
    return _axes(
        pitch=dict(sustained=0.6, onset=0.3, terrain=0.45, smoothing=0.3),
        roll=dict(sustained=0.5, onset=0.25, terrain=0.5, smoothing=0.3),
        heave=dict(bumps=0.75, road=0.55, smoothing=0.1, washout=0.4),
        surge=dict(onset=0.55, washout=0.35, smoothing=0.25),
        sway=dict(onset=0.5, washout=0.35, smoothing=0.25),
        yaw=dict(onset=0.5, washout=0.4, smoothing=0.3, gain=0.8),
    )


def _flight():
    return _axes(
        pitch=dict(sustained=0.2, onset=0.35, terrain=0.75, smoothing=0.5),
        roll=dict(sustained=0.1, onset=0.3, terrain=0.8, smoothing=0.5),
        heave=dict(bumps=0.45, road=0.0, smoothing=0.4, washout=0.3),
        surge=dict(onset=0.5, washout=0.3, smoothing=0.45),
        sway=dict(onset=0.3, washout=0.3, smoothing=0.45),
        yaw=dict(onset=0.4, washout=0.35, smoothing=0.5, gain=0.7),
    )


def default_profile(game):
    if game in ("dirt2", "wrc"):
        axes = _rally()
    elif game in ("ace7", "ace8"):
        axes = _flight()
    else:
        axes = _circuit()
    return {"version": 1, "game": game, "preset": "sport", "overall": 1.0, "axes": axes}


# Presets scale a profile; they don't replace your edits to individual axes.
PRESETS = {
    "comfort": {"overall": 0.6, "smoothing": +0.2, "onset": 0.7},
    "sport":   {"overall": 1.0, "smoothing": 0.0, "onset": 1.0},
    "race":    {"overall": 1.2, "smoothing": -0.1, "onset": 1.25},
    "max":     {"overall": 1.5, "smoothing": -0.15, "onset": 1.4},
}


def apply_preset(profile, name):
    base = default_profile(profile["game"])
    p = PRESETS.get(name)
    if p is None:
        raise ValueError("Unknown preset")
    for axis in AXES:
        a = base["axes"][axis]
        a["smoothing"] = min(1.0, max(0.0, a["smoothing"] + p["smoothing"]))
        a["onset"] = min(1.0, a["onset"] * p["onset"])
    base["overall"] = p["overall"]
    base["preset"] = name
    return base


def validate_profile(p, game=None):
    """Clamp and fill a profile coming from disk or the UI. Unknown keys are dropped."""
    game = game or p.get("game") or "test"
    out = default_profile(game)
    try:
        out["overall"] = float(min(2.0, max(0.0, float(p.get("overall", 1.0)))))
    except (TypeError, ValueError):
        pass
    out["preset"] = str(p.get("preset", "custom"))[:16]
    axes = p.get("axes", {}) if isinstance(p, dict) else {}
    limits = {"gain": (0, 2), "sustained": (0, 1), "onset": (0, 1), "terrain": (0, 1), "bumps": (0, 1),
              "road": (0, 1), "smoothing": (0, 1), "washout": (0, 1), "limit": (0, 1), "deadband": (0, 0.3),
              "response": (0, 1)}
    for axis in AXES:
        src = axes.get(axis, {}) if isinstance(axes, dict) else {}
        dst = out["axes"][axis]
        for k, (lo, hi) in limits.items():
            if k in src:
                try:
                    v = float(src[k])
                    if v == v:  # not NaN
                        dst[k] = min(hi, max(lo, v))
                except (TypeError, ValueError):
                    pass
        for k in ("enabled", "invert"):
            if k in src:
                dst[k] = bool(src[k])
    return out


class ProfileStore:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self._cache = {}

    def path(self, game):
        safe = "".join(c for c in game if c.isalnum() or c in "-_")
        return os.path.join(self.folder, f"{safe}.json")

    def get(self, game):
        if game not in self._cache:
            prof = default_profile(game)
            try:
                with open(self.path(game), encoding="utf-8") as f:
                    prof = validate_profile(json.load(f), game)
            except (OSError, ValueError):
                pass
            self._cache[game] = prof
        return self._cache[game]

    def put(self, game, profile):
        prof = validate_profile(profile, game)
        self._cache[game] = prof
        tmp = self.path(game) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(prof, f, indent=2)
        os.replace(tmp, self.path(game))
        return prof

    def reset(self, game):
        return self.put(game, default_profile(game))
