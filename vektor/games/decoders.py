"""Pure decoders: raw game bytes -> Sample. No sockets or Windows calls here, so every
decoder is unit-tested with packets built from the published layouts.

Sign conventions that still need confirming in each live game are marked VERIFY; every
axis also has an Invert switch in its tuning profile.
"""
import math
import struct
from ..core.telemetry import Sample, G, finite, asin_deg, dot, norm, wrap_deg

# ------------------------------------------------------------------ Assetto Corsa / ACC
# SPageFilePhysics (identical prefix in AC and ACC): packetId@0, accG[3]@44 (x lateral, y vertical,
# z longitudinal), suspensionTravel[4]@184, heading/pitch/roll@208, localAngularVel[3]@296.
# SPageFileGraphic: packetId@0, status@4 (0 off, 1 replay, 2 live, 3 pause).
AC_PHYSICS_SIZE = 308
AC_GRAPHICS_SIZE = 8
AC_GRAPHICS_READ = 264      # up to the player's car position (normalizedCarPosition at 248, carCoordinates at 252)


def decode_ac(physics, graphics, prev_susp=None, dt=0.0, game="ac"):
    if len(physics) < AC_PHYSICS_SIZE or len(graphics) < AC_GRAPHICS_SIZE:
        raise ValueError("short Assetto Corsa page")
    _, status = struct.unpack_from("<ii", graphics, 0)
    pid = struct.unpack_from("<i", physics, 0)[0]
    lat, vert, lon = struct.unpack_from("<3f", physics, 44)
    susp = struct.unpack_from("<4f", physics, 184)
    _, pitch, roll = struct.unpack_from("<3f", physics, 208)
    ang = struct.unpack_from("<3f", physics, 296)
    speed_kmh = struct.unpack_from("<f", physics, 28)[0]
    if not finite(lat, vert, lon, pitch, roll, *ang, *susp, speed_kmh):
        raise ValueError("non-finite Assetto Corsa data")
    road = 0.0
    if prev_susp is not None and dt > 0:
        road = sum((a - b) for a, b in zip(susp, prev_susp)) / 4.0 / dt * 4.0  # m/s -> ~1 at 0.25 m/s
    # AC's accG[0] is positive when the car is pushed to its LEFT (it was checked on a real AC lap on 14 Dec
    # 2026: with the raw value the rig leaned into corners), so it is negated to Vektor's "+ = to its right".
    s = Sample(game=game, surge_g=lon, sway_g=-lat, heave_g=vert,
               pitch_deg=math.degrees(pitch), roll_deg=math.degrees(roll),
               yaw_rate=math.degrees(ang[1]), speed=speed_kmh / 3.6,
               road=max(-1.5, min(1.5, road)), paused=(status != 2))
    if len(graphics) >= AC_GRAPHICS_READ:
        # where the car is on track: also written while a replay plays, when the physics page stands still
        rmult, npos, x, y, z = struct.unpack_from("<5f", graphics, 244)
        if finite(rmult, npos, x, y, z):
            s.extra = {"status": status, "track_pos": round(npos, 5), "pos": [round(x, 3), round(y, 3), round(z, 3)],
                       "replay_speed": round(rmult, 3)}
    return pid, susp, s


# ------------------------------------------------------------------ DiRT Rally 2.0
# Codemasters legacy "extradata=3": 66 little-endian floats, 264 bytes.
DIRT_SIZE = 264


def decode_dirt(data):
    if len(data) != DIRT_SIZE:
        raise ValueError("DiRT Rally 2.0 needs the 264-byte extradata=3 packet")
    v = struct.unpack("<66f", data)
    used = [v[i] for i in (0, 7, 9, 11, 12, 13, 14, 15, 16, 34, 35)] + list(v[21:25])
    if not finite(*used):
        raise ValueError("non-finite DiRT packet")
    right, fwd = v[11:14], v[14:17]
    if not (0.5 < norm(right) < 1.5 and 0.5 < norm(fwd) < 1.5):
        raise ValueError("invalid DiRT orientation vectors")
    if max(abs(v[34]), abs(v[35])) > 100:
        raise ValueError("implausible DiRT acceleration")
    return {
        "time": v[0], "speed": v[7], "vy": v[9],
        "lat_g": v[34], "lon_g": v[35],          # VERIFY signs in game
        "roll": asin_deg(right[1] / norm(right)),
        "pitch": asin_deg(fwd[1] / norm(fwd)),
        "heading": math.degrees(math.atan2(fwd[0], fwd[2])),
        # VERIFY units in game: treat obviously large values as mm/s
        "susp_vel": tuple(x / 1000.0 for x in v[21:25]) if max(abs(x) for x in v[21:25]) > 5 else v[21:25],
    }


class DirtTracker:
    """Turns successive DiRT packets into Samples (vertical g and yaw rate come from differences)."""

    def __init__(self):
        self.prev = None

    def feed(self, d):
        prev, self.prev = self.prev, d
        heave = yaw = 0.0
        if prev is not None:
            dt = d["time"] - prev["time"]
            if dt == 0:
                return None              # repeated game time: paused or duplicate
            if 0.004 <= dt <= 0.25:
                heave = max(-5.0, min(5.0, (d["vy"] - prev["vy"]) / dt / G))
                yaw = wrap_deg(d["heading"] - prev["heading"]) / dt
        road = sum(d["susp_vel"]) / 4.0 / 0.25
        return Sample(game="dirt2", surge_g=d["lon_g"], sway_g=d["lat_g"], heave_g=heave,
                      pitch_deg=d["pitch"], roll_deg=d["roll"], yaw_rate=max(-400, min(400, yaw)),
                      speed=d["speed"], road=max(-1.5, min(1.5, road)))


# ------------------------------------------------------------------ F1 25 (and 2026 Season Pack)
# PacketHeader is 29 bytes; motion packet (id 0) is header + 22 x CarMotionData (60 bytes) = 1349.
F1_HEADER = struct.Struct("<HBBBBBQfIIBB")
F1_CAR = struct.Struct("<6f6h6f")
F1_MOTION_SIZE = 1349


def decode_f1_motion(data):
    if len(data) != F1_MOTION_SIZE:
        raise ValueError("not an F1 motion packet")
    (fmt, year, _maj, _min, _pver, pid, _uid, session_time, frame, _overall, player, _second) = \
        F1_HEADER.unpack_from(data, 0)
    if pid != 0 or fmt < 2023 or player > 21:
        raise ValueError("not an F1 motion packet")
    f = F1_CAR.unpack_from(data, 29 + player * F1_CAR.size)
    vel = f[3:6]
    fwd = tuple(x / 32767.0 for x in f[6:9])
    g_lat, g_lon, g_vert, yaw, pitch, roll = f[12:18]
    if not finite(*vel, g_lat, g_lon, g_vert, yaw, pitch, roll):
        raise ValueError("non-finite F1 data")
    return {"time": session_time, "frame": frame, "format": fmt, "year": year,
            "speed": norm(vel), "lat_g": g_lat, "lon_g": g_lon, "vert_g": g_vert,
            "yaw": math.degrees(yaw), "pitch": math.degrees(pitch), "roll": math.degrees(roll), "fwd": fwd}


class F1Tracker:
    def __init__(self):
        self.prev = None

    def feed(self, d):
        prev, self.prev = self.prev, d
        if prev is not None and d["frame"] == prev["frame"]:
            return None
        yaw = 0.0
        if prev is not None:
            dt = d["time"] - prev["time"]
            if 0.004 <= dt <= 0.25:
                yaw = wrap_deg(d["yaw"] - prev["yaw"]) / dt
        return Sample(game="f1", surge_g=d["lon_g"], sway_g=d["lat_g"], heave_g=d["vert_g"],  # VERIFY signs
                      pitch_deg=d["pitch"], roll_deg=d["roll"], yaw_rate=max(-400, min(400, yaw)),
                      speed=d["speed"])


# ------------------------------------------------------------------ EA SPORTS WRC
# WRC sends packets laid out by a JSON "structure" we write ourselves (wrc_setup.py).
WRC_CHANNELS = [
    "vehicle_speed",
    "vehicle_velocity_x", "vehicle_velocity_y", "vehicle_velocity_z",
    "vehicle_acceleration_x", "vehicle_acceleration_y", "vehicle_acceleration_z",
    "vehicle_left_direction_x", "vehicle_left_direction_y", "vehicle_left_direction_z",
    "vehicle_forward_direction_x", "vehicle_forward_direction_y", "vehicle_forward_direction_z",
    "vehicle_up_direction_x", "vehicle_up_direction_y", "vehicle_up_direction_z",
    "vehicle_hub_velocity_bl", "vehicle_hub_velocity_br", "vehicle_hub_velocity_fl", "vehicle_hub_velocity_fr",
]
WRC_TYPES = {"float32": "f", "float64": "d", "uint8": "B", "int8": "b", "boolean": "B", "bool": "B",
             "uint16": "H", "int16": "h", "uint32": "I", "int32": "i", "uint64": "Q", "int64": "q"}


def wrc_format(types):
    return "<" + "".join(WRC_TYPES.get(t, "f") for t in types)


def decode_wrc(data, fmt):
    st = struct.Struct(fmt)
    if len(data) != st.size:
        raise ValueError("WRC packet size does not match the Vektor structure")
    v = dict(zip(WRC_CHANNELS, st.unpack(data)))
    acc = (v["vehicle_acceleration_x"], v["vehicle_acceleration_y"], v["vehicle_acceleration_z"])
    left = (v["vehicle_left_direction_x"], v["vehicle_left_direction_y"], v["vehicle_left_direction_z"])
    fwd = (v["vehicle_forward_direction_x"], v["vehicle_forward_direction_y"], v["vehicle_forward_direction_z"])
    up = (v["vehicle_up_direction_x"], v["vehicle_up_direction_y"], v["vehicle_up_direction_z"])
    if not finite(*acc, *left, *fwd, *up) or not (0.5 < norm(fwd) < 1.5 and 0.5 < norm(left) < 1.5):
        raise ValueError("invalid WRC vectors")
    hubs = [v["vehicle_hub_velocity_" + w] for w in ("bl", "br", "fl", "fr")]
    # World acceleration -> car frame (VERIFY whether WRC's acceleration is world or local in game).
    return {"speed": v["vehicle_speed"],
            "surge_g": dot(acc, fwd) / G, "sway_g": -dot(acc, left) / G, "heave_g": dot(acc, up) / G,
            "pitch": asin_deg(fwd[1] / norm(fwd)), "roll": -asin_deg(left[1] / norm(left)),
            "heading": math.degrees(math.atan2(fwd[0], fwd[2])), "hubs": hubs,
            "sig": tuple(round(x, 6) for x in acc + fwd + (v["vehicle_speed"], v["vehicle_velocity_x"],
                                                          v["vehicle_velocity_y"], v["vehicle_velocity_z"]))}


class WrcTracker:
    def __init__(self):
        self.prev = None
        self.prev_t = None
        self.frozen = 0

    def feed(self, d, now):
        prev, self.prev = self.prev, d
        prev_t, self.prev_t = self.prev_t, now
        if prev is not None and d["sig"] == prev["sig"]:
            self.frozen += 1             # game paused: values stop changing
            if self.frozen >= 6:
                return Sample(game="wrc", paused=True)
            return None
        self.frozen = 0
        yaw = 0.0
        if prev is not None and prev_t is not None and 0.004 <= now - prev_t <= 0.25:
            yaw = wrap_deg(d["heading"] - prev["heading"]) / (now - prev_t)
        road = sum(d["hubs"]) / 4.0 / 0.25
        return Sample(game="wrc", surge_g=d["surge_g"], sway_g=d["sway_g"], heave_g=d["heave_g"],
                      pitch_deg=d["pitch"], roll_deg=d["roll"], yaw_rate=max(-400, min(400, yaw)),
                      speed=d["speed"], road=max(-1.5, min(1.5, road)))


# ------------------------------------------------------------------ Ace Combat (controller-driven)

class VirtualAircraft:
    """Ace Combat publishes no telemetry, so motion follows your stick and throttle.

    A light model turns inputs into what a pilot would feel: bank follows roll input,
    pulling back raises the nose and loads you into the seat, throttle pushes you back.
    """

    def __init__(self):
        self.bank = 0.0
        self.pitch = 0.0
        self.throttle = 0.0

    def step(self, ctl, dt, game="ace7", invert_pitch=False):
        x = ctl.get("x", 0.0)
        y = ctl.get("y", 0.0)
        if invert_pitch:
            y = -y
        pull = -y                                   # stick back = nose up
        thr = ctl.get("throttle", ctl.get("rt", 0.0) - ctl.get("lt", 0.0))
        a = 1.0 - math.exp(-2 * math.pi * 0.8 * dt)
        self.bank += a * (x * 70.0 - self.bank)
        self.pitch += a * (pull * 25.0 - self.pitch)
        dthr = (thr - self.throttle) / dt if dt > 0 else 0.0
        self.throttle = thr
        return Sample(game=game, kind="aircraft", roll_deg=self.bank, pitch_deg=self.pitch,
                      heave_g=max(0.0, pull) * 1.5, surge_g=max(-1.0, min(1.0, dthr * 0.15)) + 0.15 * thr,
                      sway_g=0.0, yaw_rate=ctl.get("rudder", 0.0) * 40.0 + x * 10.0)
