"""Motion cueing: telemetry sample -> normalized platform pose.

Output pose values are -1..1 per axis (share of the rig's range). Rig adapters scale them.
  pitch   + = front up        roll + = right side up      heave + = up
  surge   + = forward         sway + = right              yaw   + = turn right

Per axis, the result is a weighted sum of named components:
  sustained  slow tilt from held acceleration (tilt coordination: gravity stands in for g-force)
  onset      high-passed change in acceleration (the kick you feel at turn-in or on the brakes)
  terrain    the vehicle's own attitude (road camber, crests, aircraft bank)
  bumps      high-passed vertical acceleration (heave)
  road       suspension texture (heave)
"""
import math
from .filters import LowPass, HighPass, RateLimit, deadband, response, soft_limit
from .telemetry import AXES, clamp

# Reference magnitudes that produce full output at strength 100 %.
REF_ACCEL_G = 1.0      # sustained / onset
REF_ANGLE_DEG = 15.0   # terrain pitch/roll
REF_BANK_DEG = 60.0    # aircraft bank
REF_BUMP_G = 1.0
REF_YAW_DPS = 90.0
TILT_RATE = 1.2        # sustained tilt may change at most this share of range per second


def smoothing_hz(s):
    """0 -> 15 Hz (raw), 0.5 -> 4.2 Hz, 1 -> 0.6 Hz (very soft)."""
    s = clamp(s, 0.0, 1.0)
    return 0.6 + 14.4 * (1.0 - s) ** 2


def washout_hz(w):
    """0 -> 0.05 Hz (lingers), 0.3 -> 0.23 Hz, 1 -> 2 Hz (snaps back)."""
    w = clamp(w, 0.0, 1.0)
    return 0.05 + 1.95 * w * w


class _AxisState:
    __slots__ = ("lp_sustain", "rate", "hp_onset", "lp_onset", "lp_terrain", "hp_bump", "lp_out", "hp_trans")

    def __init__(self):
        self.lp_sustain = LowPass()
        self.rate = RateLimit()
        self.hp_onset = HighPass()
        self.lp_onset = LowPass()
        self.lp_terrain = LowPass()
        self.hp_bump = HighPass()
        self.lp_out = LowPass()
        self.hp_trans = HighPass()


class Cue:
    def __init__(self):
        self.state = {a: _AxisState() for a in AXES}
        self.last_inputs = {}
        self.last_raw = {a: 0.0 for a in AXES}

    def reset(self):
        self.__init__()

    def update(self, sample, profile, dt):
        dt = clamp(dt, 0.001, 0.1)
        flight = sample.kind == "aircraft"
        ins = {
            "surge": sample.surge_g / REF_ACCEL_G,
            "sway": sample.sway_g / REF_ACCEL_G,
            "heave": sample.heave_g / REF_BUMP_G,
            "pitch_att": sample.pitch_deg / (REF_ANGLE_DEG * (2.0 if flight else 1.0)),
            "roll_att": sample.roll_deg / (REF_BANK_DEG if flight else REF_ANGLE_DEG),
            "yaw": sample.yaw_rate / REF_YAW_DPS,
            "road": sample.road,
        }
        self.last_inputs = ins
        overall = profile.get("overall", 1.0)
        axes = profile["axes"]
        pose = {}
        for axis in AXES:
            cfg = axes[axis]
            st = self.state[axis]
            if not cfg.get("enabled", True):
                pose[axis] = st.lp_out(0.0, 2.0, dt)
                self.last_raw[axis] = 0.0
                continue
            v = 0.0
            if axis in ("pitch", "roll"):
                accel = ins["surge"] if axis == "pitch" else ins["sway"]
                attitude = ins["pitch_att"] if axis == "pitch" else ins["roll_att"]
                # Braking (surge < 0) tips the front down; cornering left (sway < 0) drops the right side
                # so gravity pushes you to the outside of the corner, as the g-force would.
                sustained = st.lp_sustain(accel, 1.5, dt)
                sustained = st.rate(cfg["sustained"] * sustained, TILT_RATE, dt)
                onset = st.lp_onset(st.hp_onset(accel, 0.8, dt), 6.0, dt)
                terrain = st.lp_terrain(attitude, 2.0, dt)
                v = sustained + cfg["onset"] * onset + cfg["terrain"] * terrain
            elif axis == "heave":
                bump = st.hp_bump(ins["heave"], washout_hz(cfg["washout"]), dt)
                texture = st.hp_trans(ins["road"], 1.5, dt)   # only the fast part of suspension movement
                v = cfg["bumps"] * bump + cfg["road"] * 0.5 * texture
            elif axis in ("surge", "sway"):
                v = cfg["onset"] * st.hp_trans(ins[axis], washout_hz(cfg["washout"]), dt)
            elif axis == "yaw":
                v = cfg["onset"] * st.hp_trans(ins["yaw"], washout_hz(cfg["washout"]), dt)
            v *= cfg["gain"] * overall
            v = response(clamp(v, -1.5, 1.5), cfg["response"])
            v = deadband(v, cfg["deadband"])
            v = soft_limit(v) * cfg["limit"]
            if cfg.get("invert"):
                v = -v
            self.last_raw[axis] = v
            pose[axis] = st.lp_out(v, smoothing_hz(cfg["smoothing"]), dt)
        return pose


def zero_pose():
    return {a: 0.0 for a in AXES}


def blend_pose(pose, k):
    return {a: pose.get(a, 0.0) * k for a in AXES}


def pose_finite(pose):
    return all(isinstance(pose.get(a), float) and math.isfinite(pose[a]) for a in AXES)
