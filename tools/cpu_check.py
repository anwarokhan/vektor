"""Measure Vektor's own CPU use: idle (no game) and active (test signal into the SFX4 simulator, armed).
usage: python3 tools/cpu_check.py"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vektor.core.engine import Engine
from vektor.core.settings import Settings
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"))
from test_vektor import CFG

def measure(seconds):
    c0, t0 = time.process_time(), time.monotonic()
    time.sleep(seconds)
    return 100 * (time.process_time() - c0) / (time.monotonic() - t0)

s = Settings(tempfile.mkdtemp()); s.update(auto_connect=False)
e = Engine(s); e.start(); time.sleep(1)
print(f"idle:   {measure(10):.2f}% of one core, loop {e.loop_hz:.0f} Hz")
e.do("connect", "SIM", wait=True); e.do("sfx4_config", CFG, wait=True); time.sleep(0.3)
e.do("sfx4_reference", 50, wait=True); time.sleep(0.3)
e.do("test_signal", {"on": True, "axis": "all", "amplitude": 0.6, "period": 3}, wait=True); time.sleep(0.3)
e.do("arm", wait=True); time.sleep(1)
print(f"active: {measure(10):.2f}% of one core, loop {e.loop_hz:.0f} Hz, state {e.state()['safety']['state']}")
e.shutdown()
