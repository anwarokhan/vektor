"""Output safety stage between cueing and the rig.

States
  off       disarmed; nothing is streamed (SFX4 is told !STOP)
  arming    waiting for the controller to confirm !ARM
  live      following the game, scaled by the ramp (0 -> 1 over ramp_s)
  parked    data is stale or the game is paused: ramping to neutral and holding it, still streaming
  ending    a normal disarm: ramp to neutral, then stop

Always applied: master intensity, NaN guard, a hard -1..1 clamp and an output speed limit
so a profile change or a glitchy packet can't slam the rig.
"""
import math

from .telemetry import AXES


class Safety:
    def __init__(self):
        self.state = "off"
        self.k = 0.0                 # ramp factor
        self.out = {a: 0.0 for a in AXES}
        self.stale_since = None
        self.reason = ""
        self.last_target = {a: 0.0 for a in AXES}

    def arm_started(self):
        self.state = "arming"
        self.k = 0.0
        self.reason = ""

    def armed(self, now):
        self.state = "live"
        self.k = 0.0
        self.stale_since = None

    def begin_disarm(self):
        if self.state in ("live", "parked", "arming"):
            self.state = "ending"

    def off(self, reason=""):
        self.state = "off"
        self.k = 0.0
        self.out = {a: 0.0 for a in AXES}
        self.reason = reason

    def step(self, pose, fresh, now, dt, s):
        """pose: cue output or None. s: settings snapshot. Returns (pose_out, action) where
        action is None, 'stop' (ramp-out finished) or 'disarm' (parked too long)."""
        action = None
        ramp_s = max(0.2, float(s.get("ramp_s", 1.5)))
        intensity = max(0.0, min(1.0, float(s.get("intensity", 0.6))))
        target = pose if (fresh and pose is not None) else None
        if target is not None and not all(math.isfinite(target.get(a, 0.0)) for a in AXES):
            target = None
            self.reason = "Bad numbers from cueing were ignored"

        if self.state == "live" and target is None:
            if self.stale_since is None:
                self.stale_since = now
            if now - self.stale_since >= float(s.get("park_after_s", 0.35)):
                self.state = "parked"
        elif self.state == "parked":
            if target is not None:
                self.state = "live"
                self.stale_since = None
            elif now - (self.stale_since or now) >= float(s.get("auto_disarm_s", 120.0)):
                action = "disarm"
        elif target is not None:
            self.stale_since = None

        if self.state == "live":
            self.k = min(1.0, self.k + dt / ramp_s)
        else:
            self.k = max(0.0, self.k - dt / ramp_s)
        if self.state == "ending" and self.k <= 0.0 and all(abs(v) < 1e-3 for v in self.out.values()):
            action = "stop"

        if target is not None:
            self.last_target = dict(target)
        want = {}
        for a in AXES:
            if self.state == "live":
                base = (target or self.last_target).get(a, 0.0)   # brief dropout: hold the last pose
                want[a] = max(-1.0, min(1.0, base * intensity * self.k))
            else:
                want[a] = 0.0

        max_step = max(0.05, float(s.get("max_speed", 3.0))) * dt
        for a in AXES:
            d = want[a] - self.out[a]
            if self.state in ("parked", "ending"):
                # ramp toward neutral no faster than the ramp time allows
                d = max(-dt / ramp_s, min(dt / ramp_s, d))
            d = max(-max_step, min(max_step, d))
            self.out[a] = max(-1.0, min(1.0, self.out[a] + d))
        return dict(self.out), action
