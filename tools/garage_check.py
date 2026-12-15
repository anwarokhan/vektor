"""Acceptance checks for the Garage and CAD import (simulator only, isolated settings, serial ports blocked).

    python -B tools/garage_check.py [--out DIR]

Imports synthetic STEP models through the page, reviews and saves them, watches a saved rig follow test
motion in the showroom while the output stays at zero, offers the default rig on start, switches rigs only
while disarmed (a switch to the other rig type disconnects first) and saves screenshots.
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
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
from control_audit import App, free_port  # noqa: E402
import cadgen  # noqa: E402

results = []


def check(ok, what, detail=""):
    results.append({"ok": bool(ok), "what": what, "detail": str(detail)[:300]})
    print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="vk-garage-"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    models = tempfile.mkdtemp(prefix="vk-models-")
    hex_path = os.path.join(models, "Hexapod rig.step")
    with open(hex_path, "w") as f:
        f.write(cadgen.hexapod()[0])
    sfx_path = os.path.join(models, "SFX rig.step")
    with open(sfx_path, "w") as f:
        f.write(cadgen.sfx4())
    stl_path = os.path.join(models, "mesh.stl")
    with open(stl_path, "w") as f:
        f.write("solid x\nendsolid x\n")

    from playwright.sync_api import sync_playwright
    home = tempfile.mkdtemp(prefix="vk-home-")
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"auto_connect": False, "port_codemasters": free_port(socket.SOCK_DGRAM),
                   "port_wrc": free_port(socket.SOCK_DGRAM), "port": "", "rig": "sfx4"}, f)
    app = App(home, free_port())
    errors = []
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(args=["--no-sandbox"])
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(app.base)
            pg.wait_for_function("!!window.Garage && !!window.RigView")
            time.sleep(0.8)
            pg.click('#nav button[data-page="garage"]')
            pg.wait_for_selector("#garageCards .gcard")
            check(pg.locator("#garageCards .gcard").count() == 1, "the Garage starts with your current rig")
            before = app.get("api/state")
            settings_before = {k: v for k, v in before["settings"].items()}

            def upload(path):
                pg.set_input_files("#cadFile", path)
                pg.wait_for_selector("#cadModal:not(.hidden)", timeout=60000)
                time.sleep(0.5)

            upload(hex_path)
            check("6DOF rotary" in pg.text_content("#cadTitle"), "a hexapod model is recognised", pg.text_content("#cadTitle"))
            check(pg.locator("#cadForward button").count() >= 2, "the review offers which way is forward")
            facts = pg.text_content("#cadFacts")
            check("320" in facts and "rod length" in facts, "the review shows the measured rod length", facts)
            pg.locator("#cadModal .modal-card").screenshot(path=os.path.join(a.out, "import-review-hex.png"))
            pg.locator("#cadForward button").nth(1).click()
            pg.fill("#cadName", "Hexapod A")
            pg.click("#cadSave")
            pg.wait_for_selector("#cadModal.hidden", state="attached")
            time.sleep(0.6)
            check(pg.locator("#garageCards .gcard").count() == 2, "saving adds a card")
            after = app.get("api/state")
            check(after["rig_profile"] == before["rig_profile"] and after["settings"] == settings_before,
                  "saving an import changes nothing about the rig in use", (after["rig_profile"], after["settings"]))

            upload(sfx_path)
            check("SFX4" in pg.text_content("#cadTitle"), "an SFX4 model is recognised", pg.text_content("#cadTitle"))
            check(not pg.locator("#cadStrokeRow").is_hidden(), "the SFX4 review asks for the stroke")
            pg.fill("#cadStroke", "150")
            pg.fill("#cadName", "SFX B")
            pg.locator("#cadModal .modal-card").screenshot(path=os.path.join(a.out, "import-review-sfx4.png"))
            pg.click("#cadSave")
            pg.wait_for_selector("#cadModal.hidden", state="attached")
            g = app.get("api/garage")
            sfx = {r["name"]: r for r in g["rigs"]}["SFX B"]["data"]
            check(sfx["sfx4_config"]["calibrated"] is False and sfx["sfx4_config"]["travel"] == 150,
                  "an imported SFX4 rig is saved uncalibrated with your stroke", sfx["sfx4_config"])

            upload(stl_path)
            check("STEP" in pg.text_content("#cadErr") and pg.is_disabled("#cadSave"), "a mesh file is explained, not imported",
                  pg.text_content("#cadErr"))
            pg.click("#cadCancel")

            # showroom: watch the imported hexapod follow test motion on the simulated SFX4, output at zero
            app.act("connect", "SIM"); time.sleep(0.5)
            pg.locator('#garageCards .gcard[data-n="Hexapod A"]').click()
            time.sleep(0.4)
            app.act("test_signal", {"on": True, "axis": "pitch", "amplitude": 0.8, "period": 2.0})
            time.sleep(1.0)
            hashes, outs = [], []
            for _ in range(5):
                hashes.append(pg.evaluate("() => { const d = document.getElementById('gdCanvas').toDataURL(); let h = 0; for (let i = 0; i < d.length; i += 7) h = (h * 31 + d.charCodeAt(i)) | 0; return h; }"))
                outs.append(max(abs(v) for v in app.get("api/state")["out"].values()))
                time.sleep(0.25)
            check(len(set(hashes)) >= 3, "the showroom rig moves with the test motion", hashes)
            check(max(outs) == 0, "watching never sends anything (output stays at zero)", outs)
            badge = pg.evaluate("() => document.querySelector('#gdCanvas').parentElement.querySelector('.vz-badge').textContent")
            check("DISPLAY ONLY" in badge, "the showroom says it is display only", badge)
            pg.screenshot(path=os.path.join(a.out, "garage-1440.png"))
            app.act("test_signal", {"on": False})

            # Use is offered only while disarmed (simulate an armed snapshot in the page; nothing is armed)
            dis = pg.evaluate("() => { const s = S.safety.state; S.safety.state = 'live'; Garage.refresh(); const d = document.getElementById('gdUse').disabled; S.safety.state = s; Garage.refresh(); return d; }")
            check(dis, "Use this rig is disabled while armed")

            # switching to the other rig type disconnects first, so the port never gets the other protocol
            pg.click("#gdUse")
            time.sleep(1.5)
            st = app.get("api/state")
            check(st["rig_profile"] == "Hexapod A" and st["rig"]["kind"] == "knauf6", "Use this rig switches rigs",
                  (st["rig_profile"], st["rig"]["kind"]))
            check(not st["rig"]["connected"] and not st["settings"]["auto_connect"],
                  "switching rig type disconnected the old port and turned off connect-on-start", st["rig"]["connected"])

            # styles: tailored to the rig in use, applied only while disarmed, undoable
            pg.click('#nav button[data-page="tune"]')
            time.sleep(0.6)
            prof_before = app.get("api/profile?game=ac")["profile"]
            pg.click("#openStyles")
            pg.wait_for_selector("#stGrid .st-card", timeout=60000)
            n = pg.locator("#stGrid .st-card").count()
            check(n >= 20, "about twenty styles for a car game", n)
            check("Tailored to" in pg.text_content("#stRig"), "the styles say which rig they're tailored to", pg.text_content("#stRig"))
            pg.locator('#stGrid .st-card[data-id="rally_gravel"]').click()
            check(pg.locator("#stChanges li").count() > 2, "picking a style shows what would change")
            dis = pg.evaluate("() => { const s = S.safety.state; S.safety.state = 'live'; document.querySelector('#stGrid .st-card.on').click(); const d = document.getElementById('stApply').disabled; S.safety.state = s; document.querySelector('#stGrid .st-card.on').click(); return d; }")
            check(dis, "applying a style is refused while armed")
            pg.locator("#styleModal .modal-card").screenshot(path=os.path.join(a.out, "styles.png"))
            pg.click("#stApply")
            time.sleep(0.6)
            now = app.get("api/profile?game=ac")["profile"]
            check(now["preset"] == "s:rally_gravel", "Apply saves the tailored profile for the game", now["preset"])
            pg.click("#undoStyle")
            time.sleep(0.6)
            check(app.get("api/profile?game=ac")["profile"] == prof_before, "Undo puts the previous profile back")
            pg.click("#openStyles")
            pg.wait_for_selector("#stGrid .st-card")
            pg.click("#stFit")
            time.sleep(1.5)
            check("fitted" in pg.text_content("#stName"), "Fit my tuning shows your own tuning sized to the rig", pg.text_content("#stName"))
            pg.click("#stClose")
            pg.click('#nav button[data-page="garage"]')
            time.sleep(0.6)
            pg.locator('#garageCards .gcard[data-n="SFX B"]').click()
            time.sleep(1.5)
            check("free stroke" in (pg.text_content("#gdTravel") or ""), "the Garage shows each rig's travel", pg.text_content("#gdTravel"))
            pg.click("#gdStyles")
            pg.wait_for_selector("#stGrid .st-card", timeout=60000)
            time.sleep(0.4)
            check(pg.is_disabled("#stApply") and "isn't in use" in pg.text_content("#stRig"),
                  "styles for a rig that isn't in use can be looked at, not applied")
            pg.click("#stClose")

            # default rig: offered on the next start, never switched by itself
            pg.locator('#garageCards .gcard[data-n="Default"]').click()
            pg.click("#gdDefault")
            time.sleep(0.4)
            check(app.get("api/state")["default_rig"] == "Default", "Make default remembers the rig")
            pg.reload()
            pg.wait_for_function("!!window.Garage")
            time.sleep(1.5)
            vis = pg.is_visible("#defaultRigBar")
            check(vis and "Default" in pg.text_content("#defaultRigText"), "the default rig is offered when Vektor opens on another")
            check(app.get("api/state")["rig_profile"] == "Hexapod A", "offering the default doesn't switch by itself")
            if vis:
                pg.click("#defaultRigNo")
            for w, h in ((1024, 768), (900, 780)):
                pg.set_viewport_size({"width": w, "height": h})
                pg.click('#nav button[data-page="garage"]')
                time.sleep(0.6)
                over = pg.evaluate("() => { const out = []; for (const e of document.querySelectorAll('#page-garage *')) { if (e.offsetParent && e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).overflowX === 'visible') out.push(e.id || e.className); } return out.slice(0, 5); }")
                check(not over and pg.evaluate("() => document.documentElement.scrollWidth <= innerWidth + 1"),
                      f"Garage fits at {w}×{h}", over)
                pg.screenshot(path=os.path.join(a.out, f"garage-{w}.png"))
            b.close()
    finally:
        app.stop()
    check(not errors, "no page errors", errors[:3])
    ok = sum(r["ok"] for r in results)
    print(f"\n{ok}/{len(results)} garage checks passed. Screenshots in {a.out}")
    with open(os.path.join(a.out, "garage_check.json"), "w") as f:
        json.dump(results, f, indent=1)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
