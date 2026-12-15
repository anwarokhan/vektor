"""Record telemetry to .vkr files (gzip JSON lines) and replay them through the cueing.

Recordings hold what the game sent (normalized Sample fields), not rig positions, so a lap
recorded on one rig can be replayed while tuning any rig.
"""
import gzip
import json
import os
import re
import time

from .telemetry import Sample

FIELDS = ("surge_g", "sway_g", "heave_g", "pitch_deg", "roll_deg", "yaw_rate", "speed", "road")
MAX_SECONDS = 60 * 60


class Recorder:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.f = None
        self.path = None
        self.t0 = 0.0
        self.last = -1.0
        self.frames = 0

    @property
    def active(self):
        return self.f is not None

    def start(self, game, now):
        self.stop()
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        self.path = os.path.join(self.folder, f"{stamp}_{game or 'unknown'}.vkr")
        self.f = gzip.open(self.path, "wt", encoding="utf-8")
        self.f.write(json.dumps({"vektor": 1, "game": game, "started": time.time()}) + "\n")
        self.t0 = now
        self.last = -1.0
        self.frames = 0
        return os.path.basename(self.path)

    def add(self, sample, now):
        if self.f is None or sample is None:
            return
        t = now - self.t0
        if t - self.last < 1 / 70.0:      # up to ~60 Hz, tolerant of jitter
            return
        if t > MAX_SECONDS:
            self.stop()
            return
        self.last = t
        row = [round(t, 4)] + [round(getattr(sample, k), 5) for k in FIELDS] + [1 if sample.paused else 0]
        self.f.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.frames += 1

    def stop(self):
        if self.f is not None:
            self.f.close()
        self.f = None

    def status(self, now):
        return {"active": self.active, "file": os.path.basename(self.path) if self.path else None,
                "seconds": round(now - self.t0, 1) if self.active else 0, "frames": self.frames}


def safe_name(name):
    base = os.path.basename(name or "")
    if not re.fullmatch(r"[\w\-. ]+\.vkr", base):
        raise ValueError("Unknown recording")
    return base


def list_recordings(folder):
    out = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder), reverse=True):
        if not name.endswith(".vkr"):
            continue
        p = os.path.join(folder, name)
        game = None
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                game = json.loads(f.readline()).get("game")
        except (OSError, ValueError, EOFError):
            pass
        out.append({"name": name, "bytes": os.path.getsize(p), "modified": os.path.getmtime(p), "game": game})
    return out


class Replay:
    def __init__(self, path, loop=True):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            head = json.loads(f.readline())
            if head.get("vektor") != 1:
                raise ValueError("Not a Vektor recording")
            self.rows = [json.loads(line) for line in f if line.strip()]
        if not self.rows:
            raise ValueError("Recording is empty")
        self.game = head.get("game")
        self.name = os.path.basename(path)
        self.loop = loop
        self.duration = self.rows[-1][0]
        self.t0 = None
        self.i = 0
        self.speed = 1.0

    def step(self, now):
        if self.t0 is None:
            self.t0 = now
        t = (now - self.t0) * self.speed
        if t > self.duration:
            if not self.loop:
                return None
            self.t0 = now
            self.i = 0
            t = 0.0
        while self.i + 1 < len(self.rows) and self.rows[self.i + 1][0] <= t:
            self.i += 1
        r = self.rows[self.i]
        s = Sample(game="replay")
        for k, v in zip(FIELDS, r[1:]):
            setattr(s, k, float(v))
        s.paused = bool(r[len(FIELDS) + 1]) if len(r) > len(FIELDS) + 1 else False
        kind = "aircraft" if self.game in ("ace7", "ace8") else "car"
        s.kind = kind
        return s

    def progress(self, now):
        if self.t0 is None:
            return 0.0
        return min(1.0, ((now - self.t0) * self.speed) / max(0.01, self.duration))
