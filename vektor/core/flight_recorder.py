"""Motion flight recorder: the last minute of what Vektor did, kept in memory and saved when it matters.

Every engine tick adds one small frame: the time, which source was picked and whether its data was fresh,
the safety state and fade, the cue (pose), what was asked of the rig (target) and what was actually sent
(out), and whether the rig was connected, armed and sent a frame this tick. Events (the toasts you see)
are kept beside the frames.

The buffer is saved to %APPDATA%\\Vektor\\flight\\ as a small gzip JSON file:
  * when you press STOP (or Esc), when the rig connection is lost, after an internal error,
  * or when you press "Save the last minute" on the Recordings page.

A save holds no file paths, port names or profile names, only the game's short id, numbers and the event
texts, so it can be shared to explain what happened. At most 30 saves are kept (oldest removed first).
Recording a frame takes a few microseconds; a save runs on its own thread and never blocks the motion loop.
"""
import gzip
import json
import os
import re
import threading
import time
from collections import deque

AXES = ("surge", "sway", "heave", "pitch", "roll", "yaw")
STATES = ("off", "arming", "live", "parked", "ending")
SECONDS = 60
MAX_FRAMES = 6500            # 60 s at the 100 Hz motion loop, with a little room
KEEP = 30
NAME_RE = re.compile(r"^flight-\d{8}-\d{6}(-\d+)?\.json\.gz$")


class FlightRecorder:
    def __init__(self, folder):
        self.folder = folder
        self.frames = deque(maxlen=MAX_FRAMES)
        self.events = deque(maxlen=200)
        self.lock = threading.Lock()
        self.last_save = None
        self.ok = True
        self._writers = []

    # ---- recording (motion loop)
    def add(self, now, game, fresh, age, state, ramp, target, out, connected, armed, sent):
        f = (round(now, 4), game or "", 1 if fresh else 0, -1.0 if age is None else round(age, 3),
             STATES.index(state) if state in STATES else 0, round(ramp, 3),
             tuple(round((target or {}).get(a, 0.0), 4) for a in AXES),
             tuple(round(out.get(a, 0.0), 4) for a in AXES),
             (1 if connected else 0) | (2 if armed else 0) | (4 if sent else 0))
        self.frames.append(f)

    def mark(self, now, kind, text):
        self.events.append((round(now, 4), kind, str(text)[:300]))

    # ---- saving (any thread)
    def snapshot(self, now, reason):
        with self.lock:
            frames = [f for f in list(self.frames) if now - f[0] <= SECONDS]
            events = [e for e in list(self.events) if frames and e[0] >= frames[0][0]]
        t0 = frames[0][0] if frames else now
        return {
            "kind": "vektor-flight", "version": 1, "reason": reason,
            "saved": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round((frames[-1][0] - t0) if frames else 0, 2),
            "axes": list(AXES), "states": list(STATES),
            "t": [round(f[0] - t0, 3) for f in frames],
            "game": _runs([f[1] for f in frames]),
            "fresh": [f[2] for f in frames], "age": [f[3] for f in frames],
            "state": [f[4] for f in frames], "ramp": [f[5] for f in frames],
            "target": {a: [f[6][i] for f in frames] for i, a in enumerate(AXES)},
            "out": {a: [f[7][i] for f in frames] for i, a in enumerate(AXES)},
            "rig": [f[8] for f in frames],
            "events": [[round(e[0] - t0, 3), e[1], e[2]] for e in events],
        }

    def save(self, now, reason, wait=False):
        """Write the last minute to a file (on a background thread unless wait=True). Returns the file name."""
        if not self.frames:
            return None
        data = self.snapshot(now, reason)
        os.makedirs(self.folder, exist_ok=True)
        base = time.strftime("flight-%Y%m%d-%H%M%S")
        name, n = base, 1
        while os.path.exists(os.path.join(self.folder, name + ".json.gz")) or (name + ".json.gz") == self.last_save:
            n += 1
            name = f"{base}-{n}"
        fname = name + ".json.gz"
        self.last_save = fname

        def write():
            path = os.path.join(self.folder, fname)
            tmp = path + ".tmp"
            try:
                with gzip.open(tmp, "wt", encoding="utf-8") as f:
                    json.dump(data, f, separators=(",", ":"))
                os.replace(tmp, path)
                self._trim()
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        if wait:
            write()
        else:
            t = threading.Thread(target=write, name="vektor-flight-save", daemon=True)
            self._writers = [w for w in self._writers if w.is_alive()] + [t]
            t.start()
        return fname

    def flush(self, timeout=5.0):
        """Wait for saves still being written (quitting, tests)."""
        for w in list(self._writers):
            w.join(timeout)

    def _trim(self):
        files = sorted(n for n in os.listdir(self.folder) if NAME_RE.match(n))
        for n in files[:-KEEP]:
            try:
                os.remove(os.path.join(self.folder, n))
            except OSError:
                pass

    # ---- reading (UI)
    def list(self):
        out = []
        try:
            names = sorted((n for n in os.listdir(self.folder) if NAME_RE.match(n)), reverse=True)
        except OSError:
            return out
        for n in names:
            try:
                with gzip.open(os.path.join(self.folder, n), "rt", encoding="utf-8") as f:
                    d = json.load(f)
                out.append({"name": n, "reason": d.get("reason", ""), "saved": d.get("saved", ""),
                            "seconds": d.get("seconds", 0), "events": len(d.get("events", [])),
                            "stops": sum(1 for e in d.get("events", []) if "STOP" in e[2])})
            except (OSError, ValueError, EOFError):
                continue
        return out

    def path(self, name):
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise ValueError("Unknown flight recording.")
        p = os.path.join(self.folder, name)
        if not os.path.isfile(p):
            raise ValueError("That flight recording is gone.")
        return p

    def load(self, name):
        with gzip.open(self.path(name), "rt", encoding="utf-8") as f:
            return json.load(f)

    def delete(self, name):
        os.remove(self.path(name))


def _runs(values):
    """Run-length list [[value, count], ...] so a minute of the same game id stays tiny."""
    out = []
    for v in values:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out
