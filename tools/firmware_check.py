"""Drive the real SFX4 firmware (built for the PC by the SFX4 host harness, 'realtime' mode)
through Vektor's engine, the way the rig would see it.

usage: python3 tools/firmware_check.py <path to fw_1 binary> [sfx100]

"sfx100" runs at the stock SFX-100 numbers (100 pulses/mm, 100 mm/s, fast acceleration) to exercise the
firmware near its 10000 pulses/s limit.

Checks: handshake, calibration and reference, arm, 50 Hz frames from a live UDP game feed,
no rejected frames, pin-level pulse counts match the reported actuator positions, a clean
disarm, and that the firmware's own 250 ms watchdog stops it when Vektor is killed mid-motion.
"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from vektor.core.engine import Engine           # noqa: E402
from vektor.core.settings import Settings       # noqa: E402
from vektor.rigs import sfx4 as sfx4_mod        # noqa: E402
from test_vektor import CFG, dirt_packet, _free_udp_port   # noqa: E402

FW = sys.argv[1]
if len(sys.argv) > 2 and sys.argv[2] == "sfx100":
    CFG = dict(CFG, pulses_per_mm=100, max_velocity=100, max_acceleration=2000, heave=40, roll=8, pitch=8)
results = []


def check(ok, what):
    results.append(bool(ok))
    print(("  PASS  " if ok else "  FAIL  ") + what, flush=True)


class Firmware:
    def __init__(self):
        env = dict(os.environ, SFX4_NVS=os.path.join(tempfile.mkdtemp(), "nvs"))
        self.p = subprocess.Popen([FW, "realtime"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env)
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.summary = ""
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            chunk = os.read(self.p.stdout.fileno(), 4096)
            if not chunk:
                break
            with self.lock:
                self.buf.extend(chunk)

    def write(self, data):
        if isinstance(data, str):
            data = data.encode()
        try:
            self.p.stdin.write(data)
            self.p.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass

    def read(self):
        with self.lock:
            out = bytes(self.buf)
            self.buf.clear()
            return out

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            self.summary = self.p.stderr.read().decode().strip()
            self.p.wait(5)


devices = []


def fake_sim():
    d = Firmware()
    devices.append(d)
    return d


sfx4_mod.SFX4Rig.simulator = lambda self: fake_sim()

home = tempfile.mkdtemp()
port = _free_udp_port()
s = Settings(home)
s.update(port_codemasters=port, port_wrc=_free_udp_port(), auto_connect=False, ramp_s=0.5, intensity=1.0)
e = Engine(s)
e.start()
e.do("connect", "SIM", wait=True)
time.sleep(0.5)
st = e.state()
check("SFX4" in st["rig"]["firmware"], "handshake: " + st["rig"]["firmware"])
e.do("sfx4_config", CFG, wait=True)
time.sleep(0.4)
e.do("sfx4_reference", 50, wait=True)
time.sleep(0.6)
st = e.state()
check(st["rig"]["configured"] and st["rig"]["referenced"], "calibration and reference accepted")

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
stop = threading.Event()


def feed():
    t = 0.0
    while not stop.is_set():
        t += 0.016
        lon = -1.0 if (t % 4) < 2 else 0.8
        sock.sendto(dirt_packet(t=t, lon=lon, lat=0.6, speed=25, pitch_deg=2), ("127.0.0.1", port))
        time.sleep(0.016)


threading.Thread(target=feed, daemon=True).start()
time.sleep(0.5)
e.do("arm", wait=True)
time.sleep(4.0)
st = e.state()
dev = st["rig"]["device"]
check(st["safety"]["state"] == "live" and dev["armed"], "armed and live on the firmware")
check(dev["rejected"] == 0, f"firmware rejected {dev['rejected']} frames")
pos = dev["positions"]
check(max(pos) - min(pos) > 1.0, "actuators moving: " + " / ".join(f"{x:.2f}" for x in pos))
check(not any(t.startswith("ERR") for t in st["rig"]["log"]), "no ERR lines from the controller")

e.do("disarm")
for _ in range(80):
    time.sleep(0.1)
    if e.state()["safety"]["state"] == "off":
        break
time.sleep(0.4)
st = e.state()
check(st["safety"]["state"] == "off" and not st["rig"]["device"]["armed"], "ramped out and disarmed")
back = st["rig"]["device"]["positions"]
check(all(abs(x - 50) < 0.6 for x in back), "parked near neutral before stopping: " + " / ".join(f"{x:.2f}" for x in back))

# watchdog: arm again, then make Vektor go silent without sending !STOP
e.do("arm", wait=True)
time.sleep(1.5)
check(e.state()["rig"]["device"]["armed"], "re-armed")
e.rig.send = lambda pose: None          # frames stop, status polling continues
time.sleep(1.0)
st = e.state()
dev = st["rig"]["device"]
check(not dev["armed"], "firmware watchdog disarmed on its own: " + dev["reason"])
check(st["safety"]["state"] == "off", "Vektor noticed the controller stopped")
time.sleep(0.6)
final = e.state()["rig"]["device"]["positions"]
e.shutdown()
fw = devices[-1]
stop.set()
sock.close()
fw.close()
check(fw.summary != "", "firmware pin summary: " + fw.summary[:160])
# compare the pulses seen at the expander pins with the positions the firmware reported
import re
fields = dict(re.findall(r"(\w+)=(\S+)", fw.summary))
ppm, ref, vmax = CFG["pulses_per_mm"], 50.0, CFG["max_velocity"]
errs, rates = [], []
for i in range(4):
    up, down, _emitted, per_s = (int(x) for x in fields.get(f"p{i + 1}", "0/0/0/0").split("/"))
    errs.append(abs(ref + (up - down) / ppm - final[i]))
    rates.append(per_s)
check(all(x < 0.02 for x in errs), "net pulses match the reported positions: " +
      " / ".join(f"{err:.3f}" for err in errs) + " mm off")
check(max(rates) <= vmax * ppm + 1, f"step rate never above the limit: max {max(rates)}/s, limit {vmax * ppm:.0f}/s")
check(fields.get("unused_high") == "0" and fields.get("p56") == "0" and fields.get("rejected") == "0",
      "no pulses on unused pins and no rejected frames")
print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
