"""The one telemetry format every game reader produces.

Conventions (vehicle frame, as felt in the seat):
  surge_g   + = vehicle accelerating forward        (g)
  sway_g    + = vehicle accelerating to its right   (g)
  heave_g   + = vehicle accelerating upward          (g, gravity removed where the game allows)
  pitch_deg + = nose up                              (degrees)
  roll_deg  + = right side up                        (degrees)
  yaw_rate  + = turning right                        (degrees/second)
Each reader converts its game's axes to these, so cueing never needs to know the game.
"""
from dataclasses import dataclass, asdict, field
import math

G = 9.80665

AXES = ("surge", "sway", "heave", "pitch", "roll", "yaw")


@dataclass
class Sample:
    game: str = ""
    t: float = 0.0
    surge_g: float = 0.0
    sway_g: float = 0.0
    heave_g: float = 0.0
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    yaw_rate: float = 0.0
    speed: float = 0.0          # m/s
    road: float = 0.0           # road texture, roughly -1..1 (suspension velocity)
    paused: bool = False
    kind: str = "car"           # "car" or "aircraft"
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 5)
        return d

    @classmethod
    def from_dict(cls, d):
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


def finite(*values):
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def norm(v):
    return math.sqrt(dot(v, v))


def asin_deg(x):
    return math.degrees(math.asin(clamp(x, -1.0, 1.0)))


def wrap_deg(a):
    """Wrap an angle difference into -180..180."""
    return (a + 180.0) % 360.0 - 180.0
