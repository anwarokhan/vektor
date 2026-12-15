"""Theme checks and screenshots (simulators only, isolated settings).

    python -B tools/theme_check.py [--out DIR]

Selects every theme through the gallery, checks that nothing but the theme changes (no motion, the test
keeps running, rig settings untouched), that idle canvases repaint, that the choice survives a reload and
a restart, that a bad saved value falls back to Vektor and that rapid switching ends on the last click.
Writes a contact sheet of all themes and full screenshots of four of them.
"""
import argparse
import json
import os
import socket
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_audit import App, free_port  # noqa: E402

results = []


def check(ok, what, detail=""):
    results.append({"ok": bool(ok), "what": what, "detail": str(detail)[:300]})
    print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="vk-themes-"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    from PIL import Image
    home = tempfile.mkdtemp(prefix="vk-home-")
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"auto_connect": False, "port_codemasters": free_port(socket.SOCK_DGRAM),
                   "port_wrc": free_port(socket.SOCK_DGRAM), "port": ""}, f)
    port = free_port()
    app = App(home, port)
    app.act("rig", "knauf6"); app.act("connect", "SIM")
    app.act("test_signal", {"on": True, "axis": "all", "amplitude": 0.6, "period": 5})
    errors, tiles = [], []
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(app.base); pg.wait_for_function("!!window.RigView"); time.sleep(1.2)
        go = lambda n: (pg.click(f'#nav button[data-page="{n}"]'), time.sleep(0.35))
        meta = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vektor", "ui", "themes.json")))
        ids = [t["id"] for t in meta["themes"]]
        go("settings")
        rig_before = {k: v for k, v in app.get("api/state")["settings"].items()}
        test_before = app.get("api/state")["test"]
        for tid in ids:
            go("settings")
            pg.click(f'.theme-card[data-id="{tid}"]'); time.sleep(0.25)
            go("drive"); time.sleep(0.6)
            path = os.path.join(a.out, f"theme-{tid}.png")
            pg.screenshot(path=path)
            tiles.append((tid, path))
            if tid in ("vektor", "black-orange", "martini", "marlboro"):
                go("settings"); time.sleep(0.3)
                pg.screenshot(path=os.path.join(a.out, f"theme-{tid}-settings.png"))
        st = app.get("api/state")
        check(st["safety"]["state"] == "off", "selecting themes never arms or moves the rig", st["safety"]["state"])
        check(st["test"] == test_before, "the running test keeps going unchanged", st["test"])
        check(st["settings"] == rig_before, "rig and motion settings unchanged by 20 theme changes")
        # idle canvas repaint: stop the test so the view is still, then switch theme
        app.act("test_signal", {"on": False}); time.sleep(2.0)
        go("drive")
        h = lambda: pg.evaluate("() => { const d = document.getElementById('rigCanvas').toDataURL(); let h = 0; for (let i = 0; i < d.length; i += 7) h = (h * 31 + d.charCodeAt(i)) | 0; return h; }")
        h0 = h(); pg.evaluate("() => setTheme('copper')"); time.sleep(0.3); h1 = h()
        check(h0 != h1, "an idle rig view repaints in the new theme")
        # rapid switching ends on the last one, and survives reload and restart
        go("settings")
        for tid in ids[:10]:
            pg.click(f'.theme-card[data-id="{tid}"]')
        time.sleep(0.8)
        saved = json.load(open(os.path.join(home, "settings.json")))["ui_theme"]
        check(saved == ids[9], "rapid switching saves the last theme clicked", saved)
        pg.reload(); pg.wait_for_function("!!window.RigView"); time.sleep(0.4)
        check(pg.evaluate("() => document.documentElement.dataset.theme") == ids[9], "theme restored after a reload")
        app.stop()
        app = App(home, port)
        pg.goto(app.base); pg.wait_for_function("!!window.RigView")
        check(pg.evaluate("() => document.documentElement.dataset.theme") == ids[9], "theme restored after a restart")
        app.stop()
        cfg = json.load(open(os.path.join(home, "settings.json")))
        cfg["ui_theme"] = "theme-from-a-newer-version"
        json.dump(cfg, open(os.path.join(home, "settings.json"), "w"))
        app = App(home, port)
        pg.goto(app.base); pg.wait_for_function("!!window.RigView")
        check(pg.evaluate("() => document.documentElement.dataset.theme") == "vektor", "an unknown saved theme falls back to Vektor")
        # keyboard: arrow keys move through the gallery
        go("settings")
        pg.focus('.theme-card[aria-checked="true"]'); pg.keyboard.press("ArrowRight"); time.sleep(0.4)
        check(pg.evaluate("() => document.documentElement.dataset.theme") == ids[1], "arrow keys select the next theme")
        pg.click("#themeReset"); time.sleep(0.4)
        check(pg.evaluate("() => document.documentElement.dataset.theme") == "vektor", "Restore Vektor works")
        b.close()
    app.stop()
    check(not errors, "no page errors", errors[:3])
    # contact sheet, 5 x 4
    w, hgt = 480, 300
    sheet = Image.new("RGB", (5 * w, 4 * (hgt + 26)), (8, 8, 10))
    from PIL import ImageDraw
    d = ImageDraw.Draw(sheet)
    for i, (tid, path) in enumerate(tiles):
        im = Image.open(path).convert("RGB").resize((w, hgt))
        x, y = (i % 5) * w, (i // 5) * (hgt + 26)
        sheet.paste(im, (x, y + 26))
        d.text((x + 8, y + 7), next(t["name"] for t in meta["themes"] if t["id"] == tid), fill=(235, 235, 235))
    sheet.save(os.path.join(a.out, "themes-contact-sheet.png"))
    with open(os.path.join(a.out, "theme_check.json"), "w") as f:
        json.dump(results, f, indent=1)
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} theme checks passed; screenshots in {a.out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
