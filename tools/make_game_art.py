"""Generate Vektor's own fallback artwork for each supported game (original, no game logos or key art).

    python -B tools/make_game_art.py

Writes vektor/ui/assets/games/<game>/{icon,hero,logo}.svg. These ship with Vektor so a new install looks
finished with no internet, no Steam and an empty cache. Official artwork, when it is on this PC or can be
downloaded, replaces them at run time (vektor/games/art.py). Everything here is drawn from simple shapes:
racing lines, kerbs, gravel, mountains, light trails, contrails. Titles are plain text in the system font.
"""
import math
import os
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "vektor", "ui", "assets", "games")

GAMES = {
    # key: title, monogram, sky top, sky bottom, accent, accent 2, motif
    "ac": ("Assetto Corsa", "AC", "#0B1A24", "#123B4A", "#E9F1F5", "#E2493B", "circuit"),
    "acc": ("Assetto Corsa Competizione", "ACC", "#070B1C", "#1A1F3F", "#FFB547", "#F4F1EA", "night"),
    "dirt2": ("DiRT Rally 2.0", "DR2", "#14120C", "#3B3420", "#E8B04A", "#9FB36A", "gravel"),
    "wrc": ("EA SPORTS WRC", "WRC", "#0E1626", "#3A5368", "#F4C26B", "#E8EEF3", "mountain"),
    "f1": ("F1 25", "F1", "#0A0A0E", "#1E1E2A", "#FF3B30", "#F2F2F2", "straight"),
    "ace7": ("Ace Combat 7: Skies Unknown", "AC7", "#0C1F3A", "#5B86B4", "#FFFFFF", "#F2C185", "sky"),
    "ace8": ("Ace Combat 8: Wings of Theve", "AC8", "#060A1E", "#1D2E5C", "#BFE4FF", "#7EF0C8", "aurora"),
}


def motif(kind, w, h, a1, a2, rnd):
    s = []
    if kind == "circuit":
        path = f"M{-0.05*w:.0f},{0.85*h:.0f} C{0.25*w:.0f},{0.95*h:.0f} {0.35*w:.0f},{0.35*h:.0f} {0.6*w:.0f},{0.42*h:.0f} S{0.95*w:.0f},{0.2*h:.0f} {1.05*w:.0f},{0.32*h:.0f}"
        s.append(f'<path d="{path}" fill="none" stroke="#000" stroke-opacity=".35" stroke-width="{0.16*h:.0f}" stroke-linecap="round"/>')
        s.append(f'<path d="{path}" fill="none" stroke="{a1}" stroke-opacity=".22" stroke-width="{0.012*h:.1f}" stroke-dasharray="{0.04*w:.0f} {0.03*w:.0f}"/>')
        for i in range(9):          # kerb at the apex
            x, y = 0.47 * w + i * 0.018 * w, 0.5 * h - i * 0.006 * h
            s.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{0.018*w:.0f}" height="{0.022*h:.0f}" fill="{a2 if i % 2 else a1}" opacity=".85" transform="rotate(-12 {x:.0f} {y:.0f})"/>')
    elif kind == "night":
        for i in range(7):
            y0 = 0.55 * h + i * 0.045 * h
            col = a1 if i % 3 else a2
            s.append(f'<path d="M{-0.05*w:.0f},{y0:.0f} C{0.3*w:.0f},{y0-0.25*h:.0f} {0.6*w:.0f},{y0+0.1*h:.0f} {1.05*w:.0f},{y0-0.32*h:.0f}" fill="none" stroke="{col}" stroke-opacity="{0.15+0.08*i:.2f}" stroke-width="{1.5+i*0.9:.1f}" filter="url(#glow)"/>')
        for i in range(14):
            x = (i + 0.5) / 14 * w
            s.append(f'<circle cx="{x:.0f}" cy="{0.28*h:.0f}" r="{0.006*h+1:.1f}" fill="{a1}" opacity=".55"/>')
    elif kind == "gravel":
        s.append(f'<path d="M0,{h:.0f} L0,{0.62*h:.0f} Q{0.2*w:.0f},{0.5*h:.0f} {0.35*w:.0f},{0.58*h:.0f} T{0.7*w:.0f},{0.5*h:.0f} T{w:.0f},{0.55*h:.0f} L{w:.0f},{h:.0f}Z" fill="#000" opacity=".35"/>')
        for _ in range(26):       # tree line
            x = rnd.uniform(0, w); t = rnd.uniform(0.12, 0.3) * h
            s.append(f'<path d="M{x:.0f},{0.6*h:.0f} l{-0.02*w:.0f},0 l{0.02*w:.0f},{-t:.0f} l{0.02*w:.0f},{t:.0f}Z" fill="{a2}" opacity=".18"/>')
        for _ in range(160):      # gravel spray
            x, y = rnd.uniform(0.45, 1.0) * w, rnd.uniform(0.55, 0.95) * h
            s.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rnd.uniform(0.8, 3.2):.1f}" fill="{a1}" opacity="{rnd.uniform(.15,.6):.2f}"/>')
    elif kind == "mountain":
        for k, op in ((0, ".35"), (1, ".55"), (2, ".8")):
            pts = [(0, h)]
            x = 0
            while x < w:
                x += rnd.uniform(0.06, 0.14) * w
                pts.append((x, (0.35 + 0.15 * k) * h - rnd.uniform(0, 0.22) * h))
            pts.append((w, h))
            s.append('<path d="M' + " L".join(f"{p[0]:.0f},{p[1]:.0f}" for p in pts) + f'Z" fill="#02060E" opacity="{op}"/>')
        s.append(f'<path d="M{0.1*w:.0f},{h:.0f} C{0.4*w:.0f},{0.8*h:.0f} {0.2*w:.0f},{0.7*h:.0f} {0.55*w:.0f},{0.66*h:.0f} S{0.75*w:.0f},{0.6*h:.0f} {0.9*w:.0f},{0.62*h:.0f}" fill="none" stroke="{a1}" stroke-opacity=".7" stroke-width="{0.01*h+1:.1f}" stroke-dasharray="{0.02*w:.0f} {0.015*w:.0f}"/>')
    elif kind == "straight":
        for i in range(28):
            y = rnd.uniform(0.15, 0.95) * h; x = rnd.uniform(-0.2, 0.6) * w; L = rnd.uniform(0.2, 0.6) * w
            s.append(f'<rect x="{x:.0f}" y="{y:.0f}" width="{L:.0f}" height="{rnd.uniform(1, 3):.1f}" fill="{a2}" opacity="{rnd.uniform(.06,.25):.2f}"/>')
        for i in range(5):        # start lights
            cx = 0.62 * w + i * 0.06 * w
            s.append(f'<rect x="{cx-0.022*w:.0f}" y="{0.18*h:.0f}" width="{0.044*w:.0f}" height="{0.16*h:.0f}" rx="{0.01*w:.0f}" fill="#111" opacity=".9"/>')
            s.append(f'<circle cx="{cx:.0f}" cy="{0.26*h:.0f}" r="{0.045*h:.0f}" fill="{a1}" filter="url(#glow)"/>')
    elif kind in ("sky", "aurora"):
        if kind == "aurora":
            s.append(f'<path d="M0,{0.35*h:.0f} C{0.3*w:.0f},{0.1*h:.0f} {0.6*w:.0f},{0.5*h:.0f} {w:.0f},{0.2*h:.0f} L{w:.0f},{0.45*h:.0f} C{0.6*w:.0f},{0.7*h:.0f} {0.3*w:.0f},{0.3*h:.0f} 0,{0.55*h:.0f}Z" fill="{a2}" opacity=".16" filter="url(#glow)"/>')
            for _ in range(70):
                s.append(f'<circle cx="{rnd.uniform(0, w):.0f}" cy="{rnd.uniform(0, 0.6*h):.0f}" r="{rnd.uniform(.5, 1.6):.1f}" fill="#fff" opacity="{rnd.uniform(.3,.9):.2f}"/>')
        for k in range(4):        # cloud banks
            y = (0.62 + 0.09 * k) * h
            s.append(f'<ellipse cx="{(0.2+0.25*k)*w:.0f}" cy="{y:.0f}" rx="{0.45*w:.0f}" ry="{0.07*h:.0f}" fill="#fff" opacity="{0.05+0.03*k:.2f}"/>')
        for k, off in enumerate((0, 0.05)):   # contrails
            s.append(f'<path d="M{-0.05*w:.0f},{(0.7+off)*h:.0f} C{0.3*w:.0f},{(0.55+off)*h:.0f} {0.55*w:.0f},{(0.2+off)*h:.0f} {0.82*w:.0f},{(0.28-off)*h:.0f}" fill="none" stroke="{a1}" stroke-opacity="{0.55-0.15*k:.2f}" stroke-width="{3-k:.0f}" stroke-linecap="round"/>')
        s.append(f'<path d="M{0.82*w:.0f},{0.28*h:.0f} l{-0.03*w:.0f},{0.012*h:.0f} l{0.005*w:.0f},{-0.02*h:.0f}Z" fill="{a1}"/>')
        for i in range(-2, 3):    # a pitch ladder, like a head-up display
            y = 0.5 * h + i * 0.08 * h
            s.append(f'<path d="M{0.12*w:.0f},{y:.0f} h{0.05*w:.0f} v{0.012*h:.0f} M{0.3*w:.0f},{y:.0f} h{-0.05*w:.0f} v{0.012*h:.0f}" fill="none" stroke="{a2}" stroke-opacity=".35" stroke-width="1.5"/>')
    return "".join(s)


def defs(top, bottom):
    return (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{top}"/>'
            f'<stop offset="1" stop-color="{bottom}"/></linearGradient>'
            '<filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="3"/></filter>'
            '<linearGradient id="shade" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#000" stop-opacity=".55"/>'
            '<stop offset=".6" stop-color="#000" stop-opacity="0"/></linearGradient></defs>')


def main():
    for key, (title, mono, top, bottom, a1, a2, kind) in GAMES.items():
        rnd = random.Random(key)
        d = os.path.join(OUT, key)
        os.makedirs(d, exist_ok=True)
        W, H = 1600, 520
        hero = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid slice">'
                f'{defs(top, bottom)}<rect width="{W}" height="{H}" fill="url(#bg)"/>{motif(kind, W, H, a1, a2, rnd)}'
                f'<rect width="{W}" height="{H}" fill="url(#shade)"/></svg>')
        S = 256
        rnd = random.Random(key)
        icon = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {S} {S}">{defs(top, bottom)}'
                f'<rect width="{S}" height="{S}" rx="40" fill="url(#bg)"/>'
                f'<g opacity=".9">{motif(kind, S, S, a1, a2, rnd)}</g>'
                f'<rect x="0" y="{S*0.58:.0f}" width="{S}" height="{S*0.42:.0f}" fill="#000" opacity=".35"/>'
                f'<text x="{S/2:.0f}" y="{S*0.86:.0f}" text-anchor="middle" font-family="Segoe UI Variable Display,Segoe UI,Arial,sans-serif" '
                f'font-weight="800" font-size="{(76 if len(mono) <= 2 else 60):.0f}" letter-spacing="2" fill="#fff">{mono}</text></svg>')
        words = title.upper()
        size = 92 if len(words) < 16 else 70 if len(words) < 24 else 56
        logo = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1400 240">'
                f'<text x="0" y="150" font-family="Segoe UI Variable Display,Segoe UI,Arial,sans-serif" font-weight="800" '
                f'font-size="{size}" letter-spacing="6" fill="#FFFFFF">{words}</text>'
                f'<rect x="4" y="182" width="180" height="6" rx="3" fill="{a1}"/><rect x="196" y="182" width="60" height="6" rx="3" fill="{a2}"/></svg>')
        for name, svg in (("hero", hero), ("icon", icon), ("logo", logo)):
            with open(os.path.join(d, name + ".svg"), "w", encoding="utf-8") as f:
                f.write(svg)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
