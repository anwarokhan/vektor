"""Small, allocation-free signal filters used by the cueing pipeline."""
import math


def _alpha(hz, dt):
    if hz <= 0:
        return 1.0
    return 1.0 - math.exp(-2.0 * math.pi * hz * dt)


class LowPass:
    """One-pole low-pass. hz <= 0 passes the signal straight through."""
    __slots__ = ("y", "primed")

    def __init__(self):
        self.y = 0.0
        self.primed = False

    def reset(self, value=0.0):
        self.y = value
        self.primed = False

    def __call__(self, x, hz, dt):
        if not self.primed:
            self.y = x
            self.primed = True
            return x
        self.y += _alpha(hz, dt) * (x - self.y)
        return self.y


class HighPass:
    """One-pole high-pass (washout): a held input decays back to zero."""
    __slots__ = ("y", "x_prev", "primed")

    def __init__(self):
        self.reset()

    def reset(self):
        self.y = 0.0
        self.x_prev = 0.0
        self.primed = False

    def __call__(self, x, hz, dt):
        if hz <= 0:
            return x
        if not self.primed:
            self.x_prev = x
            self.primed = True
            return 0.0
        rc = 1.0 / (2.0 * math.pi * hz)
        self.y = rc / (rc + dt) * (self.y + x - self.x_prev)
        self.x_prev = x
        return self.y


class RateLimit:
    __slots__ = ("y",)

    def __init__(self):
        self.y = 0.0

    def reset(self, value=0.0):
        self.y = value

    def __call__(self, x, per_second, dt):
        if per_second <= 0:
            self.y = x
            return x
        step = per_second * dt
        if x > self.y + step:
            self.y += step
        elif x < self.y - step:
            self.y -= step
        else:
            self.y = x
        return self.y


def deadband(x, d):
    if d <= 0:
        return x
    a = abs(x)
    if a <= d:
        return 0.0
    return math.copysign((a - d) / (1.0 - d) if d < 1 else 0.0, x)


def response(x, shape):
    """shape 0 = linear; toward 1 = softer near centre, full at the ends."""
    if shape <= 0:
        return x
    return (1.0 - shape) * x + shape * x * x * x


def soft_limit(x):
    """Smoothly approaches +/-1 instead of clipping hard (tanh knee above 0.7)."""
    a = abs(x)
    if a <= 0.7:
        return x
    return math.copysign(0.7 + 0.3 * math.tanh((a - 0.7) / 0.3), x)
