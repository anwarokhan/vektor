"""Live telemetry sources and automatic game selection.

UDP games share one non-blocking listener per port (DiRT Rally 2.0 and F1 both default to 20777;
packets are told apart by size and header). Assetto Corsa / ACC are read from shared memory.
Ace Combat follows your controller, and only while an Ace Combat game is running or selected.
"""
import math
import socket
import struct
import time

from ..core.telemetry import Sample
from ..platform import win32
from . import decoders as D

STALE_S = 0.5

# Process names used for detection (lower case). Editable in settings: names_<game>.
PROCESS_NAMES = {
    "ac": ["acs.exe"],
    "acc": ["ac2-win64-shipping.exe"],
    "dirt2": ["dirtrally2.exe"],
    "wrc": ["wrc.exe", "wrc-win64-shipping.exe"],
    "f1": ["f1_25.exe"],
    "ace7": ["ace7game.exe", "ace7game-win64-shipping.exe"],
    "ace8": ["ace8game.exe", "ace8game-win64-shipping.exe", "acecombat8.exe"],
}


class Feed:
    """Per-game freshness and rate bookkeeping."""

    def __init__(self, key):
        self.key = key
        self.sample = None
        self.t = 0.0
        self.count = 0
        self.rate = 0.0
        self._win_t = time.monotonic()
        self._win_n = 0
        self.errors = 0
        self.last_error = ""

    def push(self, sample, now):
        sample.t = now
        self.sample = sample
        self.t = now
        self.count += 1
        self._win_n += 1

    def tick(self, now):
        if now - self._win_t >= 1.0:
            self.rate = self._win_n / (now - self._win_t)
            self._win_n = 0
            self._win_t = now

    def fresh(self, now):
        return self.sample is not None and now - self.t <= STALE_S

    def status(self, now):
        return {"fresh": self.fresh(now), "rate": round(self.rate, 1), "packets": self.count,
                "age": round(now - self.t, 2) if self.t else None, "errors": self.errors,
                "last_error": self.last_error}


class UdpHub:
    def __init__(self, bind_host="127.0.0.1"):
        self.bind_host = bind_host
        self.socks = {}
        self.handlers = {}
        self.errors = {}

    def listen(self, port, handler):
        self.handlers.setdefault(port, []).append(handler)
        if port in self.socks:
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((self.bind_host, port))
            s.setblocking(False)
            self.socks[port] = s
            self.errors.pop(port, None)
        except OSError as e:
            self.errors[port] = f"Port {port} is in use by another program ({e.strerror or e})."

    def poll(self, now):
        for port, s in self.socks.items():
            for _ in range(256):
                try:
                    data, _addr = s.recvfrom(4096)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    break
                for h in self.handlers.get(port, []):
                    h(data, now)

    def close(self):
        for s in self.socks.values():
            s.close()
        self.socks.clear()
        self.handlers.clear()


class Sources:
    def __init__(self, settings):
        self.settings = settings
        self.feeds = {k: Feed(k) for k in ("ac", "acc", "dirt2", "wrc", "f1", "ace7", "ace8", "test", "replay")}
        self.hub = UdpHub("0.0.0.0" if settings.get("accept_lan_telemetry") else "127.0.0.1")
        self.dirt = D.DirtTracker()
        self.f1 = D.F1Tracker()
        self.wrc = D.WrcTracker()
        self.wrc_fmt = settings.get("wrc_layout") or D.wrc_format(["float32"] * len(D.WRC_CHANNELS))
        self.plane = D.VirtualAircraft()
        self.controllers = win32.Controllers()
        self.running = set()
        self.exe_paths = {}
        self._proc_t = -10.0
        self._ac = None
        self._ac_try = -10.0
        self._ac_prev_pid = None
        self._ac_prev_susp = None
        self._ac_prev_t = 0.0
        self.test = None
        self.replay = None
        self.hub.listen(int(settings.get("port_codemasters", 20777)), self._on_codemasters)
        wrc_port = int(settings.get("port_wrc", 20790))
        self.hub.listen(wrc_port, self._on_wrc)

    # ---- UDP handlers
    def _on_codemasters(self, data, now):
        try:
            if len(data) == D.DIRT_SIZE:
                s = self.dirt.feed(D.decode_dirt(data))
                if s:
                    self.feeds["dirt2"].push(s, now)
            elif len(data) == D.F1_MOTION_SIZE:
                s = self.f1.feed(D.decode_f1_motion(data))
                if s:
                    self.feeds["f1"].push(s, now)
            elif len(data) >= 29 and struct.unpack_from("<H", data, 0)[0] >= 2023:
                pass  # other F1 packet types: ignored
        except (ValueError, struct.error) as e:
            f = self.feeds["f1" if len(data) != D.DIRT_SIZE else "dirt2"]
            f.errors += 1
            f.last_error = str(e)

    def _on_wrc(self, data, now):
        try:
            s = self.wrc.feed(D.decode_wrc(data, self.wrc_fmt), now)
            if s:
                self.feeds["wrc"].push(s, now)
        except (ValueError, struct.error) as e:
            self.feeds["wrc"].errors += 1
            self.feeds["wrc"].last_error = str(e)

    def set_wrc_layout(self, fmt):
        self.wrc_fmt = fmt

    # ---- shared memory (AC / ACC)
    def _poll_ac(self, now):
        if not win32.IS_WINDOWS:
            return
        if self._ac is None:
            if now - self._ac_try < 2.0:
                return
            self._ac_try = now
            physics = None
            try:
                physics = win32.Mapping("Local\\acpmf_physics", D.AC_PHYSICS_SIZE)
                self._ac = (physics, win32.Mapping("Local\\acpmf_graphics", D.AC_GRAPHICS_READ))
            except OSError:
                if physics is not None:          # don't leak the first view when the second isn't there
                    physics.close()
                self._ac = None
                return
        try:
            phys = self._ac[0].read()
            graph = self._ac[1].read()
            dt = now - self._ac_prev_t if self._ac_prev_t else 0.0
            game = "acc" if "acc" in self.running or "ac2-win64-shipping.exe" in self._names else "ac"
            pid, susp, s = D.decode_ac(phys, graph, self._ac_prev_susp, dt, game)
        except (OSError, ValueError, struct.error) as e:
            if isinstance(e, OSError):
                for m in self._ac:
                    m.close()
                self._ac = None
            return
        if pid == self._ac_prev_pid and not s.paused:
            return
        self._ac_prev_pid = pid
        self._ac_prev_susp = susp
        self._ac_prev_t = now
        self.feeds[game].push(s, now)

    # ---- processes
    _names = set()

    def _poll_processes(self, now):
        if now - self._proc_t < 2.0:
            return
        self._proc_t = now
        try:
            self._names = win32.process_names()
        except OSError:
            self._names = set()
        names_cfg = dict(PROCESS_NAMES)
        for game in names_cfg:
            extra = self.settings.get(f"names_{game}")
            if extra:
                names_cfg[game] = [n.lower() for n in extra]
        running = {g for g, ns in names_cfg.items() if any(n in self._names for n in ns)}
        new = running - self.running - set(self.exe_paths)
        self.running = running
        if new:    # remember where newly started games live (used for their icons)
            try:
                paths = win32.exe_paths({n for g in new for n in names_cfg[g]})
            except OSError:
                paths = {}
            for g in new:
                for n in names_cfg[g]:
                    if n in paths:
                        self.exe_paths[g] = paths[n]
                        break

    # ---- Ace Combat via controller
    def _poll_flight(self, now, game, dt):
        mode = self.settings.get("flight_input", "auto")
        ctl = None
        if mode in ("auto", "gamepad"):
            ctl = self.controllers.gamepad()      # XInput pads also show up as joysticks, so try them first
        if ctl is None and mode in ("auto", "joystick"):
            ctl = self.controllers.joystick()
        if ctl is None:
            self.feeds[game].last_error = "No controller found"
            return
        s = self.plane.step(ctl, dt, game, bool(self.settings.get("flight_invert_pitch")))
        s.extra = {"input": {k: round(v, 3) for k, v in ctl.items() if isinstance(v, float)}}
        self.feeds[game].push(s, now)

    # ---- main poll
    def poll(self, now, dt, selected):
        self._poll_processes(now)
        self.hub.poll(now)
        self._poll_ac(now)
        flight = None
        if selected in ("ace7", "ace8"):
            flight = selected
        elif selected == "auto":
            flight = next((g for g in ("ace8", "ace7") if g in self.running), None)
        if flight:
            self._poll_flight(now, flight, dt)
        if self.test is not None and selected == "test":
            self.feeds["test"].push(self.test.step(now), now)
        if self.replay is not None and selected == "replay":
            s = self.replay.step(now)
            if s is not None:
                self.feeds["replay"].push(s, now)
        for f in self.feeds.values():
            f.tick(now)
        return self.pick(now, selected)

    def pick(self, now, selected):
        if selected not in ("auto", None, ""):
            f = self.feeds.get(selected)
            return selected, (f.sample if f and f.fresh(now) else None)
        fresh = [k for k in ("f1", "wrc", "dirt2", "acc", "ac", "ace8", "ace7") if self.feeds[k].fresh(now)]
        if fresh:
            return fresh[0], self.feeds[fresh[0]].sample
        running = next((g for g in ("f1", "wrc", "dirt2", "acc", "ac", "ace8", "ace7") if g in self.running), None)
        return running, None

    def status(self, now):
        return {"feeds": {k: f.status(now) for k, f in self.feeds.items()},
                "running": sorted(self.running), "udp_errors": dict(self.hub.errors)}

    def close(self):
        self.hub.close()
        if self._ac:
            for m in self._ac:
                m.close()


class TestSignal:
    """Slow sine on one axis (or all), for tuning and rig checks without a game."""

    def __init__(self, axis="pitch", amplitude=0.5, period=4.0, shape="sine"):
        self.axis = axis
        self.amplitude = amplitude
        self.period = period
        self.shape = shape if shape in ("sine", "hold") else "sine"
        self.t0 = time.monotonic()

    def _phase(self, now):
        x = ((now - self.t0) / max(0.5, self.period)) % 1.0
        if self.shape == "hold":
            # one way only, so you can see which way the axis goes: ease out to +amplitude, hold, ease back, rest
            if x < 0.25:
                return 0.5 - 0.5 * math.cos(math.pi * x / 0.25)
            if x < 0.5:
                return 1.0
            if x < 0.75:
                return 0.5 + 0.5 * math.cos(math.pi * (x - 0.5) / 0.25)
            return 0.0
        return math.sin(2 * math.pi * x)

    def step(self, now):
        ph = self._phase(now)
        a = self.amplitude * ph
        s = Sample(game="test")
        s.extra = {"pose": {ax: (a if self.axis in (ax, "all") else 0.0) for ax in ("surge", "sway", "heave", "pitch", "roll", "yaw")}}
        if self.axis in ("pitch", "all"):
            s.pitch_deg = a * 15.0
        if self.axis in ("roll", "all"):
            s.roll_deg = a * 15.0
        if self.axis in ("heave", "all"):
            s.heave_g = a
        if self.axis in ("surge", "all"):
            s.surge_g = a
        if self.axis in ("sway", "all"):
            s.sway_g = a
        if self.axis in ("yaw", "all"):
            s.yaw_rate = a * 90.0
        return s
