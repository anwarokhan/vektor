"""A synthetic demo lap, written as an ordinary recording, so you can watch a rig move without a game.

It is made up, not captured from a game: a 78-second lap of an imaginary circuit with two long straights, a
hairpin, fast sweepers, a chicane over kerbs and a crest. Speeds and loads are plausible for a GT car
(about 1.5 g braking and 1.4 g cornering) so the rig view, the session statistics and the styles have
something realistic to show. Replaying it goes through the normal cueing like any recording.
"""
import gzip
import json
import math
import os
import random
import time

NAME = "Demo lap - synthetic.vkr"
G = 9.81
# (length m, corner radius m or 0 for straight, direction +1 right / -1 left, kerbs, crest)
TRACK = [(620, 0, 0, 0, 0), (0, 22, 1, 0, 0), (180, 0, 0, 0, 0), (260, 160, -1, 0, 0), (140, 0, 0, 0, 1),
         (220, 210, 1, 0, 0), (120, 0, 0, 0, 0), (0, 45, -1, 1, 0), (0, 45, 1, 1, 0), (520, 0, 0, 0, 0),
         (0, 60, 1, 0, 0), (300, 0, 0, 0, 0), (200, 120, -1, 0, 0), (260, 0, 0, 0, 0)]
GRIP = 1.4 * G          # cornering
BRAKE = 1.5 * G
ACCEL_LOW, ACCEL_HIGH, VMAX = 0.75 * G, 0.18 * G, 72.0


def _segments():
    """Expand the track into 1 m steps: (curvature 1/m signed, kerb, crest)."""
    pts = []
    for length, radius, direction, kerb, crest in TRACK:
        n = int(length) if radius == 0 else int(math.pi * radius * (0.5 if radius > 100 else 0.75))
        for i in range(max(1, n)):
            k = 0.0 if radius == 0 else direction / radius
            pts.append((k, kerb, crest and abs(i - n / 2) < 25))
    return pts


def _speed_profile(pts):
    vmax = [min(VMAX, math.sqrt(GRIP / abs(k))) if k else VMAX for k, _, _ in pts]
    v = vmax[:]
    for _ in range(2):                                   # two passes so the lap joins up
        for i in range(1, len(v)):                       # accelerate out of corners
            a = ACCEL_LOW + (ACCEL_HIGH - ACCEL_LOW) * min(1.0, v[i - 1] / VMAX)
            v[i] = min(v[i], math.sqrt(v[i - 1] ** 2 + 2 * a))
        v[0] = min(v[0], math.sqrt(v[-1] ** 2 + 2 * ACCEL_LOW))
        for i in range(len(v) - 2, -1, -1):              # brake into them
            v[i] = min(v[i], math.sqrt(v[i + 1] ** 2 + 2 * BRAKE))
        v[-1] = min(v[-1], math.sqrt(v[0] ** 2 + 2 * BRAKE))
    return v


def rows(rate=60.0, seed=7):
    """Recording rows: [t, surge_g, sway_g, heave_g, pitch_deg, roll_deg, yaw_rate, speed, road, paused]."""
    rnd = random.Random(seed)
    pts = _segments()
    v = _speed_profile(pts)
    out, s, t, dt = [], 0.0, 0.0, 1.0 / rate
    lon_f = lat_f = 0.0
    n = len(pts)
    while s < n - 1:
        i = int(s)
        f = s - i
        speed = v[i] * (1 - f) + v[min(n - 1, i + 1)] * f
        k, kerb, crest = pts[i]
        dv = (v[min(n - 1, i + 1)] - v[i])
        lon = dv * speed / G                              # dv/ds * v = dv/dt
        lat = speed * speed * k / G
        lon_f += (lon - lon_f) * 0.25                     # weight transfer takes a moment
        lat_f += (lat - lat_f) * 0.25
        heave = rnd.gauss(0, 0.04) + (0.55 * math.sin(t * 38) if kerb and abs(lat) > 0.4 else 0.0) + (-0.45 if crest else 0.0)
        road = max(-1.0, min(1.0, rnd.gauss(0, 0.18) + (0.8 * math.sin(t * 45) if kerb else 0.0)))
        pitch = 0.6 * lon_f + 1.8 * math.sin(s / 140.0)      # squat and dive on a gently rolling road
        roll = 0.7 * lat_f                                    # body roll, right side up in a right-hander
        yaw = math.degrees(speed * k)
        out.append([round(t, 4), round(lon_f, 5), round(lat_f, 5), round(heave, 5), round(pitch, 5), round(roll, 5),
                    round(yaw, 5), round(speed, 5), round(road, 5), 0])
        s += speed * dt
        t += dt
    return out


def write(folder, game="ac"):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, NAME)
    with gzip.open(path + ".tmp", "wt", encoding="utf-8") as f:
        f.write(json.dumps({"vektor": 1, "game": game, "started": time.time(), "synthetic": True,
                            "note": "Made up by Vektor for demos, not captured from a game"}) + "\n")
        for r in rows():
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    os.replace(path + ".tmp", path)
    return NAME
