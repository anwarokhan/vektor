"""The motion engine: one thread that reads telemetry, runs cueing and safety, and drives the rig.

CPU use: when nothing is running the loop wakes 10 times a second; when a game is sending or the
rig is armed it runs at 100 Hz. UDP sockets wake it early through select(), and Windows' 1 ms
timer resolution is only requested while active.
"""
import os
import queue
import select
import threading
import time
import traceback

from .. import __version__
from ..games import sources as S
from ..games import wrc_setup
from ..platform import win32
from ..rigs import SIM_PORT, make_rig
from . import recorder as R
from .cue import Cue, zero_pose
from .flight_recorder import FlightRecorder
from .session_stats import SessionStats
from .profiles import GAMES, PRESETS, ProfileStore, apply_preset, default_profile, validate_profile
from .safety import Safety
from .settings import Settings
from . import envelope as ENV
from . import rigs_config as RC
from .telemetry import AXES

ACTIVE_DT = 0.01
IDLE_DT = 0.1


def asdict_cfg(c):
    from dataclasses import asdict
    return asdict(c)


class Engine:
    def __init__(self, settings=None):
        self.settings = settings or Settings()
        self.home = self.settings.folder
        self.profiles = ProfileStore(os.path.join(self.home, "profiles"))
        self.rec_dir = os.path.join(self.home, "recordings")
        self.rig_profiles = RC.RigProfiles(os.path.join(self.home, "rigs"))
        self.settings.update(sfx4_layout=RC.clean_sfx4_layout(self.settings.get("sfx4_layout")),
                             hex_layout=RC.clean_hex_layout(self.settings.get("hex_layout")))
        if not self.rig_profiles.exists(RC.DEFAULT_NAME):
            self.rig_profiles.save(RC.DEFAULT_NAME, self.settings.snapshot(), {"source": "manual"})
        self._skip_auto_connect = False
        self.events, self._event_seq, self.lock = [], 0, threading.Lock()   # (seq, kind, text) for the UI
        self._load_default_rig()
        self.recorder = R.Recorder(self.rec_dir)
        self.stats = SessionStats(os.path.join(self.home, "sessions"))
        self.flight = FlightRecorder(os.path.join(self.home, "flight"))
        self.sources = S.Sources(self.settings.snapshot())
        self.cue = Cue()
        self.safety = Safety()
        self.rig = make_rig(self.settings.get("rig"), self.settings.snapshot())
        self.actions = queue.Queue()
        self.snapshot = {}
        self.running = False
        self.thread = None
        self.timer = win32.TimerResolution()
        self.game = None
        self.sample = None
        self.pose = zero_pose()
        self.out = zero_pose()
        self.fresh = False
        self.loop_hz = 0.0
        self.cpu = 0.0
        self._profile_game = None
        self._profile = None
        self._cue_game = None
        self._publish_t = 0.0
        self._auto_connect_t = -10.0
        self._replay_profile = None
        self._settle_since = None
        self.last_view = 0.0
        self.envelope, self._env_key = None, None
        self.guard = {"active": False, "kept": 1.0, "why": "", "since": None}
        self._guard_note_t = -1e9

    # ---------- public (any thread)
    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, name="vektor-engine", daemon=True)
        self.thread.start()

    def shutdown(self, timeout=3.0):
        self.do("quit")
        if self.thread:
            self.thread.join(timeout)
        self.flight.flush()

    def do(self, kind, value=None, wait=False, timeout=3.0):
        """Queue an action for the engine thread. With wait=True return its result or raise."""
        box = {} if wait else None
        ev = threading.Event() if wait else None
        self.actions.put((kind, value, box, ev))
        if wait:
            if not ev.wait(timeout):
                raise TimeoutError("Engine did not answer")
            if "error" in box:
                raise ValueError(box["error"])
            return box.get("result")
        return None

    def state(self):
        self.last_view = time.monotonic()
        with self.lock:
            return self.snapshot

    def event(self, kind, text):
        try:
            self.flight.mark(time.monotonic(), kind, text)
        except Exception:  # noqa: BLE001 - the flight recorder never gets in the way
            pass
        with self.lock:
            self._event_seq += 1
            self.events.append((self._event_seq, kind, text))
            del self.events[:-50]

    # ---------- profiles (thread-safe, file backed)
    def profile_for(self, game):
        if game != self._profile_game:
            self._profile_game = game
            self._profile = self.profiles.get(game) if game else None
        return self._profile

    def put_profile(self, game, profile):
        if game not in GAMES:
            raise ValueError("Unknown game")
        p = validate_profile(profile, game)
        self.profiles.put(game, p)
        self._profile_game = None
        return p

    # ---------- engine thread
    def _run(self):
        prev = time.monotonic()
        cpu_prev = time.process_time()
        win_t, win_n = prev, 0
        try:
            while self.running:
                now = time.monotonic()
                dt = min(0.1, max(0.0005, now - prev))
                prev = now
                try:
                    self._tick(now, dt)
                except Exception as e:   # never leave the rig moving after an internal error
                    self._emergency(f"Stopped after an internal error: {e}")
                    try:
                        self.flight.save(time.monotonic(), f"Internal error: {type(e).__name__}")
                    except Exception:  # noqa: BLE001
                        pass
                    traceback.print_exc()
                    time.sleep(0.2)
                win_n += 1
                if now - win_t >= 1.0:
                    c = time.process_time()
                    self.cpu = 100.0 * (c - cpu_prev) / (now - win_t)
                    cpu_prev = c
                    self.loop_hz = win_n / (now - win_t)
                    win_t, win_n = now, 0
                active = self.fresh or self.safety.state != "off" or self.recorder.active
                self.timer.set(active)
                period = ACTIVE_DT if active else IDLE_DT
                wait = period - (time.monotonic() - now)
                if wait > 0:
                    socks = list(self.sources.hub.socks.values())
                    if socks and not active:
                        try:
                            select.select(socks, [], [], wait)
                        except (OSError, ValueError):
                            time.sleep(wait)
                    else:
                        time.sleep(wait)
        finally:
            self._emergency("Vektor closed")
            self.stats.flush(time.monotonic())
            self.recorder.stop()
            self.sources.close()
            self.rig.close()
            self.timer.set(False)

    def _refuse_while_armed(self, what):
        if self.safety.state != "off" or self.rig.armed or self.rig.arm_pending:
            raise ValueError(f"Disarm before {what}.")

    def _load_default_rig(self):
        """Start with the rig marked as default, before anything connects. If it is the other rig type, don't
        connect on start this time: the saved port spoke the other protocol."""
        name = self.settings.get("default_rig") or ""
        if not name or name == self.settings.get("rig_profile"):
            return
        try:
            data = self.rig_profiles.get(name)
            updates = {k: data[k] for k in RC.PROFILE_KEYS if data.get(k) is not None}
            updates["sfx4_layout"] = RC.clean_sfx4_layout(updates.get("sfx4_layout"))
            updates["hex_layout"] = RC.clean_hex_layout(updates.get("hex_layout"))
        except (OSError, ValueError):
            return
        if updates.get("rig") != self.settings.get("rig"):
            self._skip_auto_connect = True
        self.settings.update(rig_profile=name, **updates)
        self.event("ok", f"Started with your default rig, {name}." + (" Connect it on the Rig page." if self._skip_auto_connect else ""))

    def _emergency(self, reason):
        try:
            self.rig.stop(reason)
        except OSError:
            pass
        self.safety.off(reason)
        if reason:
            self.event("warn", reason)

    def _tick(self, now, dt):
        s = self.settings.snapshot()
        for _ in range(32):
            try:
                kind, value, box, ev = self.actions.get_nowait()
            except queue.Empty:
                break
            try:
                result = self._handle(kind, value, now)
                if box is not None:
                    box["result"] = result
            except (ValueError, OSError) as e:
                if box is not None:
                    box["error"] = str(e)
                else:
                    self.event("error", str(e))
            finally:
                if ev is not None:
                    ev.set()
            s = self.settings.snapshot()

        self._maybe_auto_connect(now, s)
        selected = s.get("game", "auto")
        if (selected == "test" and self.sources.test is None) or (selected == "replay" and self.sources.replay is None):
            # a test or replay that isn't running any more (stopped, finished, or Vektor restarted) must not keep
            # Vektor from following the game you're driving
            selected = "auto"
            self.settings.update(game="auto")
        game, sample = self.sources.poll(now, dt, selected)
        if game != self._cue_game:
            self.cue.reset()
            self._cue_game = game
        self.game = game
        self.sample = sample
        self.fresh = sample is not None and not sample.paused
        prof_key = self._replay_profile if (game == "replay" and self._replay_profile in GAMES) else game
        profile = self.profile_for(prof_key) if prof_key else None
        if self.fresh and sample.game == "test" and sample.extra.get("pose"):
            self.pose = dict(sample.extra["pose"])          # test motion drives the axes directly
        elif self.fresh and profile is not None:
            self.pose = self.cue.update(sample, profile, dt)
        if self.recorder.active and sample is not None:
            self.recorder.add(sample, now)

        # rig
        try:
            self.rig.poll(now)
        except OSError as e:
            self._lost_rig(str(e))
        if self.rig.connected and getattr(self.rig, "no_reply", False):
            port = self.rig.port
            self.rig.close()
            self.safety.off("No reply")
            self.event("error", f"Nothing answered on {port}. Check it's the ESP32's port and that it runs the SFX4 firmware.")
        if self.safety.state == "arming":
            if self.rig.armed:
                self.safety.armed(now)
                self.event("ok", "Armed. Motion is fading in.")
            elif not self.rig.arm_pending:
                self.safety.off(self.rig.message)
                self.event("error", self.rig.message or "The controller didn't arm.")
        elif self.safety.state != "off" and not self.rig.armed:
            self.safety.off(self.rig.message)
            self.event("warn", self.rig.message or "Rig stopped")
        target = None
        if self.fresh:
            target = {a: (v if a in self.rig.axes else 0.0) for a, v in self.pose.items()}
        out, action = self.safety.step(target, self.fresh, now, dt, s)
        out = self._guard(out, now)
        self.out = out
        if action == "stop":
            # keep streaming neutral until the actuators have actually arrived (the controller
            # is speed-limited and can lag the command), then stop
            if self._settle_since is None:
                self._settle_since = now
            if self.rig.settled(out) or now - self._settle_since > self.rig.settle_timeout():
                self._settle_since = None
                self.rig.stop("Disarmed")
                self.safety.off("Disarmed")
                self.event("ok", "Disarmed and parked at neutral.")
        elif action == "disarm":
            self._handle("disarm", None, now)
            self.event("warn", "No game data for a while, so the rig was parked and disarmed.")
        if action != "stop":
            self._settle_since = None
        sent = False
        if self.rig.connected and self.rig.due(now):
            try:
                self.rig.send(out)
                sent = True
            except OSError as e:
                self._lost_rig(str(e))
        if self.flight.ok:                       # the last minute, for "why did it do that?" (never stops the loop)
            try:
                feed = self.sources.feeds.get(game) if game else None
                age = (now - feed.t) if (feed is not None and feed.t) else None
                self.flight.add(now, game, self.fresh, age, self.safety.state, self.safety.k,
                                target, out, self.rig.connected, self.rig.armed, sent)
            except Exception:   # noqa: BLE001
                self.flight.ok = False
        # session statistics read what this tick produced, after it was sent; they can't change it or stop the loop
        if self.stats.ok:
            try:
                self.stats.feed(now, dt, game, GAMES.get(game, ("",))[0] if game else "", sample, self.fresh, self.pose,
                                out, self.safety.state, self.rig, s.get("rig_profile", ""))
            except Exception:   # noqa: BLE001
                self.stats.ok = False

        watched = now - self.last_view < 2.0      # nobody looking: publish rarely to save CPU
        if now - self._publish_t >= (1 / 30.0 if watched else 0.5):
            self._publish_t = now
            self._publish(now, s)

    def _guard(self, out, now):
        """Physical envelope guard (envelope.py): keep every joint, crank, stroke and clearance inside its range by
        pulling a pose that would break one back towards neutral, before anything is sent or drawn."""
        key = (self.settings.rev, getattr(self.rig, "kind", ""))
        if key != self._env_key:
            self._env_key = key
            self.envelope = ENV.for_rig(self.settings.snapshot())
        if self.envelope is None:
            return out
        try:
            res, kept, why = ENV.limit(self.envelope, out)
        except (ValueError, ZeroDivisionError, OverflowError):
            return {a: 0.0 for a in out}            # never send a pose the guard couldn't judge
        g = self.guard
        if kept < 0.999:
            if not g["active"]:
                g["since"] = now
                if now - self._guard_note_t > 10.0 and self.safety.state != "off":
                    self._guard_note_t = now
                    self.event("warn", "Motion held back at the rig's physical limits: " + ENV.describe(why))
            g.update(active=True, kept=round(kept, 3), why=ENV.describe(why))
        elif g["active"]:
            g.update(active=False, kept=1.0, why="", since=None)
        return res

    def _lost_rig(self, why):
        self.event("error", f"Lost the rig connection: {why}")
        self.flight.save(time.monotonic(), "Rig connection lost")
        try:
            self.rig.close()
        except OSError:
            pass
        self.rig.dev = None
        self.safety.off("Rig disconnected")

    def _maybe_auto_connect(self, now, s):
        if self.rig.connected or not s.get("auto_connect") or not s.get("port") or self._skip_auto_connect:
            return
        if now - self._auto_connect_t < 5.0:
            return
        self._auto_connect_t = now
        port = s["port"]
        if port != SIM_PORT and port not in win32.serial_ports():
            return
        try:
            self.rig.open(port)
            self.event("ok", f"Connected to {self.rig.title} on {port}.")
        except OSError:
            self.rig.dev = None

    # ---------- actions
    def _handle(self, kind, v, now):
        if kind == "quit":
            self.running = False
            return None
        if kind == "flight_save":
            name = self.flight.save(now, "Saved by you")
            if not name:
                raise ValueError("Nothing recorded yet.")
            return {"name": name}
        if kind == "flight_delete":
            self.flight.delete(v)
            return None
        if kind == "estop":
            was_moving = self.safety.state != "off" or self.rig.connected
            ended = []
            # STOP halts everything: a replay or test signal ends too, so nothing keeps playing on screen
            if self.sources.replay is not None:
                self.sources.replay = None
                ended.append("the replay")
            if self.sources.test is not None:
                self.sources.test = None
                ended.append("the test")
            if ended and self.settings.get("game") in ("replay", "test"):
                self.settings.update(game="auto")
            self._emergency("")
            msg = "STOP pressed. " + ("The rig is stopped" if was_moving else "Nothing was moving: no rig was armed")
            msg += (" and " + " and ".join(ended) + (" has" if len(ended) == 1 else " have") + " ended." if ended else ".")
            self.event("warn", msg)
            self.flight.save(now, "STOP pressed")     # after the message, so the save explains itself
            return {"ended": ended, "was_moving": was_moving}
        if kind == "arm":
            if self.safety.state != "off":
                return None
            env = ENV.for_rig(self.settings.snapshot())
            if env is not None and env.neutral is not None:
                raise ValueError("This rig is outside its own physical limits at neutral: " + ENV.describe(env.neutral) +
                                 " Check the joints and part sizes on the Rig page.")
            self.cue.reset()
            self.rig.arm()
            self.safety.arm_started()
            if self.rig.armed:
                self.safety.armed(now)
            return None
        if kind == "disarm":
            if self.safety.state in ("live", "parked", "arming"):
                self.safety.begin_disarm()
                if self.safety.state != "ending":
                    self._emergency("")
            return None
        if kind == "connect":
            self._emergency("")
            port = str(v or "")
            self.rig.open(port)
            self.settings.update(port=port)
            self.event("ok", f"Connected to {self.rig.title} on {'the simulator' if port == SIM_PORT else port}.")
            return None
        if kind == "disconnect":
            self._emergency("")
            self.rig.close()
            self.settings.update(auto_connect=False)
            return None
        if kind == "rig":
            if v not in ("sfx4", "knauf6"):
                raise ValueError("Unknown rig type")
            self._refuse_while_armed("changing the rig type")           # S-16
            self._emergency("")
            self.rig.close()
            if v != self.settings.get("rig"):
                self.settings.update(auto_connect=False)                # that port spoke the other protocol
            self.settings.update(rig=v)
            self.rig = make_rig(v, self.settings.snapshot())
            return None
        if kind == "settings":
            return self._apply_settings(v or {})
        if kind == "sfx4_config":
            if self.rig.kind != "sfx4":
                raise ValueError("Switch the rig type to SFX4 first.")
            self._refuse_while_armed("changing the calibration")
            self._emergency("")
            v = dict(v or {})
            sp = RC.sfx4_spacing(self.settings.get("sfx4_layout") or RC.SFX4_LAYOUT)
            v["length"], v["width"] = sp["length"], sp["width"]
            if not self.rig.connected:
                # No controller yet: check and keep it, so it can be saved in a rig profile. It is sent on the next
                # connect (S-18 follow-up) and only counts once the controller answers OK,CFG.
                from ..rigs.sfx4 import config_from
                c = config_from(v)
                c.validate()
                self.rig.config = c
                self.settings.update(sfx4_config=asdict_cfg(c))
                return dict(asdict_cfg(c), saved_offline=True)
            c = self.rig.apply_config(v)
            self.settings.update(sfx4_config=c)
            return c
        if kind == "sfx4_reference":
            if self.rig.kind != "sfx4" or not self.rig.connected:
                raise ValueError("Connect an SFX4 rig first.")
            self._emergency("")
            self.rig.reference(v)
            return None
        if kind == "knauf6":
            self._emergency("")
            self.settings.update(knauf6=v or {})
            if self.rig.kind == "knauf6":
                port = self.rig.port
                self.rig.close()
                self.rig = make_rig("knauf6", self.settings.snapshot())
                if port:
                    self.rig.open(port)
                return self.rig.status()
            return None
        if kind == "test_signal":
            cfg = v or {}
            if cfg.get("on"):
                self.sources.test = S.TestSignal(cfg.get("axis", "pitch"), min(1.0, max(0.0, float(cfg.get("amplitude", 0.5)))),
                                                 float(cfg.get("period", 4.0)), cfg.get("shape", "sine"))
                self.settings.update(game="test")
            else:
                self.sources.test = None
                if self.settings.get("game") == "test":
                    self.settings.update(game="auto")
            return None
        if kind == "record":
            if v:
                return self.recorder.start(self.game, now)
            self.recorder.stop()
            return None
        if kind == "replay":
            if not v:
                self.sources.replay = None
                if self.settings.get("game") == "replay":
                    self.settings.update(game="auto")
                return None
            name = R.safe_name(v.get("name"))
            rp = R.Replay(os.path.join(self.rec_dir, name))
            rp.speed = max(0.25, min(4.0, float(v.get("speed", 1.0))))
            self.sources.replay = rp
            self.settings.update(game="replay")
            # replay drives the profile of the game it came from
            self._replay_profile = rp.game
            return {"duration": rp.duration, "game": rp.game}
        if kind == "delete_recording":
            name = R.safe_name(v)
            os.remove(os.path.join(self.rec_dir, name))
            return None
        if kind == "wrc_install":
            folder = (v or {}).get("folder") or None
            info, backup = wrc_setup.install(folder, int(self.settings.get("port_wrc", 20790)))
            fmt = wrc_setup.layout(info)
            self.settings.update(wrc_layout=fmt)
            self.sources.set_wrc_layout(fmt)
            return {"info": info, "backup": backup}
        if kind == "sfx4_layout":
            self._refuse_while_armed("changing the actuator layout")   # the feet's swivel limits motion
            lay = RC.clean_sfx4_layout(v)
            self.settings.update(sfx4_layout=lay)
            return {"layout": lay, "spacing": RC.sfx4_spacing(lay)}
        if kind == "hex_layout":
            self._refuse_while_armed("changing the hexapod layout")    # its joints and parts limit motion
            cur = self.settings.get("hex_layout") or {}
            v = dict(v or {})
            if v.get("preset") == "imported" and not v.get("legs"):
                v["legs"] = cur.get("legs")                 # the Rig page doesn't carry an imported model's legs
            if "parts" not in v:
                v["parts"] = cur.get("parts")
            ck_cur = cur.get("cockpit") or {}
            if isinstance(v.get("cockpit"), dict) and "model" not in v["cockpit"] and ck_cur.get("model"):
                v["cockpit"] = dict(v["cockpit"], model=ck_cur["model"], model_name=ck_cur.get("model_name", ""))
            lay = RC.clean_hex_layout(v)
            if lay["preset"] == "custom":
                RC.hex_legs(lay["params"])          # raises if the rods can't reach
            self.settings.update(hex_layout=lay)
            out = dict(lay)
            try:                                    # what each axis can reach alone with these parts (about 50 ms)
                from . import tailor
                out["reach_text"] = tailor.summary(tailor.hex_budget(dict(self.settings.snapshot(), rig="knauf6")))["text"]
            except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError):
                out["reach_text"] = ""
            return out
        if kind == "rig_profile_save":
            name = RC.safe_name((v or {}).get("name"))
            if self.rig_profiles.exists(name) and not (v or {}).get("overwrite") and name != self.settings.get("rig_profile"):
                raise ValueError(f"A profile called {name} already exists.")
            self.rig_profiles.save(name, self.settings.snapshot())
            self.settings.update(rig_profile=name)
            return self._rig_profiles_info()
        if kind == "rig_profile_load":
            self._refuse_while_armed("loading another rig")               # S-16
            name = RC.safe_name(v)
            data = self.rig_profiles.get(name)
            self._emergency("")
            port, was = self.rig.port, self.rig.connected
            kind_before = self.rig.kind
            updates = {k: data[k] for k in RC.PROFILE_KEYS if data.get(k) is not None}
            updates["sfx4_layout"] = RC.clean_sfx4_layout(updates.get("sfx4_layout"))
            updates["hex_layout"] = RC.clean_hex_layout(updates.get("hex_layout"))
            self.settings.update(rig_profile=name, **updates)
            if self.settings.get("rig") != kind_before:
                self.settings.update(auto_connect=False)                # S-16: never reuse a port for the other protocol
            self.rig.close()
            self.rig = make_rig(self.settings.get("rig"), self.settings.snapshot())
            if was and port and self.rig.kind == kind_before:
                self.rig.open(port)
            self.event("ok", f"Loaded rig profile {name}." + (" Send the calibration to the controller before arming."
                                                                 if self.rig.kind == "sfx4" else ""))
            return self._rig_profiles_info()
        if kind == "rig_default":
            # only remembered here; the UI offers it when Vektor opens on another rig (switching is always your click)
            name = str(v or "")
            if name:
                name = RC.safe_name(name)
                if not self.rig_profiles.exists(name):
                    raise ValueError(f"There's no rig called {name}.")
            self.settings.update(default_rig=name)
            return self._rig_profiles_info()
        if kind == "rig_import":
            # save a rig measured from a CAD model into the Garage; it isn't used until you pick it
            v = v or {}
            name = RC.safe_name(v.get("name"))
            if self.rig_profiles.exists(name) and not v.get("overwrite"):
                raise ValueError(f"A rig called {name} already exists.")
            d = dict(v.get("data") or {})
            if d.get("rig") not in ("sfx4", "knauf6"):
                raise ValueError("Unknown rig type")
            base = {k: None for k in RC.PROFILE_KEYS}
            base["rig"] = d["rig"]
            base["sfx4_layout"] = RC.clean_sfx4_layout(d.get("sfx4_layout"))
            base["hex_layout"] = RC.clean_hex_layout(d.get("hex_layout"))
            if d["rig"] == "sfx4":
                c = dict(d.get("sfx4_config") or {})
                c["calibrated"] = False              # measured values must be confirmed on the Rig page
                base["sfx4_config"] = c
            base["knauf6"] = d.get("knauf6") or {}
            self.rig_profiles.save(name, base, dict(v.get("meta") or {}, source="cad"))
            return self._rig_profiles_info()
        if kind == "rig_upper_model":
            # put an upper rig imported on its own onto a saved rig: its model, size and centre of mass; where the
            # upper rig sits on the platform stays as it was
            v = v or {}
            name = RC.safe_name(v.get("target"))
            data = self.rig_profiles.get(name)
            key = "sfx4_layout" if data.get("rig") == "sfx4" else "hex_layout"
            current = name == self.settings.get("rig_profile")
            if current:
                self._refuse_while_armed("changing the upper rig")
            lay = dict(data.get(key) or {})
            ck = dict(lay.get("cockpit") or {})
            for k in ("model", "model_name", "length", "width", "com_forward", "com_side", "com_height", "com_from"):
                if k in (v.get("cockpit") or {}):
                    ck[k] = v["cockpit"][k]
            if ck.get("mount") == "model":
                ck["mount"] = "manual"
            lay["cockpit"] = ck
            lay = RC.clean_sfx4_layout(lay) if key == "sfx4_layout" else RC.clean_hex_layout(lay)
            data[key] = lay
            self.rig_profiles.save(name, data, self.rig_profiles.meta(name))
            if current:
                self.settings.update(**{key: lay})
            return self._rig_profiles_info()
        if kind == "rig_profile_delete":
            self.rig_profiles.delete(v)
            if self.settings.get("rig_profile") == v:
                self.settings.update(rig_profile=RC.DEFAULT_NAME)
            if self.settings.get("default_rig") == v:
                self.settings.update(default_rig="")
            return self._rig_profiles_info()
        if kind == "rig_profile_rename":
            self.rig_profiles.rename(v["old"], RC.safe_name(v["new"]))
            if self.settings.get("rig_profile") == v["old"]:
                self.settings.update(rig_profile=v["new"])
            if self.settings.get("default_rig") == v["old"]:
                self.settings.update(default_rig=v["new"])
            return self._rig_profiles_info()
        if kind == "game_path":
            game, path = v["game"], v.get("path")
            paths = dict(self.settings.get("game_paths") or {})
            if path:
                paths[game] = path
            else:
                paths.pop(game, None)
            self.settings.update(game_paths=paths)
            from ..platform import icons
            icons.forget(game, os.path.join(self.home, "icons"))
            return paths
        if kind == "startup":
            from ..platform import startup
            return startup.set_enabled(bool(v))
        if kind == "startup_state":
            from ..platform import startup
            return startup.enabled()
        if kind == "preset":
            game, name = v["game"], v["preset"]
            p = apply_preset(self.profiles.get(game), name)
            return self.put_profile(game, p)
        if kind == "reset_profile":
            self.profiles.reset(v)
            self._profile_game = None
            return self.profiles.get(v)
        raise ValueError(f"Unknown action {kind}")

    def _rig_profiles_info(self):
        return {"names": self.rig_profiles.names(), "current": self.settings.get("rig_profile"),
                "default": self.settings.get("default_rig") or ""}

    def _balance(self, s):
        """Where the upper rig's centre of mass sits over the platform (None until it's entered)."""
        try:
            if s.get("rig") == "sfx4":
                lay = s.get("sfx4_layout") or {}
                return RC.balance(lay.get("cockpit"), RC.sfx4_spacing(lay or RC.SFX4_LAYOUT))
            return RC.balance((s.get("hex_layout") or {}).get("cockpit"))
        except (TypeError, ValueError, KeyError):
            return None

    def garage(self):
        """Every saved rig with its geometry and where it came from (any thread; reads files only)."""
        out = []
        for name in self.rig_profiles.names():
            try:
                data = self.rig_profiles.get(name)
            except (OSError, ValueError):
                continue
            out.append({"name": name, "data": data, "meta": self.rig_profiles.meta(name)})
        return {"rigs": out, "current": self.settings.get("rig_profile"), "default": self.settings.get("default_rig") or ""}

    def _apply_settings(self, v):
        allowed = {"intensity": (0.0, 1.0), "ramp_s": (0.3, 5.0), "max_speed": (0.3, 10.0),
                   "park_after_s": (0.1, 3.0), "auto_disarm_s": (5.0, 3600.0)}
        out = {}
        for k, (lo, hi) in allowed.items():
            if k in v:
                out[k] = max(lo, min(hi, float(v[k])))
        if "game" in v:
            if v["game"] not in ("auto",) + tuple(GAMES):
                raise ValueError("Unknown game")
            out["game"] = v["game"]
        for k in ("auto_connect", "accept_lan_telemetry", "flight_invert_pitch", "start_minimized", "art_online"):
            if k in v:
                out[k] = bool(v[k])
        if "flight_input" in v and v["flight_input"] in ("auto", "gamepad", "joystick"):
            out["flight_input"] = v["flight_input"]
        for k in ("port_codemasters", "port_wrc"):
            if k in v:
                x = float(v[k])
                if x != int(x) or not 1024 <= x <= 65535:
                    raise ValueError("Ports must be whole numbers between 1024 and 65535")
                out[k] = int(x)
        self.settings.update(**out)
        if any(k in out for k in ("port_codemasters", "port_wrc", "accept_lan_telemetry")):
            self.sources.close()
            self.sources = S.Sources(self.settings.snapshot())
        else:
            self.sources.settings = self.settings.snapshot()
        return self.settings.snapshot()

    # ---------- snapshot for the UI
    def _publish(self, now, s):
        sample = self.sample
        game = self.game
        prof_game = self._replay_profile if (game == "replay" and self._replay_profile in GAMES) else game
        snap = {
            "version": __version__,
            "t": round(now, 3),
            "game": game,
            "game_name": GAMES.get(game, ("No game", "", ""))[0] if game else None,
            "selected": s.get("game"),
            "fresh": self.fresh,
            "paused": bool(sample and sample.paused),
            "sample": sample.as_dict() if sample else None,
            "inputs": {k: round(v, 4) for k, v in self.cue.last_inputs.items()},
            "pose": {a: round(self.pose.get(a, 0.0), 4) for a in AXES},
            "out": {a: round(self.out.get(a, 0.0), 4) for a in AXES},
            # what the rig would do if it were armed: the rig's own axes at the current intensity
            "target": {a: (round(max(-1.0, min(1.0, self.pose.get(a, 0.0) * float(s.get("intensity", 0.6)))), 4)
                           if self.fresh and a in self.rig.axes else 0.0) for a in AXES},
            "safety": {"state": self.safety.state, "ramp": round(self.safety.k, 3), "reason": self.safety.reason},
            "guard": {"active": self.guard["active"], "kept": self.guard["kept"], "why": self.guard["why"]},
            "rig": self.rig.status(),
            "preview": self.rig.preview(self.out),
            "sources": self.sources.status(now),
            "record": self.recorder.status(now),
            "replay": ({"name": self.sources.replay.name, "progress": round(self.sources.replay.progress(now), 3)}
                       if self.sources.replay else None),
            "test": ({"axis": self.sources.test.axis, "amplitude": self.sources.test.amplitude,
                      "period": self.sources.test.period} if self.sources.test else None),
            "settings": {k: s.get(k) for k in ("intensity", "ramp_s", "max_speed", "park_after_s", "auto_disarm_s",
                                                "port", "rig", "auto_connect", "flight_input",
                                                "flight_invert_pitch", "port_codemasters", "port_wrc",
                                                "accept_lan_telemetry", "start_minimized", "art_online")},
            "profile_game": prof_game,
            "rig_profile": s.get("rig_profile"),
            "default_rig": s.get("default_rig") or "",
            "ui": {"dashboard": s.get("dashboard"), "hud": s.get("hud")},
            "sfx4_layout": s.get("sfx4_layout"),
            "sfx4_spacing": RC.sfx4_spacing(s.get("sfx4_layout") or RC.SFX4_LAYOUT),
            "hex_layout": s.get("hex_layout"),
            "balance": self._balance(s),
            "perf": {"loop_hz": round(self.loop_hz, 1), "cpu": round(self.cpu, 2)},
        }
        with self.lock:
            snap["events"] = list(self.events[-10:])
            self.snapshot = snap
