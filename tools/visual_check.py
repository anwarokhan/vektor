"""Acceptance checks for the rig view (simulators only, isolated settings, nothing armed).

    python -B tools/visual_check.py [--out DIR]

Checks that the drawing moves while a disarmed preview keeps the output at zero, that the screen-only
preview posts nothing, that camera and display controls never change engine output or settings, that the
view says which pose it shows, recovers after page changes and resizes, and freezes with a clear label
when the stream is lost. Saves neutral, peak, magnified and per-view screenshots for both rig types.
"""
import argparse
import json
import os
import sys
import tempfile
import time
import socket

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_audit import App, free_port  # noqa: E402

results = []


def check(ok, what, detail=""):
    results.append({"ok": bool(ok), "what": what, "detail": str(detail)[:300]})
    print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="vk-visual-"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    home = tempfile.mkdtemp(prefix="vk-home-")
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"auto_connect": False, "port_codemasters": free_port(socket.SOCK_DGRAM),
                   "port_wrc": free_port(socket.SOCK_DGRAM), "port": ""}, f)
    app = App(home, free_port())
    posts, errors, timing = [], [], {}
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(app.base)
        pg.wait_for_function("!!window.RigView")
        time.sleep(1.0)
        go = lambda name: (pg.click(f'#nav button[data-page="{name}"]'), time.sleep(0.4))
        canvas_hash = lambda cid: pg.evaluate(f"() => {{ const d = document.getElementById('{cid}').toDataURL(); let h = 0; for (let i = 0; i < d.length; i += 7) h = (h * 31 + d.charCodeAt(i)) | 0; return h; }}")
        badge = lambda cid: pg.evaluate(f"() => document.getElementById('{cid}').parentElement.querySelector('.vz-badge').textContent")
        shoot = lambda name: pg.locator("#rigCanvas").screenshot(path=os.path.join(a.out, name + ".png"))

        for kind in ("sfx4", "knauf6"):
            app.act("rig", kind); time.sleep(0.4)
            app.act("connect", "SIM"); time.sleep(0.5)
            go("drive"); time.sleep(0.5)
            check(any(w in badge("rigCanvas") for w in ("IDLE", "NEUTRAL")), f"{kind}: idle view says it is neutral", badge("rigCanvas"))
            shoot(f"{kind}-neutral")
            app.act("test_signal", {"on": True, "axis": "pitch", "amplitude": 0.9, "period": 2.0}); time.sleep(1.2)
            check("PREVIEW" in badge("rigCanvas"), f"{kind}: disarmed test is labelled as a preview", badge("rigCanvas"))
            hashes, outs = [], []
            for _ in range(4):
                hashes.append(canvas_hash("rigCanvas"))
                outs.append(max(abs(v) for v in app.get("api/state")["out"].values()))
                time.sleep(0.23)
            check(len(set(hashes)) >= 3, f"{kind}: the drawing moves frame to frame", hashes)
            check(max(outs) == 0, f"{kind}: output stays at zero while the drawing previews", outs)
            # peak frame: wait until the preview pitch is near its peak
            end = time.time() + 3
            while time.time() < end:
                t = app.get("api/state")["target"]["pitch"]
                if abs(t) > 0.5:
                    break
                time.sleep(0.03)
            time.sleep(0.06)
            shoot(f"{kind}-peak")
            check(pg.evaluate("() => window.RigView.gpu().webgl"), f"{kind}: the rig is drawn with a depth buffer (WebGL)")
            if kind == "sfx4":
                # each actuator is bolted to the frame: the rod exit and the mount plate keep the same distance in every
                # pose, and the rod always reaches the floor
                gaps, tips = [], []
                for _ in range(6):
                    j = pg.evaluate("() => rigViews.rigCanvas.joints.map(q => [Math.hypot(q.exit[0] - q.plate[0], q.exit[1] - q.plate[1], q.exit[2] - q.plate[2]), q.tip[2]])")
                    gaps.append([round(g, 2) for g, _ in j]); tips += [t for _, t in j]
                    time.sleep(0.12)
                spread = max(max(c) - min(c) for c in zip(*gaps))
                check(spread < 0.5 and all(abs(t - 12) < 0.5 for t in tips), f"{kind}: actuators stay fixed to the frame as it moves",
                      f"gap spread {spread:.2f} mm, rod tips {min(tips):.1f}..{max(tips):.1f} mm")
            # display controls: no POSTs, no change to output or settings
            before_posts, before = len(posts), app.get("api/state")["settings"]
            tools = pg.locator("#rigCanvas").locator("xpath=..").locator(".vz-tool")
            names = [tools.nth(i).get_attribute("data-k") for i in range(tools.count())]
            seg = pg.locator("#rigCanvas").locator("xpath=..").locator(".vz-seg button")
            seg.nth(1).click(); time.sleep(0.15)
            shoot(f"{kind}-peak-scaled")
            seg.nth(0).click(); time.sleep(0.15)
            shoot(f"{kind}-peak-real")
            check(seg.nth(0).get_attribute("aria-pressed") == "true", f"{kind}: Real / Scaled switch shows which is on")
            for view in ("front", "side", "top", "iso"):
                tools.nth(names.index(view)).click(); time.sleep(0.25)
                if kind == "knauf6" or view != "iso":
                    shoot(f"{kind}-view-{view}")
            for k in ("labels", "labels", "cockpit"):
                tools.nth(names.index(k)).click(); time.sleep(0.15)
            shoot(f"{kind}-mechanism-only")
            tools.nth(names.index("cockpit")).click()
            pg.locator("#rigCanvas").hover(); pg.mouse.wheel(0, -300); time.sleep(0.2)
            box = pg.locator("#rigCanvas").bounding_box()
            pg.mouse.move(box["x"] + 200, box["y"] + 200); pg.mouse.down(); pg.mouse.move(box["x"] + 320, box["y"] + 240, steps=6); pg.mouse.up()
            tools.nth(names.index("fit")).click()
            after = app.get("api/state")["settings"]
            check(len(posts) == before_posts and before == after, f"{kind}: view controls post nothing and change no setting",
                  f"{len(posts) - before_posts} posts")
            # paint rate and cost while previewing
            pg.evaluate("() => { const P = window.RigView.prototype, d = P.draw; window.__orig = d; window.__n = 0; window.__ms = 0; window.__copy = 0; P.draw = function () { const t = performance.now(); const r = d.apply(this, arguments); if (r) { window.__n++; window.__ms += performance.now() - t; window.__copy += this.copyMs || 0; } return r; }; }")
            time.sleep(3.0)
            n, ms, copy, gpu = pg.evaluate("() => [window.__n, window.__ms, window.__copy, window.RigView.gpu()]")
            per, own = ms / max(1, n), (ms - copy) / max(1, n)
            timing[kind] = {"paints_per_s": round(n / 3.0, 1), "ms_per_paint": round(per, 2), "ms_own": round(own, 2), "gpu": gpu}
            if gpu.get("soft"):
                # no graphics card here (a headless browser or a CI runner): the browser draws WebGL in software, and
                # that time shows up when the picture is copied. Vektor's own work per paint must still be small.
                check(n > 30 and own < 8 and per < 80, f"{kind}: {n / 3:.0f} paints/s, {own:.2f} ms of Vektor's own work each ({per:.0f} ms with software WebGL)")
            else:
                check(n > 30 and per < 8, f"{kind}: {n / 3:.0f} paints/s at {per:.2f} ms each")
            pg.evaluate("() => { window.RigView.prototype.draw = window.__orig; }")
            app.act("test_signal", {"on": False}); time.sleep(1.5)

            # screen-only preview on the Rig page
            go("rig")
            pg.locator("#rigCanvas2").scroll_into_view_if_needed()
            before_posts = len(posts)
            pg.click("#demoBtn"); time.sleep(0.3)
            check("SCREEN PREVIEW" in badge("rigCanvas2"), f"{kind}: screen preview is labelled", badge("rigCanvas2"))
            h1 = canvas_hash("rigCanvas2"); time.sleep(0.35); h2 = canvas_hash("rigCanvas2")
            check(h1 != h2, f"{kind}: screen preview moves the drawing")
            check(len(posts) == before_posts, f"{kind}: screen preview posts nothing", posts[before_posts:])
            check(max(abs(v) for v in app.get("api/state")["out"].values()) == 0, f"{kind}: screen preview leaves output at zero")
            app.act("test_signal", {"on": True, "axis": "roll", "amplitude": 0.3, "period": 3}); time.sleep(0.6)
            check("SCREEN PREVIEW" not in badge("rigCanvas2"), f"{kind}: a real test cancels the screen preview", badge("rigCanvas2"))
            app.act("test_signal", {"on": False}); time.sleep(0.4)
            # page change and resize
            go("tune"); go("drive")
            pg.set_viewport_size({"width": 1024, "height": 768}); time.sleep(0.5)
            w = pg.evaluate("() => document.getElementById('rigCanvas').width")
            pg.set_viewport_size({"width": 1440, "height": 900}); time.sleep(0.5)
            w2 = pg.evaluate("() => document.getElementById('rigCanvas').width")
            check(w != w2 and w > 0, f"{kind}: the view follows a resize", f"{w} -> {w2}")

        # lost stream: stop Vektor and the view must freeze with a clear label
        app.act("test_signal", {"on": True, "axis": "pitch", "amplitude": 0.9, "period": 2.0}); time.sleep(1.0)
        go("drive")
        app.stop()
        time.sleep(3.0)
        lab = badge("rigCanvas")
        h1 = canvas_hash("rigCanvas"); time.sleep(0.4); h2 = canvas_hash("rigCanvas")
        check("NO CONNECTION" in lab, "a lost stream is labelled", lab)
        check(h1 == h2, "a lost stream freezes the drawing instead of animating")
        pg.locator("#rigCanvas").screenshot(path=os.path.join(a.out, "lost-stream.png"))
        b.close()
    check(not errors, "no page errors", errors[:3])
    with open(os.path.join(a.out, "visual_check.json"), "w") as f:
        json.dump({"checks": results, "timing": timing}, f, indent=1)
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} visual checks passed; screenshots in {a.out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
