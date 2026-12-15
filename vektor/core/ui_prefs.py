"""Display-only preferences: the Drive page layout and the HUD / stream view options. Checked here so a
hand-edited or hostile value can't reach the page as anything but known ids and small numbers."""
import re
from urllib.parse import urlencode

WIDGETS = ("platform", "axes", "gforce", "scope", "session", "values")
SIZES = ("normal", "wide", "big")
CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
_ID = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
HUD_DEFAULT = {"show": ["rig", "g", "values"], "layout": "row", "corner": "top-right", "opacity": 0.9, "clickthrough": False,
               "values": [], "scale": 1.0, "size": "m", "pos": None, "v": 2}
HUD_SIZES = ("s", "m", "l")
HUD_VALUES = 4                  # the in-game panel shows at most this many values; the stream view shows them all


def _ids(v, allowed=None, n=40):
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, str) and _ID.match(x) and (allowed is None or x in allowed) and x not in out:
            out.append(x)
    return out[:n]


def clean(body):
    out = {}
    d = body.get("dashboard")
    if d is not None:
        if not isinstance(d, dict):
            raise ValueError("Bad dashboard layout")
        order = _ids(d.get("order"), WIDGETS)
        order += [w for w in WIDGETS if w not in order]
        size = {w: s for w, s in (d.get("size") or {}).items() if w in WIDGETS and s in SIZES} if isinstance(d.get("size"), dict) else {}
        out["dashboard"] = {"order": order, "hidden": _ids(d.get("hidden"), WIDGETS), "size": size, "values": _ids(d.get("values"))}
    h = body.get("hud")
    if h is not None:
        if not isinstance(h, dict):
            raise ValueError("Bad HUD options")
        hud = dict(HUD_DEFAULT)
        hud["show"] = _ids(h.get("show"), ("rig", "g", "values")) if "show" in h else hud["show"]
        hud["layout"] = h.get("layout") if h.get("layout") in ("col", "row") else "row"
        hud["size"] = h.get("size") if h.get("size") in HUD_SIZES else "m"
        p = h.get("pos")
        if isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                                 and -100000 < v < 100000 for v in p):
            hud["pos"] = [int(p[0]), int(p[1])]
        hud["corner"] = h.get("corner") if h.get("corner") in CORNERS else "top-right"
        try:
            hud["opacity"] = max(0.4, min(1.0, float(h.get("opacity", 0.9))))
            hud["scale"] = max(0.5, min(3.0, float(h.get("scale", 1.0))))
        except (TypeError, ValueError):
            raise ValueError("Bad HUD options")
        # v2 (14 Dec 2026): the panel can be dragged any time, so it no longer ignores the mouse by default;
        # older saved settings (no "v") start over with click-through off
        hud["clickthrough"] = bool(h.get("clickthrough", False)) if h.get("v") == 2 else False
        hud["v"] = 2
        hud["values"] = _ids(h.get("values"))
        out["hud"] = hud
    return out


def query(h, mode):
    """The overlay page's address options for these HUD settings."""
    q = {"mode": mode, "show": ",".join(h["show"]), "layout": h["layout"], "scale": f"{h['scale']:g}"}
    if h["values"]:
        q["values"] = ",".join(h["values"])
    return urlencode(q)
