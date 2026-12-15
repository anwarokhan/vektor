"""Pretend to be a game so you can check Vektor and the rig without launching one.

Plays a short scripted drive (launch, braking, a slalom, bumps, a crest and landing, a long
corner, a downhill stop, then cruising) and sends it the same way the real game would.

usage (from the Vektor folder):
  python tools/fake_game.py                 DiRT Rally 2.0 packets to 127.0.0.1:20777, 40 s
  python tools/fake_game.py --game f1       F1 25 motion packets (port 20777)
  python tools/fake_game.py --game wrc      EA WRC packets (port 20790, Vektor's layout)
  python tools/fake_game.py --game ac       Assetto Corsa shared memory (Windows only)
  options: --seconds 60   --loop   --pause 25 (pause the "game" for 3 s at 25 s)   --gain 0.5

Leave Vektor's Source on Automatic (Games page) or pick the matching game.
"""
import argparse
import math
import os
import random
import socket
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from vektor.games import decoders as D     # noqa: E402

G = 9.80665
SCRIPT_LEN = 22.0


def drive(t, gain=1.0):
    """Scripted car state at time t (s): g-forces, attitude (deg), yaw rate (deg/s), speed (m/s), road."""
    t = t % SCRIPT_LEN
    lon = lat = vert = pitch = roll = yaw_rate = 0.0
    road = 0.0
    if t < 3:                                   # launch
        lon = 0.65
        speed = 6 + t * 9
    elif t < 4.5:                               # hard braking
        lon = -1.25
        speed = 33 - (t - 3) * 10
    elif t < 8:                                 # slalom
        ph = (t - 4.5) / 3.5 * 4 * math.pi
        lat = 1.0 * math.sin(ph)
        yaw_rate = 40 * math.sin(ph)              # turning right = positive, with the lateral g
        roll = 2.0 * math.sin(ph)                 # body leans out of the corner: right side up
        speed = 18
    elif t < 9:                                 # bumpy patch
        vert = 0.7 * math.sin((t - 8) * 2 * math.pi * 7)
        road = 0.8 * math.sin((t - 8) * 2 * math.pi * 11)
        speed = 20
    elif t < 11:                                # crest, airtime, landing
        u = t - 9
        pitch = 5 * math.sin(min(u, 0.8) / 0.8 * math.pi / 2) if u < 0.8 else 5 - (u - 0.8) * 8
        vert = -0.85 if 0.6 < u < 1.2 else (1.6 if 1.2 <= u < 1.45 else 0.0)
        speed = 24
    elif t < 14:                                # long right-hander
        u = (t - 11) / 3
        lat = 1.2 * math.sin(u * math.pi)
        yaw_rate = 35 * math.sin(u * math.pi)
        roll = 3.0 * math.sin(u * math.pi)
        speed = 22
    elif t < 16:                                # downhill stop
        lon = -1.4 if t < 15.2 else -0.3
        pitch = -3.5
        speed = max(2, 22 - (t - 14) * 12)
    else:                                       # cruise on a rough road
        lon = 0.1
        road = 0.35 * math.sin(t * 2 * math.pi * 9) + random.uniform(-0.1, 0.1)
        vert = 0.15 * math.sin(t * 2 * math.pi * 5)
        speed = 15
    g = gain
    return {"lon": lon * g, "lat": lat * g, "vert": vert * g, "pitch": pitch * g, "roll": roll * g,
            "yaw_rate": yaw_rate * g, "speed": speed, "road": road * g}


def frame_vectors(heading, pitch, roll):
    """Unit forward / right / up vectors in a y-up world for the given attitude (degrees)."""
    h, p, r = (math.radians(a) for a in (heading, pitch, roll))
    fwd = (math.sin(h) * math.cos(p), math.sin(p), math.cos(h) * math.cos(p))
    right = (math.cos(h) * math.cos(r), math.sin(r), -math.sin(h) * math.cos(r))
    up = (fwd[1] * right[2] - fwd[2] * right[1], fwd[2] * right[0] - fwd[0] * right[2], fwd[0] * right[1] - fwd[1] * right[0])
    up = tuple(-c for c in up) if up[1] < 0 else up
    return fwd, right, up


class Sim:
    def __init__(self):
        self.heading = 0.0
        self.vy = 0.0
        self.frame = 0
        self.t = 0.0

    def step(self, s, dt):
        self.t += dt
        self.frame += 1
        self.heading = (self.heading + s["yaw_rate"] * dt) % 360
        self.vy = self.vy * 0.9 + s["vert"] * G * dt


def dirt_packet(sim, s):
    v = [0.0] * 66
    v[0] = sim.t
    v[7] = s["speed"]
    v[9] = sim.vy
    fwd, right, _ = frame_vectors(sim.heading, s["pitch"], s["roll"])
    v[11:14] = right
    v[14:17] = fwd
    v[21:25] = [s["road"] * 0.25] * 4
    v[34] = s["lat"]
    v[35] = s["lon"]
    return struct.pack("<66f", *v)


def f1_packet(sim, s, player=0):
    head = D.F1_HEADER.pack(2025, 25, 1, 0, 1, 0, 0x5645_4B54, sim.t, sim.frame, sim.frame, player, 255)
    cars = bytearray(22 * D.F1_CAR.size)
    yaw = math.radians(sim.heading if sim.heading < 180 else sim.heading - 360)
    vals = [0.0, 0.0, 0.0, 0.0, 0.0, s["speed"], 0, 0, 32767, 32767, 0, 0,
            s["lat"], s["lon"], s["vert"], yaw, math.radians(s["pitch"]), math.radians(s["roll"])]
    D.F1_CAR.pack_into(cars, player * D.F1_CAR.size, *vals)
    return head + bytes(cars)


def wrc_packet(sim, s):
    fwd, right, up = frame_vectors(sim.heading, s["pitch"], s["roll"])
    left = tuple(-c for c in right)
    acc = tuple(G * (s["lon"] * f - s["lat"] * l + s["vert"] * u) for f, l, u in zip(fwd, left, up))
    vals = {"vehicle_speed": s["speed"]}
    for i, ax in enumerate("xyz"):
        vals["vehicle_velocity_" + ax] = fwd[i] * s["speed"]
        vals["vehicle_acceleration_" + ax] = acc[i]
        vals["vehicle_left_direction_" + ax] = left[i]
        vals["vehicle_forward_direction_" + ax] = fwd[i]
        vals["vehicle_up_direction_" + ax] = up[i]
    for w in ("bl", "br", "fl", "fr"):
        vals["vehicle_hub_velocity_" + w] = s["road"] * 0.2
    fmt = D.wrc_format(["float32"] * len(D.WRC_CHANNELS))
    return struct.pack(fmt, *[vals.get(c, 0.0) for c in D.WRC_CHANNELS])


class ACMemory:
    """Assetto Corsa's shared memory pages, created the way the game does (Windows only)."""

    def __init__(self):
        if os.name != "nt":
            raise SystemExit("The Assetto Corsa feed needs Windows (it uses shared memory). Try --game dirt2.")
        import mmap
        self.phys = mmap.mmap(-1, 1024, tagname="Local\\acpmf_physics")
        self.graph = mmap.mmap(-1, 1024, tagname="Local\\acpmf_graphics")
        self.susp = 0.0

    def write(self, sim, s, paused):
        p = bytearray(D.AC_PHYSICS_SIZE)
        struct.pack_into("<i", p, 0, sim.frame)
        struct.pack_into("<f", p, 28, s["speed"] * 3.6)
        struct.pack_into("<3f", p, 44, s["lat"], s["vert"], s["lon"])
        self.susp = 0.06 + s["road"] * 0.004
        struct.pack_into("<4f", p, 184, *[self.susp] * 4)
        struct.pack_into("<3f", p, 208, math.radians(sim.heading), math.radians(s["pitch"]), math.radians(s["roll"]))
        struct.pack_into("<3f", p, 296, 0.0, math.radians(s["yaw_rate"]), 0.0)
        self.phys.seek(0); self.phys.write(bytes(p))
        self.graph.seek(0); self.graph.write(struct.pack("<ii", sim.frame, 1 if paused else 2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", choices=["dirt2", "f1", "wrc", "ac"], default="dirt2")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int)
    ap.add_argument("--seconds", type=float, default=40.0)
    ap.add_argument("--loop", action="store_true", help="keep going until Ctrl+C")
    ap.add_argument("--rate", type=float, default=60.0)
    ap.add_argument("--gain", type=float, default=1.0, help="scale all forces (0.5 = gentler)")
    ap.add_argument("--pause", type=float, help="pretend to pause the game for 3 s at this time")
    a = ap.parse_args()
    port = a.port or (20790 if a.game == "wrc" else 20777)
    sock = None if a.game == "ac" else socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ac = ACMemory() if a.game == "ac" else None
    sim = Sim()
    dt = 1.0 / a.rate
    start = time.monotonic()
    nxt = start
    last_print = -1
    where = "shared memory" if ac else f"{a.host}:{port}"
    print(f"Sending a scripted {a.game} drive to {where} at {a.rate:.0f} Hz. Ctrl+C to stop.", flush=True)
    try:
        while True:
            now = time.monotonic()
            el = now - start
            if not a.loop and el > a.seconds:
                break
            paused = a.pause is not None and a.pause <= el < a.pause + 3
            s = drive(el, a.gain)
            if not paused:
                sim.step(s, dt)
                if a.game == "dirt2":
                    sock.sendto(dirt_packet(sim, s), (a.host, port))
                elif a.game == "f1":
                    sock.sendto(f1_packet(sim, s), (a.host, port))
                elif a.game == "wrc":
                    sock.sendto(wrc_packet(sim, s), (a.host, port))
            if ac:
                ac.write(sim, s, paused)
            sec = int(el)
            if sec != last_print:
                last_print = sec
                state = "paused" if paused else f"lon {s['lon']:+.2f} g  lat {s['lat']:+.2f} g  {s['speed'] * 3.6:5.0f} km/h"
                print(f"  {sec:3d} s  {state}", flush=True)
            nxt += dt
            time.sleep(max(0.0, nxt - time.monotonic()))
    except KeyboardInterrupt:
        pass
    print("Done.")


if __name__ == "__main__":
    main()
