"""6DOF rotary Stewart rig on the stock open-source 6DOF controller firmware (Controller.ino, SimTools-style output).

The controller reads ASCII lines `v0,v1,v2,v3,v4,v5X` (X ends the line). Each value is 0..4094 and
the firmware maps it with mapfloat(): lanes 0-1 -> +-8, lane 2 -> +-7 (heave), lanes 3-5 -> +-30 deg.
Its own inverse kinematics turn that into arm angles. Vektor:
  * always sends exactly six values (the stock parser has no bounds check on extra fields),
  * lets you choose how much of each firmware range a full-scale pose uses,
  * keeps lane order and inversion configurable, defaulting to the firmware's x,y,z,Ry,Rx,Rz.
There is no handshake or watchdog in the stock firmware: on STOP Vektor stops sending, and the
controller holds its last position. Use the rig's E-stop for emergencies.
"""
from .base import Rig

LANE_MAX = 4094
FIRMWARE_RANGE = {"surge": 8.0, "sway": 8.0, "heave": 7.0, "pitch": 30.0, "roll": 30.0, "yaw": 30.0}
DEFAULT_ORDER = ["surge", "sway", "heave", "pitch", "roll", "yaw"]
DEFAULT_USE = {"surge": 6.0, "sway": 6.0, "heave": 5.0, "pitch": 12.0, "roll": 12.0, "yaw": 10.0}


def lane_value(v):
    v = max(-1.0, min(1.0, v))
    return int(round((v + 1.0) * LANE_MAX / 2.0))


def lane_to_unit(raw, axis):
    """What the stock firmware computes from a lane value (mapfloat), in its units."""
    r = FIRMWARE_RANGE[axis]
    return (raw - 0) * (2 * r) / LANE_MAX - r


class Knauf6Rig(Rig):
    kind = "knauf6"
    title = "6DOF hexapod"
    axes = ("surge", "sway", "heave", "pitch", "roll", "yaw")

    def __init__(self, settings):
        super().__init__(settings)
        cfg = settings.get("knauf6") or {}
        order = cfg.get("order") or DEFAULT_ORDER
        if sorted(order) != sorted(DEFAULT_ORDER):
            order = DEFAULT_ORDER
        self.order = list(order)
        self.use = {a: float(cfg.get("use", {}).get(a, DEFAULT_USE[a])) for a in DEFAULT_ORDER}
        for a in self.use:
            self.use[a] = max(0.0, min(FIRMWARE_RANGE[a], self.use[a]))
        self.invert = {a: bool(cfg.get("invert", {}).get(a, False)) for a in DEFAULT_ORDER}
        self.rate_hz = max(20, min(250, int(cfg.get("rate_hz", 100))))
        self.last_line = b""

    def simulator(self):
        return Knauf6Sim()

    def on_open(self):
        self.message = "Simulator (no hardware)" if self.port == "SIM" else "Port open. The stock 6DOF firmware doesn't answer, so check the rig moves with Test motion."

    def lanes(self, pose):
        out = []
        for axis in self.order:
            v = float(pose.get(axis, 0.0))
            if self.invert[axis]:
                v = -v
            share = self.use[axis] / FIRMWARE_RANGE[axis]
            out.append(lane_value(max(-1.0, min(1.0, v)) * share))
        return out

    def encode(self, pose):
        return (",".join(str(x) for x in self.lanes(pose)) + "X").encode("ascii")

    def arm(self):
        reason = self.can_arm()
        if reason:
            raise ValueError(reason)
        self.armed = True
        self.message = "Streaming"

    def stop(self, reason="Stopped"):
        super().stop(reason)

    def send(self, pose):
        if not self.armed or self.dev is None:
            return
        self.last_line = self.encode(pose)
        self.write(self.last_line)

    def preview(self, pose):
        lanes = self.lanes(pose)
        device = {axis: round(lane_to_unit(raw, axis), 3) for axis, raw in zip(self.order, lanes)}
        return {"lanes": lanes, "order": self.order, "device": device}

    def status(self):
        d = super().status()
        d.update({"order": self.order, "use": self.use, "invert": self.invert,
                  "firmware_range": FIRMWARE_RANGE, "last_line": self.last_line.decode("ascii", "replace")})
        return d


class Knauf6Sim:
    """Stand-in for the controller: parses exactly like Controller.ino's processIncomingByte."""

    def __init__(self):
        self.buf = bytearray()
        self.values = None
        self.count = 0
        self.bad = 0

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("ascii")
        for b in data:
            if b == ord("X"):
                fields = self.buf.decode("ascii", "replace").split(",")
                self.buf.clear()
                try:
                    vals = [float(x) for x in fields]
                except ValueError:
                    self.bad += 1
                    continue
                if len(vals) != 6:
                    self.bad += 1
                    continue
                self.values = [lane_to_unit(v, a) for v, a in zip(vals, DEFAULT_ORDER)]
                self.count += 1
            elif b != ord("\r"):
                if len(self.buf) < 63:
                    self.buf.append(b)

    def read(self):
        return b""

    def close(self):
        pass
