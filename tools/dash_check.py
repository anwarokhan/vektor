"""Acceptance checks for the Drive layout, session statistics, the HUD and the stream view.

    python -B tools/dash_check.py [--out DIR]

Simulator and isolated settings only; serial ports are blocked and nothing is armed. Data comes from the
synthetic demo lap replayed while disarmed.
"""
import argparse
import json
import os
import socket
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from control_audit import App, free_port  # noqa: E402

results = []


def check(ok, what, detail=""):
    results.append({"ok": bool(ok), "what": what, "detail": str(detail)[:300]})
    print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="vk-dash-"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    home = tempfile.mkdtemp(prefix="vk-home-")
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"auto_connect": False, "port_codemasters": free_port(socket.SOCK_DGRAM),
                   "port_wrc": free_port(socket.SOCK_DGRAM), "port": "", "rig": "sfx4"}, f)
    app = App(home, free_port())
    errors, posts = [], []
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(args=["--no-sandbox"])
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(app.base)
            pg.wait_for_function("() => !!window.Dash && typeof S !== \"undefined\" && !!S")
            time.sleep(0.8)
            n = pg.evaluate("() => document.querySelectorAll('#dash > [data-w]:not(.hidden)').length")
            check(n == 6, "the Drive page starts with six widgets", n)
            app.act("connect", "SIM"); time.sleep(0.4)
            name = json.loads(app.post("api/demo_lap", {}))["result"]
            check(name.endswith(".vkr") and "synthetic" in name, "the demo lap is written as a recording", name)
            app.act("replay", {"name": name})
            time.sleep(4.0)
            st = app.get("api/state")
            check(st["fresh"] and st["game"] == "replay", "the demo lap replays", (st["fresh"], st["game"]))
            check(max(abs(v) for v in st["out"].values()) == 0, "replaying while disarmed sends nothing", st["out"])
            check(st["perf"]["loop_hz"] >= 90, "the engine keeps its 100 Hz loop with statistics running", st["perf"])
            sess = app.get("api/session")
            check(sess["ok"] and sess["live"] and sess["live"]["top_speed_kmh"] > 50, "a live session is measured",
                  (sess.get("ok"), (sess.get("live") or {}).get("top_speed_kmh")))
            pg.wait_for_function("() => document.querySelector('#sessBox .sess-tiles') !== null", timeout=10000)
            check("Top speed" in pg.text_content("#sessBox"), "the Session widget shows the live session")
            vals = pg.evaluate("() => [...document.querySelectorAll('#valsBox .val b')].map(b => b.textContent)")
            check(sum(v != "—" for v in vals) >= 4, "live values show numbers", vals)
            time.sleep(1.0)
            pg.screenshot(path=os.path.join(a.out, "drive-1440.png"), full_page=True)

            # customize: move, hide, pick values, persist
            pg.click("#dashEdit")
            check(pg.locator(".dash-edit").count() == 6, "Customize shows controls on every widget")
            pg.locator('[data-w="session"] .dash-handle').focus()
            pg.keyboard.press("ArrowLeft")
            pg.locator('[data-w="gforce"] .dash-edit button', has_text="Hide").click()
            check("G-forces" in pg.text_content("#dashTray"), "a hidden widget can be added back from the tray")
            pg.locator("#valsPick label", has_text="Hardest acceleration").locator("input").check()
            pg.screenshot(path=os.path.join(a.out, "drive-customize.png"), full_page=True)
            pg.click("#dashEdit")
            time.sleep(0.8)
            d = app.get("api/state")["ui"]["dashboard"]
            check(d and "gforce" in d["hidden"] and d["order"].index("session") < d["order"].index("scope")
                  and "s_accel" in d["values"], "the layout is saved", d)
            check(app.get("api/state")["settings"]["intensity"] == st["settings"]["intensity"], "layout changes touch no motion setting")
            pg.reload()
            pg.wait_for_function("() => !!window.Dash && typeof S !== \"undefined\" && !!S")
            time.sleep(1.0)
            hidden = pg.evaluate("() => document.querySelector('[data-w=\"gforce\"]').classList.contains('hidden')")
            check(hidden, "the saved layout comes back after a reload")
            for w, h in ((1024, 768), (900, 780)):
                pg.set_viewport_size({"width": w, "height": h})
                time.sleep(0.5)
                check(pg.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"), f"Drive fits at {w}×{h}")
            pg.set_viewport_size({"width": 1440, "height": 900})

            # HUD setup
            pg.click("#hudBtn")
            time.sleep(1.5)
            check("mode=stream" in pg.input_value("#obsUrl"), "the OBS address is for the stream view", pg.input_value("#obsUrl"))
            frame = pg.frame_locator("#hudFrame")
            check(frame.locator(".ov-v").count() >= 4, "the HUD preview shows values")
            pg.locator("#hudModal .modal-card").screenshot(path=os.path.join(a.out, "hud-setup.png"))
            pg.click("#hudOpen")
            time.sleep(0.8)
            msg = pg.text_content("#hudMsg")
            check("Windows" in msg or "HUD on" in msg, "opening the HUD window answers clearly on any system", msg)
            pg.click("#hudClose")

            # stream view on its own, as OBS would load it
            ov = b.new_page(viewport={"width": 640, "height": 420})
            ov.on("request", lambda r: posts.append(r.url) if r.method != "GET" else None)
            ov.on("pageerror", lambda e: errors.append("overlay: " + str(e)))
            ov.goto(app.base + "overlay.html?mode=stream&show=rig,g,values&layout=row&scale=1.2&values=speed,g_long,g_lat,rig_pitch,rig_roll,s_brake")
            ov.wait_for_selector(".ov-v")
            time.sleep(1.5)
            bg = ov.evaluate("() => getComputedStyle(document.body).backgroundColor")
            check(bg in ("rgba(0, 0, 0, 0)", "transparent"), "the stream view has a transparent background", bg)
            hashes = []
            for _ in range(4):
                hashes.append(ov.evaluate("() => { const d = document.getElementById('ovRig').toDataURL(); let h = 0; for (let i = 0; i < d.length; i += 7) h = (h * 31 + d.charCodeAt(i)) | 0; return h; }"))
                time.sleep(0.3)
            check(len(set(hashes)) >= 3, "the rig moves in the stream view", hashes)
            check("PREVIEW" in ov.text_content("#ovTag"), "the stream view says it's a preview while disarmed", ov.text_content("#ovTag"))
            ov.screenshot(path=os.path.join(a.out, "stream-view.png"), omit_background=True)
            hud = b.new_page(viewport={"width": 380, "height": 300})
            hud.goto(app.base + "overlay.html?mode=hud&show=rig,g,values&layout=col")
            hud.wait_for_selector(".ov-v")
            time.sleep(1.2)
            hud.screenshot(path=os.path.join(a.out, "hud-window.png"))
            check(not posts, "the HUD and stream pages never send anything", posts[:3])
            app.act("replay", None)
            pg.click('#nav button[data-page="rec"]')
            time.sleep(0.8)
            check(pg.locator("#sessList").count() == 1, "the Sessions history is on the Recordings page")
            b.close()
    finally:
        app.stop()
    check(not errors, "no page errors", errors[:3])
    ok = sum(r["ok"] for r in results)
    print(f"\n{ok}/{len(results)} dashboard checks passed. Screenshots in {a.out}")
    with open(os.path.join(a.out, "dash_check.json"), "w") as f:
        json.dump(results, f, indent=1)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
