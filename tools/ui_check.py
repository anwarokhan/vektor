"""Click through every page and control of Vektor in a real browser and check the engine responds.

Starts its own Vektor (temporary settings folder, simulator rigs, fake DiRT telemetry), drives the UI
with Playwright and prints PASS/FAIL per check. Developer tool:
  pip install playwright && python -m playwright install chromium
  python tools/ui_check.py [--chrome PATH] [--shots DIR]
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
results = []


def check(ok, what, detail=""):
    results.append(bool(ok))
    print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--shots", default=None)
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    home = tempfile.mkdtemp()
    ui_port, cm_port = free_port(), free_port()
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"port_codemasters": cm_port, "port_wrc": free_port(), "auto_connect": False}, f)
    sys.path.insert(0, ROOT)
    from vektor.platform.icons import png_rgba
    os.makedirs(os.path.join(home, "icons", "custom"))
    with open(os.path.join(home, "icons", "custom", "acc.png"), "wb") as f:    # a logo you picked yourself
        f.write(png_rgba(8, 8, bytes([230, 60, 60, 255]) * 64))
    env = dict(os.environ, VEKTOR_HOME=home, VEKTOR_OFFLINE="1")     # deterministic: no artwork downloads
    app = subprocess.Popen([sys.executable, "-m", "vektor", "--no-window", "--no-tray", "--port", str(ui_port)],
                           cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{ui_port}/"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "api/meta", timeout=1); break
        except OSError:
            time.sleep(0.2)

    def state():
        return json.load(urllib.request.urlopen(base + "api/state", timeout=3))

    def wait_for(fn, timeout=6.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if fn(state()):
                    return True
            except Exception:
                pass
            time.sleep(0.15)
        return False

    feeder = None
    errors, bad = [], []
    try:
        with sync_playwright() as p:
            kw = {"args": ["--no-sandbox"]}
            if a.chrome:
                kw["executable_path"] = a.chrome
            b = p.chromium.launch(**kw)
            pg = b.new_page(viewport={"width": 1400, "height": 900})
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            pg.on("response", lambda r: bad.append(f"{r.status} {r.url}") if r.status >= 400 and "/api/icon/" not in r.url else None)
            pg.goto(base)
            pg.wait_for_timeout(1500)
            nav = lambda name: (pg.click(f'nav button[data-page="{name}"]'), pg.wait_for_timeout(400))
            toast_text = lambda: " | ".join(pg.locator("#toasts .toast").all_inner_texts())
            shot = lambda n: pg.screenshot(path=os.path.join(a.shots, n + ".png")) if a.shots else None

            print("Drive page")
            check(pg.locator("#rigCanvas").count() == 1, "rig view canvas present")
            check(pg.locator("#statePill").inner_text() == "DISARMED", "starts disarmed")
            check(pg.locator("#armBtn").is_disabled(), "ARM disabled with no rig connected")

            print("Rig page: connect + calibrate (SFX4 simulator)")
            nav("rig")
            pg.select_option("#portSelect", "SIM")
            pg.click("#connectBtn")
            check(wait_for(lambda s: s["rig"]["connected"] and s["rig"]["firmware"]), "connects to the simulator")
            pg.wait_for_timeout(300)
            check(pg.locator("#simBanner").is_visible(), "simulator banner shown")
            vals = {"travel": 100, "margin": 5, "center": 50, "pulses_per_mm": 200, "max_velocity": 20, "max_acceleration": 500,
                    "heave": 20, "roll": 5, "pitch": 5, "invert": 0}
            for k, v in vals.items():
                pg.fill(f'#sfx4Form input[data-k="{k}"]', str(v))
            pg.check("#cfgCalibrated")
            pg.click("#applyCfg")
            check(wait_for(lambda s: s["rig"]["configured"]), "calibration accepted by the controller")
            pg.click("#refBtn")
            check(wait_for(lambda s: s["rig"]["referenced"]), "reference accepted")

            print("Actuator layout")
            for k in ("fl", "rl"):
                pg.fill(f'#actGrid input[data-k="{k}"][data-i="0"]', "300")
                pg.dispatch_event(f'#actGrid input[data-k="{k}"][data-i="0"]', "input")
            check(pg.locator('#actGrid input[data-k="fr"][data-i="0"]').input_value() == "-300", "mirror fills the right side")
            pg.click("#actApply")
            check(wait_for(lambda s: s["sfx4_layout"]["positions"]["fl"][0] == 300 and s["sfx4_spacing"]["width"] == 600), "layout saved, width 600")
            pg.click("#applyCfg")
            check(wait_for(lambda s: s["rig"]["config"]["width"] == 600), "controller gets the new spacing")
            pg.click("#refBtn")      # new calibration clears the reference, as on the real controller
            check(wait_for(lambda s: s["rig"]["referenced"]), "reference again after new calibration")

            print("Test motion + ARM / DISARM / STOP")
            pg.click('#testAxis button[data-a="pitch"]')
            pg.click("#testBtn")
            check(wait_for(lambda s: s["test"] is not None and s["fresh"]), "test signal running")
            pg.click("#armBtn")
            check(wait_for(lambda s: s["safety"]["state"] == "live"), "ARM -> LIVE")
            check(wait_for(lambda s: abs(s["out"]["pitch"]) > 0.05, 5), "platform moves on pitch")
            shot("rig_live")
            pg.click("#armBtn")
            check(wait_for(lambda s: s["safety"]["state"] == "off", 8), "DISARM parks and stops")
            pg.click("#armBtn")
            check(wait_for(lambda s: s["safety"]["state"] == "live"), "re-arm")
            pg.click("#stopBtn")
            check(wait_for(lambda s: s["safety"]["state"] == "off" and not s["rig"]["armed"], 2), "STOP stops at once")
            check(wait_for(lambda s: s["test"] is None, 2), "STOP also ends the test signal")
            pg.click("#testBtn")
            check(wait_for(lambda s: s["test"] is not None and s["fresh"]), "test signal runs again")
            pg.wait_for_timeout(300)
            check(pg.locator("#stopTestTop").is_visible(), "Stop test button in the top bar while test runs")
            pg.click("#stopTestTop")
            check(wait_for(lambda s: s["test"] is None), "test signal stops from the top bar")
            pg.wait_for_timeout(300)
            check(not pg.locator("#stopTestTop").is_visible(), "top bar Stop test hides again")
            pg.click("#testBtn")
            wait_for(lambda s: s["test"] is not None and s["fresh"])
            pg.click("#armBtn")
            wait_for(lambda s: s["safety"]["state"] == "live")
            pg.keyboard.press("Escape")
            check(wait_for(lambda s: s["safety"]["state"] == "off" and s["test"] is None, 2), "Esc stops, test ends too")

            print("Intensity")
            pg.focus("#intensityTop")
            for _ in range(5):
                pg.keyboard.press("ArrowLeft")
            check(wait_for(lambda s: abs(s["settings"]["intensity"] - 0.55) < 0.011), "intensity slider -> 55%")

            print("Rig profiles")
            pg.fill("#rigProfName", "Garage SFX4")
            pg.click("#rigProfSaveAs")
            pg.wait_for_timeout(400)
            check(wait_for(lambda s: s["rig_profile"] == "Garage SFX4"), "save as new profile")
            pg.fill('#actGrid input[data-k="fl"][data-i="0"]', "250"); pg.dispatch_event('#actGrid input[data-k="fl"][data-i="0"]', "input")
            pg.click("#actApply")
            wait_for(lambda s: s["sfx4_layout"]["positions"]["fl"][0] == 250)
            pg.select_option("#rigProfSel", "Garage SFX4")
            pg.click("#rigProfLoad")
            check(wait_for(lambda s: s["sfx4_layout"]["positions"]["fl"][0] == 300), "load brings the saved layout back")
            pg.fill("#rigProfName", "Garage")
            pg.click("#rigProfRename")
            check(wait_for(lambda s: s["rig_profile"] == "Garage"), "rename")
            pg.click("#rigProfDelete"); pg.click("#rigProfDelete")
            check(wait_for(lambda s: s["rig_profile"] == "Default"), "delete (two clicks)")
            names = json.load(urllib.request.urlopen(base + "api/rigprofiles"))["names"]
            check(names == ["Default"], "only Default left", str(names))

            print("6DOF rig")
            check(not pg.locator('#testAxis button[data-a="surge"]').is_visible()
                  and pg.locator('#testAxis button[data-a="heave"]').is_visible(), "4DOF hides surge, sway and yaw")
            # preview while disarmed: the rig view follows what the rig would do
            pg.click('#testAxis button[data-a="pitch"]'); pg.click("#testBtn")
            check(wait_for(lambda s: abs(s["target"]["pitch"]) > 0.01 and s["target"]["surge"] == 0 and s["out"]["pitch"] == 0),
                  "preview pose while not armed (4DOF axes only)")
            pg.click("#testBtn"); wait_for(lambda s: s["test"] is None)
            pg.click('#rigSeg button[data-r="knauf6"]')
            check(wait_for(lambda s: s["rig"]["kind"] == "knauf6"), "switch to 6DOF hexapod")
            pg.wait_for_timeout(400)
            check(pg.locator("#hexPanel").is_visible() and not pg.locator("#sfx4Panel").is_visible(), "6DOF panels shown")
            check(pg.locator('#testAxis button[data-a="surge"]').is_visible(), "6DOF shows all six axes")
            pg.select_option("#portSelect", "SIM"); pg.click("#connectBtn")
            check(wait_for(lambda s: s["rig"]["connected"]), "6DOF simulator connected")
            pg.click('#hexPreset button[data-v="custom"]')
            check(pg.locator("#hexTemplate").is_visible(), "hexapod templates shown for custom")
            pg.select_option("#hexTemplate", "linear_63")
            pg.wait_for_timeout(200)
            check(not pg.locator("#hexArmRow").is_visible(), "crank arm options hidden for linear legs")
            pg.click("#hexApply")
            check(wait_for(lambda s: s["hex_layout"]["template"] == "linear_63" and s["hex_layout"]["params"]["type"] == "linear"),
                  "linear 6-3 template applied")
            pg.select_option("#hexTemplate", "rotary_desk")
            pg.wait_for_timeout(200)
            check(pg.input_value('#cockpitForm input[data-k="length"]') == "220" and "servo" in pg.inner_text("#hexTplNote"),
                  "template loads its typical cockpit too")
            pg.click('#hexType button[data-v="rotary"]')
            check(pg.input_value("#hexTemplate") == "custom", "editing switches to your own numbers")
            pg.click("#hexDefaults"); pg.wait_for_timeout(200)
            check(pg.input_value("#hexTemplate") == "rotary_desk", "Load defaults goes back to the template")
            pg.select_option("#hexTemplate", "rotary_out"); pg.wait_for_timeout(150)
            pg.click('#hexArmDir button[data-v="in"]'); pg.wait_for_timeout(200)
            check(pg.inner_text("#hexErr") == "", "arms flipped inward without crossing")
            pg.click("#hexApply")
            check(wait_for(lambda s: s["hex_layout"]["params"]["arm_dir"] == "in" and s["hex_layout"]["params"]["base_radius"] > 500),
                  "flipped arms keep their tips (motors move outward)")
            pg.select_option("#hexTemplate", "rotary_in")
            pg.fill('#cockpitForm input[data-k="length"]', "1500")
            pg.fill('#cockpitForm input[data-k="forward"]', "200")
            pg.click("#hexApply")
            check(wait_for(lambda s: s["hex_layout"]["preset"] == "custom" and s["hex_layout"]["cockpit"]["length"] == 1500
                           and s["hex_layout"]["params"]["arm_dir"] == "in"
                           and s["hex_layout"]["cockpit"]["forward"] == 200), "hexapod layout + cockpit size saved")
            pg.select_option('#knaufOrder select[data-i="0"]', "sway")
            pg.click("#knaufApply")
            pg.wait_for_timeout(300)
            check("different axis" in toast_text(), "duplicate lane order refused")
            pg.select_option('#knaufOrder select[data-i="0"]', "surge")
            pg.click("#knaufApply")
            check(wait_for(lambda s: s["rig"]["order"][0] == "surge"), "6DOF output applied")
            pg.click("#testBtn"); wait_for(lambda s: s["fresh"])
            pg.click("#armBtn")
            check(wait_for(lambda s: s["safety"]["state"] == "live" and s["rig"]["last_line"].endswith("X")), "6DOF streams lanes")
            shot("rig6_live")
            pg.click("#stopBtn"); pg.click("#testBtn")
            wait_for(lambda s: s["test"] is None)

            print("Games page")
            nav("games")
            check(pg.locator("#gameCards .card").count() == 7, "7 game cards")
            acc = pg.locator('.card[data-g="acc"]')
            check(acc.locator(".gicon img").count() == 1 and acc.locator(".img-btn").inner_text() == "Remove image", "your own ACC logo shown")
            shot("games")
            acc.locator(".img-btn").click()
            pg.wait_for_timeout(500)
            check(acc.locator(".img-btn").inner_text() == "Choose image" and not os.listdir(os.path.join(home, "icons", "custom")),
                  "own logo removed")
            pg.select_option("#gameSelect", "dirt2")
            check(wait_for(lambda s: s["settings"] and s["selected"] == "dirt2"), "source select")
            pg.select_option("#gameSelect", "auto")
            wait_for(lambda s: s["selected"] == "auto")
            feeder = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "fake_game.py"), "--port", str(cm_port), "--loop"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            check(wait_for(lambda s: s["game"] == "dirt2" and s["fresh"]), "fake DiRT feed picked up automatically")
            pg.wait_for_timeout(1500)
            check("RECEIVING" in pg.locator('.card[data-g="dirt2"] .tag').inner_text(), "DiRT card shows RECEIVING")
            pg.locator('.card[data-g="wrc"] .btn').click()
            pg.wait_for_timeout(500)
            check("WRC" in toast_text() or "config" in toast_text().lower(), "WRC setup reports a clear message here", toast_text())
            expected_bad = 1     # that WRC setup refusal

            print("Tune page")
            nav("tune")
            pg.click('#tuneGames .chip[data-g="dirt2"]'); pg.wait_for_timeout(400)
            pg.click('#presetSeg button[data-p="race"]'); pg.wait_for_timeout(400)
            prof = json.load(urllib.request.urlopen(base + "api/profile?game=dirt2"))["profile"]
            check(prof["preset"] == "race", "preset applied")
            pg.click('#axisTabs button[data-a="roll"]'); pg.wait_for_timeout(200)
            pg.locator("#axisSliders .slider").first.focus()
            for _ in range(10):
                pg.keyboard.press("ArrowRight")
            pg.wait_for_timeout(700)
            prof2 = json.load(urllib.request.urlopen(base + "api/profile?game=dirt2"))["profile"]
            check(prof2["axes"]["roll"]["sustained"] != prof["axes"]["roll"]["sustained"] and prof2["preset"] == "custom", "slider edit saved")
            pg.click("#resetProfile"); pg.wait_for_timeout(500)
            prof3 = json.load(urllib.request.urlopen(base + "api/profile?game=dirt2"))["profile"]
            check(prof3["preset"] == "sport", "reset to default")
            shot("tune")

            print("Recordings")
            nav("rec")
            pg.click("#recBtn")
            check(wait_for(lambda s: s["record"]["active"]), "recording started")
            pg.wait_for_timeout(2500)
            pg.click("#recBtn")
            check(wait_for(lambda s: not s["record"]["active"]), "recording stopped")
            pg.wait_for_timeout(600)
            check(pg.locator("#recList .row").count() == 1, "recording listed")
            feeder.terminate(); feeder.wait(); feeder = None
            pg.locator("#recList .row .play").click()
            check(wait_for(lambda s: s["replay"] is not None and s["game"] == "replay"), "replay running")
            pg.locator("#recList .row .play").click()
            check(wait_for(lambda s: s["replay"] is None), "replay stopped")
            pg.locator("#recList .row button", has_text="Delete").click()
            pg.wait_for_timeout(500)
            check(pg.locator("#recList .row").count() == 0, "recording deleted")

            print("Settings page")
            nav("settings")
            pg.focus("#setRamp")
            for _ in range(3):
                pg.keyboard.press("ArrowRight")
            check(wait_for(lambda s: abs(s["settings"]["ramp_s"] - 1.8) < 0.01), "fade time slider")
            pg.fill("#setPortWrc", "20791"); pg.click("#savePorts")
            check(wait_for(lambda s: s["settings"]["port_wrc"] == 20791), "telemetry ports saved")
            pg.click("#setMin + span")
            check(wait_for(lambda s: s["settings"]["start_minimized"] is True), "start in tray toggle")
            check("Anwar Khan" in pg.locator("#aboutKv").inner_text(), "Made by Anwar Khan")
            shot("settings")

            print("Disconnect")
            nav("rig")
            pg.click("#connectBtn")
            check(wait_for(lambda s: not s["rig"]["connected"]), "disconnect")
            check(not errors, "no page errors", "; ".join(errors[:5]))
            check(len(bad) == expected_bad, "no unexpected failed requests", "; ".join(bad[:5]))
            b.close()
    finally:
        if feeder:
            feeder.terminate()
        app.terminate()
        try:
            app.wait(5)
        except subprocess.TimeoutExpired:
            app.kill()
    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
