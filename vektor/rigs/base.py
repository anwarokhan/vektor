"""Common rig driver interface.

A rig turns Vektor's normalized pose (each axis -1..1, see core.telemetry) into whatever its
controller speaks. Drivers are polled from the engine thread only; they never block for long.
"""
import time

SIM_PORT = "SIM"


class Rig:
    kind = "base"
    title = "Rig"
    axes = ()            # axes this rig can reproduce
    rate_hz = 50

    def __init__(self, settings):
        self.settings = settings
        self.port = None
        self.dev = None
        self.armed = False
        self.arm_pending = False
        self.message = "Not connected"
        self.log = []
        self.last_error = ""
        self._rx = bytearray()
        self._next_send = 0.0
        self.no_reply = False

    # ---- connection
    def make_device(self, port):
        if port == SIM_PORT:
            return self.simulator()
        from ..platform.win32 import Serial
        return Serial(port, self.baud())

    def baud(self):
        return 115200

    def simulator(self):
        raise NotImplementedError

    @property
    def connected(self):
        return self.dev is not None

    def open(self, port):
        self.close()
        self.dev = self.make_device(port)
        self.port = port
        self._rx.clear()
        self.armed = self.arm_pending = False
        self.message = "Connected"
        self.on_open()

    def on_open(self):
        pass

    def close(self):
        if self.dev is not None:
            try:
                self.stop("Disconnected")
            except OSError:
                pass
            try:
                self.dev.close()
            except OSError:
                pass
        self.dev = None
        self.port = None
        self.armed = self.arm_pending = False
        self.message = "Not connected"

    def write(self, data):
        if self.dev is not None:
            self.dev.write(data)

    def note(self, text):
        self.log.append((time.time(), text))
        del self.log[:-200]

    # ---- incoming lines
    def poll(self, now):
        if self.dev is None:
            return
        chunk = self.dev.read()
        if chunk:
            self._rx.extend(chunk)
            if len(self._rx) > 16384:
                self._rx.clear()
                self.stop("Controller output overflow")
                return
        for _ in range(64):
            if b"\n" not in self._rx:
                break
            line, _, rest = self._rx.partition(b"\n")
            self._rx = bytearray(rest)
            text = line.decode("ascii", errors="replace").strip()
            if text:
                self.on_line(text)
        self.on_poll(now)

    def on_line(self, text):
        if not text.startswith("STATUS,"):
            self.note(text)

    def on_poll(self, now):
        pass

    # ---- motion
    def can_arm(self):
        """Return None if arming is allowed, else a reason."""
        return None if self.connected else "Connect the rig first."

    def arm(self):
        reason = self.can_arm()
        if reason:
            raise ValueError(reason)
        self.armed = True

    def stop(self, reason="Stopped"):
        self.armed = self.arm_pending = False
        self.message = reason

    def due(self, now):
        if now < self._next_send:
            return False
        period = 1.0 / max(10, min(500, float(self.rate_hz)))
        self._next_send = max(self._next_send + period, now - period)
        return True

    def send(self, pose):
        raise NotImplementedError

    def settled(self, pose):
        """True once the hardware has reached the commanded pose (used before a normal stop)."""
        return True

    def settle_timeout(self):
        return 3.0

    def preview(self, pose):
        """Device-side view of a pose for the UI (actuator lengths, lanes...)."""
        return {}

    def status(self):
        return {"kind": self.kind, "title": self.title, "connected": self.connected, "port": self.port,
                "armed": self.armed, "arm_pending": self.arm_pending, "message": self.message,
                "axes": list(self.axes), "rate_hz": self.rate_hz, "log": [t for _, t in self.log[-12:]]}
