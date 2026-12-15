"""SFX4 4DOF rig (four linear actuators, SFX4 Motion firmware 1.0.x).

The controller does the safety-critical work (limits, watchdog, stroke scaling). Vektor sends
@seq,heave_mm,roll_deg,pitch_deg*CRC frames at 50 Hz while armed and polls !STATUS at 4 Hz.
The firmware stops itself if frames stop for 250 ms, so the engine keeps streaming (a neutral
pose when the game pauses) for as long as the rig is armed.
"""
import time
from dataclasses import asdict, fields

from .base import Rig
from .sfx4_protocol import Config, corners, frame
from .sfx4_sim import Simulator


def config_from(d):
    names = {f.name for f in fields(Config)}
    c = Config(**{k: v for k, v in (d or {}).items() if k in names})
    c.invert = int(c.invert)
    c.calibrated = bool(c.calibrated)
    return c


class SFX4Rig(Rig):
    kind = "sfx4"
    title = "SFX4 4DOF"
    axes = ("heave", "pitch", "roll")
    rate_hz = 50

    def __init__(self, settings):
        super().__init__(settings)
        self.config = config_from(settings.get("sfx4_config"))
        self.seq = 0
        self.dev_status = None
        self.firmware = ""
        self.configured = False
        self.referenced = False
        self._status_t = 0.0

    def simulator(self):
        return Simulator()

    def on_open(self):
        self.firmware = ""
        self.dev_status = None
        self.configured = self.referenced = False
        self.no_reply = False
        self._opened = time.monotonic()
        self._hello_t = self._opened
        self.message = "Waiting for the controller..."
        self.write("!STOP\n!HELLO\n!LEGACY,0\n!STATUS\n")

    # ---- calibration
    def apply_config(self, values):
        c = config_from(values)
        c.validate()
        self.stop("Applying calibration")
        self.config = c
        self.configured = False
        self.write(c.command())
        return asdict(c)

    def reference(self, height_mm):
        h = float(height_mm)
        if not self.config.margin <= h <= self.config.travel - self.config.margin:
            raise ValueError(f"Reference height must be between {self.config.margin:g} and "
                             f"{self.config.travel - self.config.margin:g} mm.")
        self.stop("Referencing")
        self.write(f"!REF,{h:.5f}\n")

    # ---- device lines
    def on_line(self, text):
        super().on_line(text)
        if text == "OK,ARM" and self.arm_pending:
            self.armed, self.arm_pending = True, False
            self.message = "Armed"
        elif text == "OK,CFG":
            self.configured = True
            self.referenced = False
            self.message = "Calibration saved on the controller. Reference next."
        elif text == "OK,REF":
            self.referenced = True
            self.message = "Referenced"
        elif text.startswith("SFX4,"):
            first = not self.firmware
            self.firmware = text
            self.message = "Connected" + (" (simulator, no hardware)" if self.port == "SIM" else "")
            if first and self.config.calibrated and not self.configured:
                # S-18 follow-up (approved 2026-12-14): the controller may hold another rig's calibration, so this
                # rig's saved, measured calibration is sent on every connect. It only counts once the controller
                # answers OK,CFG; nothing moves, and the actuators are referenced again afterwards as usual.
                self.write(self.config.command())
                self.message = "Connected. Sending this rig's calibration..."
        elif text.startswith("ERR,"):
            self.last_error = text[4:]
            if "above 4000 Hz" in text:                          # SFX4 firmware 1.0.1 or older
                self.message = ("This controller's firmware allows 4000 pulses/s, below this calibration's "
                                f"{self.config.max_velocity * self.config.pulses_per_mm:.0f}. Flash SFX4 firmware 1.0.2 "
                                "(firmware/SFX4 in Vektor's source) or lower Max speed.")
            if self.armed or self.arm_pending:
                self.armed = self.arm_pending = False
                self.message = "Controller refused: " + text[4:]
        elif text.startswith("STATUS,"):
            s = text.split(",", 11)
            if len(s) == 12:
                self.dev_status = {
                    "hardware": s[1] == "1", "armed": s[2] == "1", "referenced": s[3] == "1",
                    "calibrated": s[4] == "1", "io_ok": s[5] == "1", "rejected": int(s[6]) if s[6].isdigit() else 0,
                    "positions": [float(x) for x in s[7:11]], "reason": s[11]}
                self.referenced = self.dev_status["referenced"]
                # S-18: the controller's stored calibration may belong to another rig profile. Only a calibration
                # this host sent on this connection counts (OK,CFG); the device flag alone doesn't.
                if self.armed and not self.dev_status["armed"]:
                    self.armed = False
                    self.message = "Controller stopped: " + s[11]

    def on_poll(self, now):
        if not self.firmware:
            # the ESP32 may still be booting after the port opened: ask again, give up after 4 s
            t = time.monotonic()
            if t - self._opened > 4.0:
                self.no_reply = True
                return
            if t - self._hello_t > 0.7:
                self._hello_t = t
                self.write("!HELLO\n!LEGACY,0\n")
        if now - self._status_t >= 0.25:
            self._status_t = now
            self.write("!STATUS\n")

    # ---- motion
    def can_arm(self):
        if not self.connected:
            return "Connect the rig first."
        if not self.configured or not self.config.calibrated:
            return "Apply a measured calibration first (Rig page)."
        if not self.referenced:
            return "Reference the actuators first (Rig page)."
        return None

    def arm(self):
        reason = self.can_arm()
        if reason:
            raise ValueError(reason)
        self.write("!ARM\n")
        self.arm_pending = True
        self.message = "Arming..."

    def stop(self, reason="Stopped"):
        if self.dev is not None:
            self.write("!STOP\n")
        super().stop(reason)

    def device_pose(self, pose):
        c = self.config

        def ax(name, limit):
            v = max(-1.0, min(1.0, float(pose.get(name, 0.0))))
            return v * limit * 0.99999

        return ax("heave", c.heave), ax("roll", c.roll), ax("pitch", c.pitch)

    def send(self, pose):
        if not (self.armed or self.arm_pending) or self.dev is None:
            return
        self.write(frame(self.seq, self.device_pose(pose)))
        self.seq = (self.seq + 1) & 0xFFFFFFFF

    def settled(self, pose):
        if not self.dev_status:
            return False
        try:
            want, _ = corners(self.config, *self.device_pose(pose))
        except ValueError:
            return True
        return all(abs(a - b) < 0.3 for a, b in zip(want, self.dev_status["positions"]))

    def settle_timeout(self):
        v = max(1.0, float(self.config.max_velocity))
        return min(15.0, self.config.travel / 2 / v + 1.0)

    def preview(self, pose):
        h, r, p = self.device_pose(pose)
        try:
            pos, scale = corners(self.config, h, r, p)
        except ValueError:
            return {}
        return {"actuators": [round(x, 2) for x in pos], "scale": round(scale, 3),
                "travel": self.config.travel, "units": "mm",
                "device": {"heave_mm": round(h, 2), "roll_deg": round(r, 3), "pitch_deg": round(p, 3)}}

    def status(self):
        d = super().status()
        d.update({"firmware": self.firmware, "configured": self.configured, "referenced": self.referenced,
                  "device": self.dev_status, "config": asdict(self.config), "last_error": self.last_error})
        return d
