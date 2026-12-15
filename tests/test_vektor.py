"""Vektor test suite (standard library only):  python -m unittest discover -s tests -v

Packets are built from the published layouts, so these check Vektor's decoding against the spec,
not against the games themselves. Signs marked VERIFY in the decoders still need a live check.
"""
import gzip
import json
import math
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from vektor.core.cue import Cue                      # noqa: E402
from vektor.core.profiles import GAMES, default_profile, validate_profile, apply_preset  # noqa: E402
from vektor.core.recorder import Recorder, Replay   # noqa: E402
from vektor.core.safety import Safety               # noqa: E402
from vektor.core.telemetry import AXES, G, Sample   # noqa: E402
from vektor.games import decoders as D              # noqa: E402
from vektor.games import wrc_setup                  # noqa: E402
from vektor.rigs.hexapod6 import Knauf6Rig, Knauf6Sim, lane_value  # noqa: E402
from vektor.rigs.sfx4 import SFX4Rig                # noqa: E402
from vektor.rigs.sfx4_protocol import parse_frame   # noqa: E402

CFG = {"length": 1000, "width": 600, "travel": 100, "margin": 5, "center": 50, "pulses_per_mm": 200,
       "max_velocity": 10, "max_acceleration": 50, "heave": 10, "roll": 3, "pitch": 3, "invert": 0, "calibrated": True}


# ------------------------------------------------------------------ packet builders
def ac_pages(lat=0.0, vert=0.0, lon=0.0, pitch=0.0, roll=0.0, yaw_rate=0.0, speed=100.0, status=2, pid=1, susp=0.0):
    p = bytearray(D.AC_PHYSICS_SIZE)
    struct.pack_into("<i", p, 0, pid)
    struct.pack_into("<f", p, 28, speed)
    struct.pack_into("<3f", p, 44, lat, vert, lon)
    struct.pack_into("<4f", p, 184, susp, susp, susp, susp)
    struct.pack_into("<3f", p, 208, 0.0, pitch, roll)
    struct.pack_into("<3f", p, 296, 0.0, yaw_rate, 0.0)
    g = struct.pack("<ii", 0, status)
    return bytes(p), g


def dirt_packet(t=1.0, speed=20.0, vy=0.0, lat=0.0, lon=0.0, pitch_deg=0.0, roll_deg=0.0, heading=0.0, susp=0.0):
    v = [0.0] * 66
    v[0] = t; v[7] = speed; v[9] = vy
    h = math.radians(heading); p = math.radians(pitch_deg); r = math.radians(roll_deg)
    v[14:17] = [math.sin(h) * math.cos(p), math.sin(p), math.cos(h) * math.cos(p)]
    v[11:14] = [math.cos(h) * math.cos(r), math.sin(r), -math.sin(h) * math.cos(r)]
    v[21:25] = [susp] * 4
    v[34] = lat; v[35] = lon
    return struct.pack("<66f", *v)


def f1_packet(frame=1, t=1.0, lat=0.0, lon=0.0, vert=0.0, yaw=0.0, pitch=0.0, roll=0.0, player=3, pid=0):
    head = D.F1_HEADER.pack(2025, 25, 1, 0, 1, pid, 1234, t, frame, frame, player, 255)
    cars = bytearray(22 * D.F1_CAR.size)
    for i in range(22):
        vals = [0.0] * 6 + [0] * 6 + [0.0] * 6
        if i == player:
            vals = [0, 0, 0, 30.0, 0, 0, 0, 0, 32767, 0, 0, 0, lat, lon, vert, yaw, pitch, roll]
        D.F1_CAR.pack_into(cars, i * D.F1_CAR.size, *vals)
    return head + bytes(cars)


def wrc_packet(acc=(0, 0, 0), fwd=(0, 0, 1), left=(1, 0, 0), up=(0, 1, 0), speed=20.0, hubs=(0, 0, 0, 0)):
    vals = {"vehicle_speed": speed}
    for ax, i in zip("xyz", range(3)):
        vals["vehicle_velocity_" + ax] = 0.0
        vals["vehicle_acceleration_" + ax] = acc[i]
        vals["vehicle_left_direction_" + ax] = left[i]
        vals["vehicle_forward_direction_" + ax] = fwd[i]
        vals["vehicle_up_direction_" + ax] = up[i]
    for w, h in zip(("bl", "br", "fl", "fr"), hubs):
        vals["vehicle_hub_velocity_" + w] = h
    fmt = D.wrc_format(["float32"] * len(D.WRC_CHANNELS))
    return struct.pack(fmt, *[vals[c] for c in D.WRC_CHANNELS]), fmt


# ------------------------------------------------------------------ decoders
class Decoders(unittest.TestCase):
    def test_ac(self):
        phys, graph = ac_pages(lat=0.8, vert=0.1, lon=-1.2, pitch=math.radians(2), roll=math.radians(-3), yaw_rate=0.5)
        pid, susp, s = D.decode_ac(phys, graph)
        self.assertEqual(pid, 1)
        self.assertAlmostEqual(s.surge_g, -1.2, places=5)
        self.assertAlmostEqual(s.sway_g, -0.8, places=5, msg="AC reports lateral g pushed to the left as positive")
        self.assertAlmostEqual(s.pitch_deg, 2.0, places=3)
        self.assertAlmostEqual(s.roll_deg, -3.0, places=3)
        self.assertAlmostEqual(s.yaw_rate, math.degrees(0.5), places=3)
        self.assertFalse(s.paused)
        _, _, s2 = D.decode_ac(*ac_pages(status=1))
        self.assertTrue(s2.paused)
        bad, g = ac_pages(lat=float("nan"))
        with self.assertRaises(ValueError):
            D.decode_ac(bad, g)
        with self.assertRaises(ValueError):
            D.decode_ac(b"\0" * 20, g)

    def test_dirt(self):
        d = D.decode_dirt(dirt_packet(lat=0.5, lon=-1.0, pitch_deg=5, roll_deg=-4, heading=30))
        self.assertAlmostEqual(d["pitch"], 5.0, places=3)
        self.assertAlmostEqual(d["roll"], -4.0, places=3)
        self.assertAlmostEqual(d["heading"], 30.0, places=3)
        tr = D.DirtTracker()
        tr.feed(D.decode_dirt(dirt_packet(t=1.0, vy=0.0, heading=0)))
        s = tr.feed(D.decode_dirt(dirt_packet(t=1.02, vy=0.0981, heading=1.0)))
        self.assertAlmostEqual(s.heave_g, 0.5, places=2)
        self.assertAlmostEqual(s.yaw_rate, 50.0, places=1)
        self.assertIsNone(tr.feed(D.decode_dirt(dirt_packet(t=1.02))))   # repeated game time = paused
        with self.assertRaises(ValueError):
            D.decode_dirt(b"\0" * 264)    # zero orientation vectors
        with self.assertRaises(ValueError):
            D.decode_dirt(b"\0" * 100)

    def test_f1(self):
        pkt = f1_packet(lat=1.5, lon=-2.0, vert=0.2, yaw=0.1, pitch=0.02, roll=-0.03)
        self.assertEqual(len(pkt), D.F1_MOTION_SIZE)
        d = D.decode_f1_motion(pkt)
        self.assertAlmostEqual(d["lat_g"], 1.5, places=5)
        self.assertAlmostEqual(d["lon_g"], -2.0, places=5)
        self.assertAlmostEqual(d["speed"], 30.0, places=3)
        tr = D.F1Tracker()
        tr.feed(d)
        self.assertIsNone(tr.feed(D.decode_f1_motion(pkt)))   # same frame twice
        s = tr.feed(D.decode_f1_motion(f1_packet(frame=2, t=1.02, yaw=0.1 + math.radians(1))))
        self.assertAlmostEqual(s.yaw_rate, 50.0, places=0)
        with self.assertRaises(ValueError):
            D.decode_f1_motion(f1_packet(pid=6))

    def test_wrc(self):
        # car pointing along +x (heading 90), accelerating forward at 1 g and turning left
        pkt, fmt = wrc_packet(acc=(G, 0, 0.5 * G), fwd=(1, 0, 0), left=(0, 0, 1), up=(0, 1, 0))
        d = D.decode_wrc(pkt, fmt)
        self.assertAlmostEqual(d["surge_g"], 1.0, places=4)
        self.assertAlmostEqual(d["sway_g"], -0.5, places=4)   # acceleration toward the left = negative sway
        self.assertAlmostEqual(d["heading"], 90.0, places=3)
        tr = D.WrcTracker()
        self.assertIsNotNone(tr.feed(d, 0.0))
        out = [tr.feed(D.decode_wrc(pkt, fmt), 0.016 * (i + 1)) for i in range(7)]
        self.assertTrue(out[-1].paused)
        with self.assertRaises(ValueError):
            D.decode_wrc(pkt[:-4], fmt)

    def test_aircraft(self):
        a = D.VirtualAircraft()
        for _ in range(200):
            s = a.step({"x": 1.0, "y": 0.0, "throttle": 0.5, "rudder": 0.0}, 0.01)
        self.assertEqual(s.kind, "aircraft")
        self.assertGreater(s.roll_deg, 20)
        for _ in range(200):
            s = a.step({"x": 0.0, "y": -1.0, "throttle": 0.5, "rudder": 0.0}, 0.01)   # stick pulled back
        self.assertGreater(s.heave_g, 0.3)
        self.assertGreater(s.pitch_deg, 10)


# ------------------------------------------------------------------ cueing
class Cueing(unittest.TestCase):
    def run_cue(self, sample, game="ac", seconds=2.0):
        c, p = Cue(), default_profile(game)
        pose = None
        for _ in range(int(seconds / 0.01)):
            pose = c.update(sample, p, 0.01)
        return pose

    def test_braking_tips_forward(self):
        self.assertLess(self.run_cue(Sample(surge_g=-1.0))["pitch"], -0.2)

    def test_left_corner_drops_right_side(self):
        self.assertLess(self.run_cue(Sample(sway_g=-1.0))["roll"], -0.2)

    def test_translation_washes_out(self):
        pose = self.run_cue(Sample(surge_g=1.0), seconds=8.0)
        self.assertLess(abs(pose["surge"]), 0.05)

    def test_bounded_and_finite(self):
        pose = self.run_cue(Sample(surge_g=9, sway_g=-9, heave_g=9, pitch_deg=80, roll_deg=-80, yaw_rate=900, road=9))
        for a in AXES:
            self.assertTrue(math.isfinite(pose[a]))
            self.assertLessEqual(abs(pose[a]), 1.0001)

    def test_disabled_axis_is_zero(self):
        c, p = Cue(), default_profile("ac")
        p["axes"]["pitch"]["enabled"] = False
        for _ in range(300):
            pose = c.update(Sample(surge_g=-1), p, 0.01)
        self.assertAlmostEqual(pose["pitch"], 0.0, places=4)

    def test_profiles(self):
        for g in GAMES:
            p = default_profile(g)
            self.assertEqual(validate_profile(p, g), p)
        bad = default_profile("ac")
        bad["axes"]["pitch"]["gain"] = 99
        bad["overall"] = -5
        v = validate_profile(bad, "ac")
        self.assertLessEqual(v["axes"]["pitch"]["gain"], 2.0)
        self.assertGreaterEqual(v["overall"], 0.0)
        self.assertEqual(apply_preset(default_profile("ac"), "comfort")["preset"], "comfort")


# ------------------------------------------------------------------ safety
class SafetyStage(unittest.TestCase):
    S = {"ramp_s": 1.0, "intensity": 1.0, "max_speed": 100.0, "park_after_s": 0.3, "auto_disarm_s": 5.0}

    def test_ramp_in_and_park(self):
        s = Safety()
        s.arm_started()
        s.armed(0.0)
        pose = {a: 0.5 for a in AXES}
        out, _ = s.step(pose, True, 0.0, 0.01, self.S)
        self.assertLess(out["pitch"], 0.02)
        t = 0.0
        for _ in range(150):
            t += 0.01
            out, _ = s.step(pose, True, t, 0.01, self.S)
        self.assertAlmostEqual(out["pitch"], 0.5, places=3)
        for _ in range(250):
            t += 0.01
            out, _ = s.step(None, False, t, 0.01, self.S)
        self.assertEqual(s.state, "parked")
        self.assertLess(abs(out["pitch"]), 1e-6)
        action = None
        for _ in range(600):
            t += 0.01
            _, action = s.step(None, False, t, 0.01, self.S)
            if action:
                break
        self.assertEqual(action, "disarm")

    def test_speed_limit_and_nan(self):
        s = Safety()
        s.armed(0.0)
        s.k = 1.0
        cfg = dict(self.S, max_speed=1.0)
        out, _ = s.step({a: 1.0 for a in AXES}, True, 0.0, 0.01, cfg)
        self.assertLessEqual(out["heave"], 0.0101)
        out, _ = s.step({a: float("nan") for a in AXES}, True, 0.01, 0.01, cfg)
        self.assertTrue(all(math.isfinite(v) for v in out.values()))

    def test_disarm_ramps_out(self):
        s = Safety()
        s.armed(0.0)
        t = 0.0
        for _ in range(200):
            t += 0.01
            s.step({a: 0.6 for a in AXES}, True, t, 0.01, self.S)
        s.begin_disarm()
        action = None
        for i in range(400):
            t += 0.01
            out, action = s.step({a: 0.6 for a in AXES}, True, t, 0.01, self.S)
            if action:
                break
        self.assertEqual(action, "stop")
        self.assertTrue(all(abs(v) < 1e-3 for v in out.values()))
        self.assertGreater(i, 50)   # it took a ramp, not a jump

    def test_intensity(self):
        s = Safety()
        s.armed(0.0)
        s.k = 1.0
        cfg = dict(self.S, intensity=0.25)
        for i in range(100):
            out, _ = s.step({a: 1.0 for a in AXES}, True, i * 0.01, 0.01, cfg)
        self.assertAlmostEqual(out["pitch"], 0.25, places=3)


# ------------------------------------------------------------------ rigs
class Rigs(unittest.TestCase):
    def test_sfx4_with_simulator(self):
        r = SFX4Rig({"sfx4_config": CFG})
        r.open("SIM")
        r.poll(0.0)
        self.assertIn("SFX4", r.firmware)
        with self.assertRaises(ValueError):
            r.arm()          # simulator starts uncalibrated
        r.apply_config(CFG)
        r.poll(0.1)
        r.reference(50)
        r.poll(0.2)
        self.assertTrue(r.configured and r.referenced)
        r.arm()
        r.poll(0.3)
        self.assertTrue(r.armed)
        r.send({"heave": 1.0, "pitch": 0.0, "roll": 0.0})
        r.poll(0.35)
        self.assertTrue(all(abs(x - 60.0) < 0.01 for x in r.dev.positions))
        r.send({"heave": 0.0, "pitch": 1.0, "roll": 0.0})
        fl, fr, rl, rr = r.dev.positions
        self.assertGreater(fl, 50)
        self.assertLess(rl, 50)
        r.send({"heave": 0.0, "pitch": 0.0, "roll": 1.0})
        fl, fr, rl, rr = r.dev.positions
        self.assertGreater(fr, fl)     # roll + = right side up
        r.stop()
        r.poll(0.5)
        self.assertFalse(r.armed)

    def test_sfx4_full_deflection_accepted(self):
        r = SFX4Rig({"sfx4_config": CFG})
        r.open("SIM")
        r.apply_config(CFG)
        r.poll(0)
        r.reference(50)
        r.poll(0)
        r.arm()
        r.poll(0)
        for v in (1.0, -1.0, 5.0, -5.0):
            r.send({"heave": v, "pitch": v, "roll": v})
        r.poll(0.1)
        self.assertTrue(r.armed, r.last_error)
        self.assertFalse(any(t.startswith("ERR") for _, t in r.log))

    def test_knauf6_lanes(self):
        self.assertEqual(lane_value(0.0), 2047)
        self.assertEqual(lane_value(-1.0), 0)
        self.assertEqual(lane_value(1.0), 4094)
        self.assertEqual(lane_value(7.0), 4094)
        r = Knauf6Rig({"knauf6": {"use": {"pitch": 30.0}}})
        r.open("SIM")
        r.arm()
        r.send({a: 0.0 for a in AXES})
        sim = r.dev
        self.assertEqual(sim.count, 1)
        self.assertTrue(all(abs(v) < 0.02 for v in sim.values))
        r.send({"pitch": 1.0, "surge": -1.0})
        vals = dict(zip(["surge", "sway", "heave", "pitch", "roll", "yaw"], sim.values))
        self.assertAlmostEqual(vals["pitch"], 30.0, places=1)
        self.assertAlmostEqual(vals["surge"], -6.0, places=1)      # default use 6 of 8
        line = r.last_line.decode()
        self.assertTrue(line.endswith("X"))
        self.assertEqual(line.count(","), 5)
        r.stop()
        r.send({"pitch": 0.5})
        self.assertEqual(sim.count, 2)       # nothing sent after stop

    def test_knauf6_invert_and_order(self):
        r = Knauf6Rig({"knauf6": {"order": ["sway", "surge", "heave", "roll", "pitch", "yaw"], "invert": {"roll": True}}})
        lanes = r.lanes({"roll": 1.0})
        self.assertLess(lanes[3], 2047)
        self.assertEqual(lanes[4], 2047)


# ------------------------------------------------------------------ WRC setup
class WrcSetup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "udp"))
        with open(os.path.join(self.dir, "udp", "wrc.json"), "w") as f:
            json.dump({"versions": {"schema": 1, "data": 3}, "id": "wrc", "header": {"channels": []},
                       "packets": [{"id": "session_update", "channels": ["vehicle_speed"]}]}, f)
        self.cfg = {"schemaVersion": 1, "packetAssignments": [
            {"packetId": "session_update", "structureId": "wrc", "ip": "127.0.0.1", "port": 20777,
             "frequencyHz": 60, "bEnabled": False}],
            "udp": {"packets": [{"structure": "wrc", "packet": "session_update", "ip": "127.0.0.1",
                                 "port": 20778, "frequencyHz": 60, "bEnabled": True}]}}
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump(self.cfg, f)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_install_appends_and_backs_up(self):
        info, backup = wrc_setup.install(self.dir, 20790)
        self.assertTrue(info["installed"])
        self.assertEqual(info["port"], 20790)
        self.assertTrue(os.path.isfile(backup))
        with open(backup) as f:
            self.assertEqual(json.load(f), self.cfg)
        with open(os.path.join(self.dir, "config.json")) as f:
            new = json.load(f)
        packets = new["udp"]["packets"]
        self.assertEqual(packets[0], self.cfg["udp"]["packets"][0])       # untouched
        self.assertEqual(packets[1]["structure"], "vektor")
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "udp", "vektor.json")))
        # running again doesn't add a second entry
        wrc_setup.install(self.dir, 20791)
        with open(os.path.join(self.dir, "config.json")) as f:
            again = json.load(f)
        self.assertEqual(len(again["udp"]["packets"]), 2)
        self.assertEqual(again["udp"]["packets"][1]["port"], 20791)

    def test_missing_folder(self):
        info = wrc_setup.inspect(os.path.join(self.dir, "nope"))
        self.assertFalse(info["config_found"])
        with self.assertRaises(ValueError):
            wrc_setup.install(os.path.join(self.dir, "nope"))


# ------------------------------------------------------------------ recorder
class Recording(unittest.TestCase):
    def test_round_trip(self):
        d = tempfile.mkdtemp()
        try:
            r = Recorder(d)
            name = r.start("dirt2", 0.0)
            for i in range(120):
                r.add(Sample(surge_g=i / 100.0, roll_deg=-i / 10.0), i / 60.0)
            r.stop()
            rp = Replay(os.path.join(d, name))
            self.assertEqual(rp.game, "dirt2")
            self.assertGreater(len(rp.rows), 100)
            s = rp.step(10.0)
            s = rp.step(10.5)
            self.assertAlmostEqual(s.surge_g, 0.3, delta=0.03)
        finally:
            shutil.rmtree(d)


# ------------------------------------------------------------------ engine + HTTP end to end
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vektor.core.engine import Engine
        from vektor.core.settings import Settings
        from vektor.server.http import Server
        cls.home = tempfile.mkdtemp()
        cls.port_cm = _free_udp_port()
        s = Settings(cls.home)
        s.update(port_codemasters=cls.port_cm, port_wrc=_free_udp_port(), auto_connect=False)
        cls.engine = Engine(s)
        cls.engine.start()
        cls.server = Server(cls.engine, 47600)
        cls.server.start()
        cls.base = cls.server.url

    @classmethod
    def tearDownClass(cls):
        cls.engine.shutdown()
        cls.server.stop()
        shutil.rmtree(cls.home)

    def req(self, path, body=None, headers=None):
        h = {"Content-Type": "application/json", "X-Vektor": "1"} if body is not None else {}
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path.lstrip("/"), data=data, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def test_guards(self):
        self.assertEqual(self.req("/api/state", headers={"Host": "evil.example"})[0], 403)
        r = urllib.request.Request(self.base + "api/action", data=b'{"kind":"estop"}', headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(r, timeout=5)
        self.assertEqual(cm.exception.code, 403)
        self.assertEqual(self.req("/../settings.json")[0], 404)

    def test_drive_sfx4_from_dirt_udp(self):
        self.assertEqual(self.req("/api/action", {"kind": "rig", "value": "sfx4"})[0], 200)
        self.assertEqual(self.req("/api/action", {"kind": "connect", "value": "SIM"})[0], 200)
        self.assertEqual(self.req("/api/action", {"kind": "sfx4_config", "value": CFG})[0], 200)
        code, info = self.req("/api/rigprofiles")
        self.assertEqual(info["current"], "Default")
        time.sleep(0.2)
        self.assertEqual(self.req("/api/action", {"kind": "sfx4_reference", "value": 50})[0], 200)
        self.assertEqual(self.req("/api/action", {"kind": "settings", "value": {"game": "auto", "intensity": 1.0, "ramp_s": 0.3}})[0], 200)
        time.sleep(0.2)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        stop = threading.Event()

        def feed():
            t = 0.0
            while not stop.is_set():
                t += 0.016
                sock.sendto(dirt_packet(t=t, lon=-1.2, speed=25), ("127.0.0.1", self.port_cm))
                time.sleep(0.016)

        th = threading.Thread(target=feed, daemon=True)
        th.start()
        try:
            time.sleep(0.6)
            st = self.req("/api/state")[1]
            self.assertEqual(st["game"], "dirt2")
            self.assertTrue(st["fresh"])
            code, res = self.req("/api/action", {"kind": "arm"})
            self.assertEqual(code, 200, res)
            time.sleep(2.0)
            st = self.req("/api/state")[1]
            self.assertEqual(st["safety"]["state"], "live")
            self.assertLess(st["out"]["pitch"], -0.1)       # sustained braking tips the seat forward
            fl, fr, rl, rr = st["preview"]["actuators"]
            self.assertLess(fl, rl)
            self.assertEqual(st["out"]["surge"], 0.0)        # 4DOF rig: no surge output
        finally:
            stop.set()
            th.join()
            sock.close()
        time.sleep(1.2)
        st = self.req("/api/state")[1]
        self.assertEqual(st["safety"]["state"], "parked")
        self.req("/api/action", {"kind": "disarm"})
        time.sleep(1.0)
        st = self.req("/api/state")[1]
        self.assertEqual(st["safety"]["state"], "off")
        self.assertFalse(st["rig"]["armed"])

    def test_profile_roundtrip(self):
        code, p = self.req("/api/profile?game=wrc")
        self.assertEqual(code, 200)
        prof = p["profile"]
        prof["axes"]["roll"]["gain"] = 1.4
        self.assertEqual(self.req("/api/profile", {"game": "wrc", "profile": prof})[0], 200)
        self.assertAlmostEqual(self.req("/api/profile?game=wrc")[1]["profile"]["axes"]["roll"]["gain"], 1.4)


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


if __name__ == "__main__":
    unittest.main()


class Icons(unittest.TestCase):
    def test_png_encoder(self):
        from vektor.platform.icons import png_rgba
        import zlib as _z
        data = png_rgba(2, 1, bytes([255, 0, 0, 255, 0, 0, 255, 128]))
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IHDR", data)
        self.assertIn(b"IEND", data)

    def test_unknown_game_has_no_icon(self):
        from vektor.platform.icons import icon
        d = tempfile.mkdtemp()
        try:
            self.assertIsNone(icon("nope", d))
            got = icon("ac", d)                   # None unless AC is installed on this PC
            self.assertTrue(got is None or got.startswith(b"\x89PNG"))
        finally:
            shutil.rmtree(d)


class RigModel(unittest.TestCase):
    def test_rig_view_data(self):
        base = os.path.join(ROOT, "vektor", "ui", "assets")
        with open(os.path.join(base, "hex_cad.json")) as f:
            hexd = json.load(f)
        self.assertEqual(len(hexd["legs"]), 6)
        self.assertGreaterEqual(len(hexd["top_outline"]), 6)     # the real top plate shape
        for L in hexd["legs"]:
            self.assertTrue(150 < L["arm_len"] < 200, L)
            self.assertTrue(300 < L["rod_len"] < 340, L)


class RigConfig(unittest.TestCase):
    def test_layout_spacing(self):
        from vektor.core import rigs_config as RC
        lay = RC.clean_sfx4_layout({"positions": {"fl": [300, 400], "rl": [300, -600]}, "mirror": True})
        self.assertEqual(lay["positions"]["fr"], [-300.0, 400.0])
        sp = RC.sfx4_spacing(lay)
        self.assertEqual((sp["length"], sp["width"]), (1000.0, 600.0))
        self.assertIsNone(sp["warning"])
        odd = RC.clean_sfx4_layout({"positions": {"fl": [300, 400], "fr": [-250, 400], "rl": [300, -600], "rr": [-300, -600]}, "mirror": False})
        self.assertIsNotNone(RC.sfx4_spacing(odd)["warning"])

    def test_hex_layout(self):
        from vektor.core import rigs_config as RC
        legs = RC.hex_legs(RC.HEX_PARAMS)
        self.assertEqual(len(legs), 6)
        for L in legs:
            d = math.dist(L["lower"], L["upper"])
            self.assertAlmostEqual(d, RC.HEX_PARAMS["rod_length"], delta=40)   # all tops share one height
        with self.assertRaises(ValueError):
            RC.hex_legs(dict(RC.HEX_PARAMS, rod_length=100))

    def test_custom_icon(self):
        from vektor.platform import icons
        d = tempfile.mkdtemp()
        try:
            png = icons.png_rgba(2, 2, bytes([255, 0, 0, 255]) * 4)
            src = os.path.join(d, "mine.png")
            with open(src, "wb") as f:
                f.write(png)
            self.assertEqual(icons.set_custom("acc", d, src), "png")
            self.assertEqual(icons.icon("acc", d), (png, "image/png"))       # your picture wins
            bad = os.path.join(d, "notes.txt")
            with open(bad, "w") as f:
                f.write("hello")
            with self.assertRaises(ValueError):
                icons.set_custom("acc", d, bad)
            icons.clear_custom("acc", d)
            self.assertIsNone(icons.custom_icon("acc", d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_online_icon(self):
        from vektor.platform import icons
        d = tempfile.mkdtemp()
        jpg = b"\xff\xd8\xff\xe0" + b"\0" * 64
        h = "ab" * 20
        calls = []

        def fake_get(url, timeout=5.0, limit=0):
            calls.append(url)
            if "steamcmd" in url:
                return json.dumps({"data": {"2288340": {"common": {"icon": h, "clienticon": "cd" * 20}}}}).encode()
            if url.endswith(h + ".jpg"):
                return jpg
            raise OSError("not found")
        real, root = icons._get, icons.steam_root
        icons._get, icons.steam_root = fake_get, (lambda: None)
        try:
            got = icons.icon("ace8", d, online=True)
            self.assertEqual(got, (jpg, "image/jpeg"))
            self.assertTrue(os.path.isfile(os.path.join(d, "ace8.jpg")))      # saved, so the next start is offline
            self.assertTrue(any("api.steamcmd.net/v1/info/2288340" in u for u in calls))
            n = len(calls)
            self.assertEqual(icons.icon("ace8", d, online=True), (jpg, "image/jpeg"))
            self.assertEqual(len(calls), n)
        finally:
            icons._get, icons.steam_root = real, root
            shutil.rmtree(d, ignore_errors=True)

    def test_hex_templates(self):
        from vektor.core import rigs_config as RC
        for key, t in RC.HEX_TEMPLATES.items():
            legs = RC.hex_legs(t["params"])
            self.assertEqual(len(legs), 6, key)
            self.assertEqual(RC.clean_hex_layout({"cockpit": t["cockpit"]})["cockpit"], t["cockpit"], key)   # within limits
            self.assertTrue(t["note"])
            tops = {round(L["upper"][1], 3) for L in legs}
            self.assertEqual(len(tops), 1, key)                    # flat top plate
            if t["params"]["type"] == "linear":
                for L in legs:
                    self.assertEqual(L["lower"], L["pivot"])        # no crank on a linear leg
        # 3-3: each pair of top joints meets in one corner
        legs = RC.hex_legs(RC.HEX_TEMPLATES["linear_33"]["params"])
        corners = {(round(L["upper"][0]), round(L["upper"][2])) for L in legs}
        self.assertEqual(len(corners), 3)
        # layouts saved before angles were used still load
        old = RC.clean_hex_layout({"preset": "custom", "params": {"base_radius": 352, "pair_gap": 156, "top_spread": 11.6}})
        self.assertAlmostEqual(old["params"]["base_angle"], 12.49, places=1)
        self.assertEqual(old["params"]["top_angle"], 11.6)
        self.assertEqual(RC.clean_hex_layout({"template": "nope"})["template"], "rotary_out")
        with self.assertRaises(ValueError):          # arms in with the pair too close together: the arms would cross
            RC.hex_legs(dict(RC.HEX_PARAMS, arm_dir="in"))

    def test_profiles(self):
        from vektor.core import rigs_config as RC
        d = tempfile.mkdtemp()
        try:
            st = RC.RigProfiles(d)
            self.assertEqual(st.names(), ["Default"])
            st.save("Garage rig", {"rig": "sfx4", "sfx4_config": {"travel": 100}})
            self.assertIn("Garage rig", st.names())
            self.assertEqual(st.get("Garage rig")["rig"], "sfx4")
            st.rename("Garage rig", "Garage")
            self.assertTrue(st.exists("Garage"))
            with self.assertRaises(ValueError):
                st.delete("Default")
            with self.assertRaises(ValueError):
                RC.safe_name("../evil")
            st.delete("Garage")
        finally:
            shutil.rmtree(d)

    def test_sfx4_no_reply(self):
        class Silent:
            def write(self, d): pass
            def read(self): return b""
            def close(self): pass
        r = SFX4Rig({})
        r.make_device = lambda port: Silent()
        r.open("COM9")
        r._opened -= 5
        r.poll(time.monotonic())
        self.assertTrue(r.no_reply)
