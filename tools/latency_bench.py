"""Measure telemetry-to-output delay and CPU with a synthetic 60 Hz DiRT sender (simulators only).

    python -B tools/latency_bench.py [--trials 3] [--warmup 2.5] [--seconds 8] [--ui] [--json out.json]

Every run uses a fresh temporary VEKTOR_HOME, a private loopback UDP port, the built-in SIM controller
(real serial ports are blocked) and a separate sender process, so the sender doesn't share the engine's
interpreter lock. Each packet carries a sequence number in its game-time field; the sender logs its own
monotonic send times. A write "represents" a packet when it is the first rig frame sent while that packet's
sample is the engine's current sample. Packets replaced before any frame carried them are "superseded".

Delay here is input age at the first represented SIM write: socket, decode, engine tick, cueing and the
send schedule. It says nothing about physical actuator response.
"""
import argparse
import json
import os
import statistics
import struct
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

SENDER = r'''
import json, math, socket, struct, sys, time
port, seconds, out = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
log, seq, t0 = [], 0, time.monotonic()
nxt = t0
while time.monotonic() - t0 < seconds:
    seq += 1
    v = [0.0] * 66
    ph = 2 * math.pi * (time.monotonic() - t0) / 3.0
    v[0] = float(seq); v[7] = 30.0; v[34] = 0.6 * math.sin(ph); v[35] = 0.9 * math.cos(ph)
    v[14:17] = [0.0, 0.0, 1.0]; v[11:14] = [1.0, 0.0, 0.0]
    pkt = struct.pack("<66f", *v)
    log.append((seq, time.monotonic()))
    s.sendto(pkt, ("127.0.0.1", port))
    nxt += 1 / 60.0
    d = nxt - time.monotonic()
    if d > 0:
        time.sleep(d)
json.dump(log, open(out, "w"))
'''


def free_udp():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def rss_mb():
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, AttributeError):
        return float("nan")


def one_run(rig, rate, ui, warmup, seconds, page="drive"):
    from unittest.mock import patch
    from vektor.platform import win32
    from vektor.core.engine import Engine
    from vektor.core.settings import Settings
    from vektor.games import sources as S
    from test_vektor import CFG

    home = tempfile.mkdtemp(prefix="vk-bench-")
    port = free_udp()
    settings = Settings(home)
    settings.update(rig=rig, auto_connect=False, port="", port_codemasters=port, port_wrc=free_udp(),
                    intensity=1.0, ramp_s=0.3, knauf6={"rate_hz": rate} if rig == "knauf6" else {})
    stack = [patch.object(win32, "Serial", side_effect=AssertionError("SIM only")), patch.object(win32, "IS_WINDOWS", False)]
    for p in stack:
        p.start()
    try:
        e = Engine(settings)
        # tag decoded DiRT samples with the packet's sequence number
        orig = S.Sources._on_codemasters

        def tagged(self, data, now, _orig=orig):
            before = self.feeds["dirt2"].sample
            _orig(self, data, now)
            smp = self.feeds["dirt2"].sample
            if smp is not before and smp is not None and len(data) >= 4:
                smp.extra = dict(smp.extra or {}, seq=int(struct.unpack_from("<f", data, 0)[0]), rx=now)
        e.sources._on_codemasters = tagged.__get__(e.sources)
        e.sources.hub.handlers[port] = [e.sources._on_codemasters]
        e.start()
        e.do("connect", "SIM", wait=True)
        if rig == "sfx4":
            e.do("sfx4_config", dict(CFG, calibrated=True), wait=True)
            time.sleep(0.2)
            e.do("sfx4_reference", 50, wait=True)
            time.sleep(0.2)
        writes = []            # (monotonic, seq or None)
        real_send = e.rig.send

        def send(pose, _real=real_send):
            smp = e.sample
            writes.append((time.monotonic(), (smp.extra or {}).get("seq") if smp is not None else None))
            _real(pose)
        e.rig.send = send
        server = browser = pw = pg = None
        if ui:
            from vektor.server.http import Server
            import socket as _so
            _t = _so.socket(); _t.bind(("127.0.0.1", 0)); _p = _t.getsockname()[1]; _t.close()
            server = Server(e, _p)
            server.start()
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            browser = pw.chromium.launch(args=["--no-sandbox"])
            pg = browser.new_page(viewport={"width": 1440, "height": 900})
            pg.add_init_script("""
              window.__raf = 0; const _r = window.requestAnimationFrame.bind(window);
              window.requestAnimationFrame = cb => _r(t => { window.__raf++; cb(t); });
              window.__msgs = 0; window.__uniq = new Set(); const _ES = window.EventSource;
              window.EventSource = function (u) { const es = new _ES(u);
                es.addEventListener('message', ev => { window.__msgs++; try { window.__uniq.add(JSON.parse(ev.data).t); } catch (_) {} });
                return es; };
            """)
            pg.goto(server.url)
            pg.wait_for_function("window.RigView && document.querySelector('#nav')")
            pg.evaluate("""() => { const P = window.RigView.prototype, d = P.draw; window.__paint = 0; window.__drawMs = 0;
                P.draw = function () { const t = performance.now(); const r = d.apply(this, arguments);
                  if (r) { window.__paint++; window.__drawMs += performance.now() - t; } return r; }; }""")    # draw() returns true when it painted
            pg.click(f'#nav button[data-page="{page}"]')
        log = os.path.join(home, "sent.json")
        sender = subprocess.Popen([sys.executable, "-c", SENDER, str(port), str(warmup + seconds + 1.0), log])
        time.sleep(warmup / 2)
        e.do("arm", wait=True)
        time.sleep(warmup / 2)
        c0, t0, m0 = time.process_time(), time.monotonic(), rss_mb()
        w0 = len(writes)
        if pg:
            pg.evaluate("() => { window.__raf = 0; window.__msgs = 0; window.__uniq = new Set(); window.__paint = 0; window.__drawMs = 0; }")
        loops = []
        while time.monotonic() - t0 < seconds:
            time.sleep(0.5)
            loops.append(e.loop_hz)
        c1, t1, m1 = time.process_time(), time.monotonic(), rss_mb()
        page_stats = pg.evaluate("() => ({raf: window.__raf, msgs: window.__msgs, uniq: window.__uniq.size, paint: window.__paint, drawMs: window.__drawMs})") if pg else None
        state = e.state()
        sender.wait(10)
        sent = dict(json.load(open(log)))
        e.shutdown()
        if browser:
            browser.close()
            pw.stop()
        if server:
            server.stop()
    finally:
        for p in stack:
            p.stop()
    win = [(t, s) for t, s in writes[w0:] if t0 <= t <= t1]
    gaps = [b[0] - a[0] for a, b in zip(win, win[1:])]
    first, prev, repeated = {}, None, 0
    for t, s in win:
        if s is None:
            continue
        if s == prev:
            repeated += 1
        elif s not in first:
            first[s] = t
        prev = s
    lat = sorted((t - sent[s]) * 1000 for s, t in first.items() if s in sent)
    in_window = [s for s, ts in sent.items() if t0 <= ts <= t1 - 0.05]
    superseded = sum(1 for s in in_window if s not in first)
    period = 1.0 / (50 if rig == "sfx4" else max(20, min(250, rate)))
    dur = t1 - t0

    def pct(q):
        return lat[min(len(lat) - 1, int(q * len(lat)))] if lat else float("nan")
    out = {"rig": rig, "rate": rate, "ui": page if ui else "none",
           "state": state["safety"]["state"], "loop_hz": round(statistics.mean(loops), 2),
           "writes_per_s": round(len(win) / dur, 2), "sent_per_s": round(len(in_window) / dur, 2),
           "represented": len(first), "superseded": superseded, "repeated_writes": repeated,
           "median_ms": round(statistics.median(lat), 2) if lat else None, "p95_ms": round(pct(0.95), 2),
           "p99_ms": round(pct(0.99), 2), "worst_gap_ms": round(max(gaps) * 1000, 2) if gaps else None,
           "missed_deadlines": sum(1 for g in gaps if g > 1.5 * max(period, 0.01)),
           "cpu_pct_one_core": round(100 * (c1 - c0) / dur, 2), "rss_mb_start": round(m0, 1),
           "rss_mb_drift": round(m1 - m0, 2), "seconds": round(dur, 2), "warmup": warmup}
    if page_stats:
        out.update({"raf_per_s": round(page_stats["raf"] / dur, 1), "sse_msgs_per_s": round(page_stats["msgs"] / dur, 1),
                    "unique_snapshots_per_s": round(page_stats["uniq"] / dur, 1),
                    "rig_paints_per_s": round(page_stats["paint"] / dur, 1),
                    "draw_ms_per_paint": round(page_stats["drawMs"] / max(1, page_stats["paint"]), 3)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--warmup", type=float, default=2.5)
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--ui", action="store_true", help="also run with a headless Chromium on the Drive page")
    ap.add_argument("--pages", default="", help="extra UI pages to measure on SFX4, e.g. rig,tune")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    cases = [("sfx4", 50), ("knauf6", 100), ("knauf6", 250)]
    runs = []
    for trial in range(a.trials):
        order = cases if trial % 2 == 0 else list(reversed(cases))
        for rig, rate in order:
            for ui in ((False, True) if trial % 2 == 0 else (True, False)) if a.ui else (False,):
                r = one_run(rig, rate, ui, a.warmup, a.seconds)
                r["trial"] = trial + 1
                runs.append(r)
                print(json.dumps(r), flush=True)
        for extra in [x for x in a.pages.split(",") if x]:
            r = one_run("sfx4", 50, True, a.warmup, a.seconds, page=extra)
            r["trial"] = trial + 1
            runs.append(r)
            print(json.dumps(r), flush=True)
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"python": sys.version.split()[0], "platform": sys.platform, "cpus": os.cpu_count(), "runs": runs}, f, indent=1)


if __name__ == "__main__":
    main()
