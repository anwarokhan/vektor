"""Colour themes. One catalog (vektor/ui/themes.json) becomes CSS custom properties per theme.

Every screen, chart and canvas reads the same semantic tokens: surfaces (bg, panel...), text (text, mut,
dim), accents (acc, acc2 and acc-ink for text on acc) and safety states (ok, warn, danger). Safety colours
stay red, amber or yellow and mint; a theme may only shift warn away from its own accent so the two never
look alike. The chosen theme id is kept in settings.json as ui_theme; the server writes it into the page
before the first paint.
"""
import colorsys
import json
import os
import re
import threading

PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui", "themes.json")
DEFAULT = "vektor"
TOKENS = ("bg", "bg2", "panel", "panel2", "line", "line2", "text", "mut", "dim", "acc", "acc2", "accInk")
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_lock = threading.Lock()
_cache = {}


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _hex(c):
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in c)


def _lighten(h, k):
    r, g, b = (v / 255 for v in _rgb(h))
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    return _hex(tuple(v * 255 for v in colorsys.hls_to_rgb(hh, min(1.0, ll + k), ss)))


def _darken(h, k):
    return _lighten(h, -k)


def load():
    """The validated catalog: {"default": id, "themes": [...]} (cached)."""
    with _lock:
        if "cat" not in _cache:
            with open(PATH, encoding="utf-8") as f:
                cat = json.load(f)
            seen = set()
            for t in cat["themes"]:
                if t["id"] in seen or not re.fullmatch(r"[a-z0-9-]{2,32}", t["id"]):
                    raise ValueError(f"Bad theme id {t['id']}")
                seen.add(t["id"])
                for k in TOKENS:
                    if not _HEX.match(t["colors"][k]):
                        raise ValueError(f"Theme {t['id']}: {k} must be #RRGGBB")
                for k in ("ok", "warn", "danger"):
                    if not _HEX.match(t["state"][k]):
                        raise ValueError(f"Theme {t['id']}: state {k} must be #RRGGBB")
                if not isinstance(t.get("stripe", ""), str) or any(ch in t.get("stripe", "") for ch in ";{}<>"):
                    raise ValueError(f"Theme {t['id']}: bad stripe")
            _cache["cat"] = cat
        return _cache["cat"]


def ids():
    return [t["id"] for t in load()["themes"]]


def valid(theme_id):
    return theme_id if theme_id in ids() else DEFAULT


def _block(t):
    c, st = t["colors"], t["state"]
    v = {k.replace("accInk", "acc-ink"): c[k] for k in TOKENS}
    v.update({"ok": st["ok"], "warn": st["warn"], "danger": st["danger"],
              "acc-hi": _lighten(c["acc"], 0.08), "danger-hi": _lighten(st["danger"], 0.06), "danger-lo": _darken(st["danger"], 0.08),
              "stripe": t.get("stripe") or "linear-gradient(90deg,var(--acc),var(--acc2))",
              "rig-metal": _hex(tuple(a * 0.55 + b * 0.45 for a, b in zip(_rgb(c["line2"]), _rgb(c["mut"])))),
              "rig-frame": _hex(tuple(a * 0.7 + b * 0.3 for a, b in zip(_rgb(c["line"]), _rgb(c["line2"])))),
              "rig-chrome": _hex(tuple(a * 0.75 + b * 0.25 for a, b in zip(_rgb(c["text"]), _rgb(c["mut"])))),
              "rig-seat": _hex(tuple(a * 0.6 + b * 0.4 for a, b in zip(_rgb(c["panel2"]), _rgb(c["line2"])))),
              "c-input": c["mut"]})
    # Each axis has its own hue in every theme (not the theme's accents, which are often two shades of one
    # colour): blue, pink, violet, amber, green and orange-red, deeper on light backgrounds so they still read.
    light = sum(_rgb(c["bg"])) / 3 > 140
    v.update(dict(zip(("c-surge", "c-sway", "c-heave", "c-pitch", "c-roll", "c-yaw"),
                      ("#2563EB", "#DB2777", "#7C3AED", "#B45309", "#059669", "#EA580C") if light else
                      ("#60A5FA", "#F472B6", "#A78BFA", "#FBBF24", "#34D399", "#FF7A45"))))
    for k in ("bg", "bg2", "panel", "panel2", "text", "acc", "acc2", "ok", "warn", "danger"):
        v[k + "-rgb"] = ",".join(str(x) for x in _rgb(v[k]))
    return ";".join(f"--{k}:{val}" for k, val in v.items())


def css():
    """CSS for every theme, plus the default on :root for pages without a data-theme."""
    with _lock:
        if "css" in _cache:
            return _cache["css"]
    cat = load()
    default = next(t for t in cat["themes"] if t["id"] == DEFAULT)
    parts = [f":root{{{_block(default)}}}"]
    parts += [f':root[data-theme="{t["id"]}"]{{{_block(t)}}}' for t in cat["themes"]]
    out = "/* generated from themes.json */\n" + "\n".join(parts) + "\n"
    with _lock:
        _cache["css"] = out
    return out


def contrast(a, b):
    def lum(h):
        def f(c):
            c /= 255
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, bl = _rgb(h)
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(bl)
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
