"""Ghost lap: run one recording through two motion profiles, offline, and compare what each would ask of the rig.

Nothing is sent and the motion loop isn't touched: each profile gets its own fresh Cue and the recording's
samples are fed in at their recorded times. For every axis the rig can move it returns the two output traces
(at 50 Hz, as a share of the axis's range) and:

  peak       the largest movement, as a share of the axis's range
  average    the mean size of the movement (RMS)
  clipped    share of the drive spent pressed against the profile's limit (the cue had more to give)
  fastest    the quickest change, in range per second (what the actuators must keep up with)
  lag        for pitch and roll: how far the movement trails the g-force that causes it (ms)

Outputs are before intensity, so both are compared at 100%.
"""
import gzip
import json
import math

from .cue import Cue
from .recorder import FIELDS
from .telemetry import AXES, Sample

RATE = 50.0              # output points per second
MAX_POINTS = 4000


def load_rows(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        head = json.loads(f.readline())
        if head.get("vektor") != 1:
            raise ValueError("Not a Vektor recording.")
        rows = [json.loads(line) for line in f if line.strip()]
    if len(rows) < 10:
        raise ValueError("That recording is too short to compare.")
    return head, rows


def _sample(row, kind):
    s = Sample(game="replay")
    for k, v in zip(FIELDS, row[1:]):
        setattr(s, k, float(v))
    s.paused = bool(row[len(FIELDS) + 1]) if len(row) > len(FIELDS) + 1 else False
    s.kind = kind
    return s


def run(rows, profile, axes, kind):
    """One profile over the recording: {t: [...], out: {axis: [...]}, raw: {surge, sway}} at RATE."""
    cue = Cue()
    pose = {a: 0.0 for a in AXES}
    t_prev = rows[0][0]
    t_next = rows[0][0]
    ts, out = [], {a: [] for a in axes}
    raw = {"surge": [], "sway": []}
    for r in rows:
        t = r[0]
        s = _sample(r, kind)
        dt = t - t_prev
        t_prev = t
        if not s.paused and dt > 0:
            pose = cue.update(s, profile, dt)
        while t >= t_next:                          # resample to a fixed rate for charts and lag
            ts.append(round(t_next - rows[0][0], 3))
            for a in axes:
                out[a].append(round(pose.get(a, 0.0), 4))
            raw["surge"].append(s.surge_g)
            raw["sway"].append(s.sway_g)
            t_next += 1.0 / RATE
    return {"t": ts, "out": out, "raw": raw}


def _lag_ms(cause, effect, max_ms=600):
    """Delay (ms) at which `effect` best follows `cause` (normalised cross-correlation, 0..max_ms)."""
    n = min(len(cause), len(effect))
    if n < 50:
        return None
    c, e = cause[:n], effect[:n]
    mc, me = sum(c) / n, sum(e) / n
    c = [x - mc for x in c]
    e = [x - me for x in e]
    sc = math.sqrt(sum(x * x for x in c)) or 1.0
    se = math.sqrt(sum(x * x for x in e)) or 1.0
    best, best_k = -2.0, 0
    for k in range(0, int(max_ms / 1000 * RATE) + 1):
        v = sum(c[i] * e[i + k] for i in range(n - k)) / (sc * se)
        if v > best:
            best, best_k = v, k
    return round(best_k * 1000 / RATE) if best > 0.2 else None


def stats(trace, profile, axes):
    out = {}
    for a in axes:
        v = trace["out"][a]
        if not v:
            continue
        lim = float(profile["axes"][a].get("limit", 1.0)) or 1.0
        peak = max(abs(x) for x in v)
        rms = math.sqrt(sum(x * x for x in v) / len(v))
        clipped = sum(1 for x in v if abs(x) >= 0.97 * lim) / len(v)
        fastest = max((abs(v[i + 1] - v[i]) * RATE for i in range(len(v) - 1)), default=0.0)
        row = {"peak": round(peak, 3), "average": round(rms, 3), "clipped": round(clipped, 4), "fastest": round(fastest, 2)}
        if a in ("pitch", "roll"):
            cause = trace["raw"]["surge" if a == "pitch" else "sway"]
            row["lag_ms"] = _lag_ms(cause, v)
        out[a] = row
    return out


def compare(path, profiles, names, axes):
    """profiles: two motion profiles; names: their labels; axes: the axes this rig can move."""
    head, rows = load_rows(path)
    kind = "aircraft" if head.get("game") in ("ace7", "ace8") else "car"
    traces = [run(rows, p, axes, kind) for p in profiles]
    step = max(1, math.ceil(len(traces[0]["t"]) / MAX_POINTS))
    return {
        "recording": head.get("game"), "seconds": round(rows[-1][0] - rows[0][0], 1), "rate": RATE / step,
        "axes": list(axes), "t": traces[0]["t"][::step],
        "runs": [{"name": n, "out": {a: tr["out"][a][::step] for a in axes}, "stats": stats(tr, p, axes)}
                 for n, tr, p in zip(names, traces, profiles)],
    }
