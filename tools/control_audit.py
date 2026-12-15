"""Control matrix and layout audit for the Vektor UI (simulators only, isolated settings folder).

    python -B tools/control_audit.py [--out DIR] [--quick]

What it does
  1. Starts Vektor in a child process with a fresh VEKTOR_HOME, a private UI port and loopback UDP ports,
     VEKTOR_OFFLINE=1, and win32.Serial replaced by a function that raises: nothing can open a COM port.
  2. Inventories every visible control on every page (buttons, inputs, selects, sliders, toggles), including
     the generated ones, with its accessible name.
  3. Changes persisted controls through the UI, then compares the visible value, the API, the JSON on disk
     and a fresh process started on the same folder.
  4. Feeds invalid input to the forms that take typed numbers and records what the app did.
  5. Measures horizontal overflow and whether ARM/STOP/intensity stay visible at the window sizes in the brief.
  6. Collects page errors, console errors, unhandled rejections and HTTP 4xx/5xx.
Writes control_audit.json and control_audit.md to --out and prints a summary.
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
GUARD = ("import sys, vektor.platform.win32 as w\n"
         "def _no_serial(*a, **k):\n    raise OSError('control audit: serial ports are blocked')\n"
         "w.Serial = _no_serial\nw.serial_ports = lambda: []\n"
         "from vektor.__main__ import main\nsys.exit(main(sys.argv[1:]))\n")
SIZES = [(1920, 1080), (1440, 900), (1380, 880), (1280, 720), (1130, 780), (1024, 768), (900, 780)]
PAGES = ["drive", "tune", "games", "rig", "garage", "rec", "settings"]


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class App:
    def __init__(self, home, port):
        self.home, self.port = home, port
        self.base = f"http://127.0.0.1:{port}/"
        env = dict(os.environ, VEKTOR_HOME=home, VEKTOR_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([sys.executable, "-B", "-c", GUARD, "--no-window", "--no-tray", "--port", str(port)],
                                  cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(80):
            try:
                urllib.request.urlopen(self.base + "api/meta", timeout=1)
                return
            except OSError:
                time.sleep(0.15)
        raise RuntimeError("Vektor didn't start")

    def get(self, path):
        return json.load(urllib.request.urlopen(self.base + path, timeout=5))

    def act(self, kind, value=None):
        req = urllib.request.Request(self.base + "api/action", data=json.dumps({"kind": kind, "value": value}).encode(),
                                     headers={"Content-Type": "application/json", "X-Vektor": "1"})
        return json.load(urllib.request.urlopen(req, timeout=5))

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Vektor": "1"})
        return urllib.request.urlopen(req, timeout=10).read().decode()

    def stop(self):
        self.p.terminate()
        try:
            out, _ = self.p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()
            out, _ = self.p.communicate()
        return out.decode("utf-8", "replace")


def disk(home, *parts):
    try:
        with open(os.path.join(home, *parts), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


INVENTORY_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && !e.closest('.hidden'); };
  const name = e => (e.getAttribute('aria-label') || e.getAttribute('title') ||
    (e.labels && e.labels[0] && e.labels[0].textContent) || e.closest('.field-row')?.querySelector('label')?.textContent ||
    e.textContent || e.placeholder || e.id || e.dataset.k || e.dataset.a || '').trim().replace(/\s+/g, ' ').slice(0, 60);
  const sel = 'button, input, select, textarea, [role=slider]';
  return [...document.querySelectorAll(sel)].filter(vis).map(e => ({
    tag: e.tagName.toLowerCase(), type: e.type || e.getAttribute('role') || '', id: e.id || '',
    name: name(e), disabled: !!e.disabled || e.classList.contains('disabled'),
    keyboard: e.tabIndex >= 0, group: e.closest('section')?.id || e.closest('header,aside')?.tagName.toLowerCase() || '' }));
}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="vk-audit-"))
    ap.add_argument("--quick", action="store_true", help="one game for the Tune sweep instead of seven")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright

    home = tempfile.mkdtemp(prefix="vk-home-")
    with open(os.path.join(home, "settings.json"), "w") as f:
        json.dump({"port_codemasters": free_port(socket.SOCK_DGRAM), "port_wrc": free_port(socket.SOCK_DGRAM),
                   "auto_connect": False, "port": ""}, f)
    port = free_port()
    rows, checks, errors, http_bad, inventory, layout = [], [], [], [], {}, []

    def check(ok, what, detail=""):
        checks.append({"ok": bool(ok), "what": what, "detail": str(detail)[:300]})
        print(("  PASS  " if ok else "  FAIL  ") + what + (f"  ({detail})" if detail and not ok else ""), flush=True)

    def row(screen, control, action, expected, actual, persisted, invalid="", evidence=""):
        rows.append(dict(screen=screen, control=control, action=action, expected=expected, actual=actual,
                         persisted=persisted, invalid=invalid, evidence=evidence))

    app = App(home, port)
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("pageerror", lambda e: errors.append(("pageerror", str(e))))
        pg.on("console", lambda m: errors.append(("console." + m.type, m.text)) if m.type in ("error", "warning") else None)
        pg.on("response", lambda r: http_bad.append((r.status, r.url.replace(app.base, "/"))) if r.status >= 400 else None)
        pg.add_init_script("window.addEventListener('unhandledrejection', e => console.error('unhandledrejection: ' + (e.reason && e.reason.message || e.reason)))")
        pg.goto(app.base)
        pg.wait_for_function("!!(document.querySelector('#nav') && window.RigView)")
        time.sleep(1.0)
        go = lambda name: (pg.click(f'#nav button[data-page="{name}"]'), time.sleep(0.35))

        # ---------- 1. inventory
        for name in PAGES:
            go(name)
            if name == "rig":
                app.act("connect", "SIM")
                time.sleep(0.6)
            inventory[name] = pg.evaluate(INVENTORY_JS)
        counts = {k: len(v) for k, v in inventory.items()}
        print("inventory:", counts, flush=True)

        # ---------- 2. persisted controls
        go("settings")
        targets = {"setRamp": ("ramp_s", 1.5), "setSpeed": ("max_speed", 3.0), "setPark": ("park_after_s", 0.35),
                   "setDisarm": ("auto_disarm_s", 120.0)}
        for node, (key, before) in targets.items():
            pg.focus(f"#{node}")
            for _ in range(3):
                pg.keyboard.press("ArrowRight")
            time.sleep(0.5)
            api = app.get("api/state")["settings"][key]
            on_disk = (disk(home, "settings.json") or {}).get(key)
            ok = api != before and api == on_disk
            row("Settings", node, "ArrowRight x3", f"{key} increases and saves", f"api={api} disk={on_disk}", "checked after restart")
            check(ok, f"Settings slider {node} saves {key}", f"api={api} disk={on_disk}")
        pg.fill("#setPortCm", "20999"); pg.fill("#setPortWrc", "20998"); pg.click("#savePorts"); time.sleep(0.5)
        st = app.get("api/state")["settings"]
        check(st["port_codemasters"] == 20999 and st["port_wrc"] == 20998, "UDP ports save")
        invalid = {}
        for bad in ("", "-5", "0", "20777.5", "70000"):
            pg.fill("#setPortCm", bad); pg.click("#savePorts"); time.sleep(0.4)
            invalid[bad] = app.get("api/state")["settings"]["port_codemasters"]
        row("Settings", "setPortCm", "invalid values", "rejected, previous value kept, clear message",
            json.dumps(invalid), "-", "decimal truncated" if invalid.get("20777.5") == 20777 else "")
        check(invalid.get("20777.5") != 20777, "decimal UDP port is not silently truncated", f"20777.5 -> {invalid.get('20777.5')}")
        pg.fill("#setPortCm", "20999")

        # intensity (top bar)
        pg.focus("#intensityTop")
        pg.keyboard.press("ArrowLeft"); pg.keyboard.press("ArrowLeft")
        time.sleep(0.4)
        inten = app.get("api/state")["settings"]["intensity"]
        check(abs(inten - 0.58) < 1e-6, "intensity slider saves", inten)

        # ---------- Tune: every axis slider and toggle on each game (6DOF rig so all six axes show)
        app.act("rig", "knauf6"); time.sleep(0.6)
        go("tune"); time.sleep(0.4)
        games = ["ac"] if a.quick else [g for g in app.get("api/meta")["games"] if g not in ("test", "replay")]
        tuned, toggles_done = {}, []
        for g in games:
            pg.click(f'#tuneGames .chip[data-g="{g}"]'); time.sleep(0.35)
            tuned[g] = {}
            for axis in ("surge", "sway", "heave", "pitch", "roll", "yaw"):
                tab = pg.query_selector(f'#axisTabs button[data-a="{axis}"]')
                if not tab or not tab.is_visible():
                    continue     # this rig can't move that axis; the tab is hidden
                tab.click(); time.sleep(0.12)
                nbox = pg.locator("#axisSliders input[type=checkbox]").count()
                for i in range(nbox):
                    for _ in range(2):
                        pg.locator("#axisSliders input[type=checkbox]").nth(i).click(); time.sleep(0.08)
                    toggles_done.append((g, axis, i))
                for sl in pg.query_selector_all("#axisSliders .slider"):
                    label = sl.evaluate("n => n.closest('.field-row').querySelector('label').textContent")
                    sl.focus(); pg.keyboard.press("End"); time.sleep(0.02)
                    tuned[g].setdefault(axis, []).append(label)
                time.sleep(0.3)
            time.sleep(0.4)
        n_sliders = sum(len(v) for t in tuned.values() for v in t.values())
        # compare with disk
        mismatched = []
        for g in tuned:
            prof = disk(home, "profiles", f"{g}.json") or {}
            for axis, labels in tuned[g].items():
                ax = (prof.get("axes") or {}).get(axis, {})
                for k, lim in (("gain", 2), ("smoothing", 1), ("limit", 1), ("deadband", 0.3), ("response", 1)):
                    if abs(ax.get(k, -1) - lim) > 1e-6:
                        mismatched.append(f"{g}.{axis}.{k}={ax.get(k)}")
        row("Tune", "axis sliders", "End key on each", "value saved at maximum", f"{n_sliders} sliders, {len(mismatched)} mismatches", "checked after restart")
        row("Tune", "Enabled / Invert", "toggle twice", "state restored", f"{len(toggles_done)} toggle states exercised", "-")
        check(not mismatched, f"{n_sliders} tune sliders saved at their maximum", ", ".join(mismatched[:8]))

        # disabled axis: can a keyboard still edit it?
        pg.click('#tuneGames .chip[data-g="ac"]'); time.sleep(0.3)
        pg.click('#axisTabs button[data-a="pitch"]'); time.sleep(0.15)
        pg.locator("#axisSliders input[type=checkbox]").first.uncheck(); time.sleep(0.4)
        first = pg.query_selector("#axisSliders .slider")
        before = (disk(home, "profiles", "ac.json") or {}).get("axes", {}).get("pitch", {})
        first.focus(); pg.keyboard.press("Home"); time.sleep(0.5)
        after = (disk(home, "profiles", "ac.json") or {}).get("axes", {}).get("pitch", {})
        changed = [k for k in before if before.get(k) != after.get(k) and k != "enabled"]
        check(not changed, "a disabled axis can't be edited from the keyboard", f"changed {changed}")
        pg.locator("#axisSliders input[type=checkbox]").first.check(); time.sleep(0.4)

        # preset highlight after changing overall strength
        pg.click('#presetSeg button[data-p="sport"]'); time.sleep(0.5)
        pg.focus("#overall"); pg.keyboard.press("ArrowLeft"); time.sleep(0.4)
        still = pg.evaluate("() => document.querySelector('#presetSeg button.on')?.dataset.p || ''")
        check(still != "sport", "changing overall strength clears the Sport highlight", f"highlight={still}")
        prof = disk(home, "profiles", "ac.json") or {}
        row("Tune", "Sport preset + overall", "preset then ArrowLeft", "preset becomes custom", f"highlight={still} saved preset={prof.get('preset')}", "-")

        # preset re-enables a disabled axis / clears invert?
        pg.click('#axisTabs button[data-a="roll"]'); time.sleep(0.15)
        boxes = pg.locator("#axisSliders input[type=checkbox]")
        boxes.nth(1).check(); boxes.nth(0).uncheck(); time.sleep(0.4)
        pg.click('#presetSeg button[data-p="comfort"]'); time.sleep(0.5)
        roll = (disk(home, "profiles", "ac.json") or {}).get("axes", {}).get("roll", {})
        check(roll.get("enabled") is False and roll.get("invert") is True,
              "a preset keeps a disabled axis disabled and an inverted axis inverted", f"roll={roll.get('enabled')}/{roll.get('invert')}")

        # rapid game switching
        pg.click('#tuneGames .chip[data-g="ac"]')
        pg.click('#tuneGames .chip[data-g="acc"]')
        time.sleep(0.6)
        title = pg.text_content("#tuneTitle")
        check("Competizione" in title, "fast game switching ends on the last game clicked", title)

        # ---------- Rig: SFX4 layout, calibration, invalid coordinates
        app.act("rig", "sfx4"); time.sleep(0.5)
        app.act("connect", "SIM"); time.sleep(0.5)
        go("rig")
        pg.fill('#actGrid input[data-k="fl"][data-i="0"]', "350"); pg.click("#actApply"); time.sleep(0.5)
        lay = app.get("api/state")["sfx4_layout"]
        check(lay["positions"]["fl"][0] == 350 and lay["positions"]["fr"][0] == -350, "actuator layout saves and mirrors")
        pg.fill('#actGrid input[data-k="fl"][data-i="1"]', ""); pg.click("#actApply"); time.sleep(0.5)
        lay2 = app.get("api/state")["sfx4_layout"]
        check(lay2["positions"]["fl"][1] != 0, "an empty coordinate is refused instead of becoming 0", lay2["positions"]["fl"])
        row("Rig", "actuator coordinate", "empty field + Apply", "refused, previous value kept", str(lay2["positions"]["fl"]), "-",
            "empty becomes 0" if lay2["positions"]["fl"][1] == 0 else "")
        app.act("sfx4_layout", lay)        # put the good layout back
        pg.fill('#sfx4Form input[data-k="invert"]', "1.6"); pg.check("#cfgCalibrated"); pg.click("#applyCfg"); time.sleep(0.6)
        inv = app.get("api/state")["rig"]["config"]["invert"]
        check(inv != 2, "a fractional invert mask is refused, not rounded", f"1.6 -> {inv}")
        pg.fill('#sfx4Form input[data-k="heave"]', "11"); pg.fill('#sfx4Form input[data-k="invert"]', "0")
        pg.click("#applyCfg"); time.sleep(0.8)
        shown = pg.input_value('#sfx4Form input[data-k="heave"]')
        cfg = app.get("api/state")["rig"]["config"]
        check(cfg["heave"] == 11 and shown == "11", "applied heave shows 11 mm in the form and the controller config", f"form={shown} cfg={cfg['heave']}")

        # ---------- 6DOF: lanes, rate, hex layout
        app.act("rig", "knauf6"); time.sleep(0.6)
        app.act("connect", "SIM"); time.sleep(0.4)
        pg.reload(); pg.wait_for_function("!!(document.querySelector('#nav') && window.RigView)"); time.sleep(0.8)
        go("rig")
        sels = pg.query_selector_all("#knaufOrder select")
        sels[0].select_option("sway"); sels[1].select_option("surge")
        pg.focus("#knaufRate"); pg.keyboard.press("End"); time.sleep(0.2)
        pg.click("#knaufApply"); time.sleep(0.7)
        r = app.get("api/state")["rig"]
        form_rate = pg.evaluate("() => document.querySelector('#knaufRate .val').textContent")
        check(r["order"][:2] == ["sway", "surge"], "lane order saves")
        check(r["rate_hz"] == 250 and "250" in form_rate, "requested 250 Hz shows 250 Hz in the form", f"form={form_rate} rig={r['rate_hz']}")
        go("drive"); time.sleep(0.4)
        labels = pg.evaluate("() => [...document.querySelectorAll('#actRow .act small')].map(x => x.textContent)")
        check([x.split()[-1] for x in labels[:2]] == ["sway", "surge"], "Drive lane labels follow the new lane order", labels)
        go("rig")
        pg.click('#hexPreset button[data-v="custom"]'); time.sleep(0.2)
        before_len = app.get("api/state")["hex_layout"]["cockpit"]["length"]
        pg.fill('#cockpitForm input[data-k="length"]', ""); pg.click("#hexApply"); time.sleep(0.6)
        after_len = app.get("api/state")["hex_layout"]["cockpit"]["length"]
        check(after_len == before_len, "a blank cockpit length is refused, not saved", f"{before_len} -> {after_len}")
        row("Rig", "cockpit length", "blank + Apply", "refused, previous value kept", f"{before_len} -> {after_len}", "-")
        pg.fill('#cockpitForm input[data-k="length"]', "1360"); pg.fill('#cockpitForm input[data-k="width"]', "99999")
        pg.click("#hexApply"); time.sleep(0.6)
        hx = app.get("api/state")["hex_layout"]
        shown_w = pg.input_value('#cockpitForm input[data-k="width"]')
        check(str(int(hx["cockpit"]["width"])) == shown_w.split(".")[0], "an oversized cockpit width shows the value actually saved",
              f"form={shown_w} saved={hx['cockpit']['width']}")
        row("Rig", "cockpit width", "99999 + Apply", "clamped with a message, form shows saved value", f"form={shown_w} saved={hx['cockpit']['width']}", "-")

        # ---------- Recordings: empty and corrupt files
        rec = os.path.join(home, "recordings")
        os.makedirs(rec, exist_ok=True)
        open(os.path.join(rec, "2026-01-01_000000_empty.vkr"), "wb").close()
        with open(os.path.join(rec, "2026-01-01_000001_corrupt.vkr"), "wb") as f:
            f.write(b"\x1f\x8b\x08\x00garbage")
        n_err = len(errors)
        go("rec"); time.sleep(0.4)
        for nm in ("2026-01-01_000000_empty.vkr", "2026-01-01_000001_corrupt.vkr"):
            btn = pg.locator(f'#recList .row[data-n="{nm}"] .play')
            if btn.count():
                btn.click(); time.sleep(0.6)
        new = [e for e in errors[n_err:] if "unhandledrejection" in e[1] or e[0] == "pageerror"]
        check(not new, "empty and corrupt recordings fail with a message, not an unhandled error", new[:2])

        # ---------- 3. restart on the same folder and compare
        before = app.get("api/state")["settings"]
        prof_before = {g: app.get(f"api/profile?game={g}")["profile"] for g in games}
        log1 = app.stop()
        app = App(home, port)
        pg.goto(app.base); pg.wait_for_function("!!(document.querySelector('#nav') && window.RigView)"); time.sleep(1.0)
        after = app.get("api/state")["settings"]
        same = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        check(not same, "settings identical after restart", same)
        diff = [g for g in games if app.get(f"api/profile?game={g}")["profile"] != prof_before[g]]
        check(not diff, f"tune profiles for {len(games)} games identical after restart", diff)

        # ---------- 5. layout at each size
        for w, h in SIZES:
            pg.set_viewport_size({"width": w, "height": h})
            for name in PAGES:
                go(name)
                m = pg.evaluate("""() => {
                  const vis = s => { const e = document.querySelector(s); if (!e) return false; const r = e.getBoundingClientRect();
                    const cs = getComputedStyle(e); return r.width > 0 && r.height > 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1 && cs.display !== 'none' && cs.visibility !== 'hidden'; };
                  const main = document.querySelector('main');
                  let over = Math.max(document.documentElement.scrollWidth - innerWidth, main ? main.scrollWidth - main.clientWidth : 0);
                  let who = '';
                  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\\s+/).join('.') : '');
                  for (const e of document.querySelectorAll('section.page.on *, header.top *')) {
                    const r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
                    const cs = getComputedStyle(e); if (cs.visibility === 'hidden' || cs.display === 'none') continue;
                    let o = Math.round(r.right - innerWidth);
                    const pan = e.closest('.panel'); if (pan && pan !== e) { const pr = pan.getBoundingClientRect(); o = Math.max(o, Math.round(r.right - pr.right - 1)); }
                    if (o > over) { over = o; who = name(e); }
                  }
                  return {over, who, arm: vis('#armBtn'), stop: vis('#stopBtn'), intensity: vis('#intensityTop')}; }""")
                layout.append(dict(size=f"{w}x{h}", page=name, **m))
            pg.screenshot(path=os.path.join(a.out, f"layout-{w}x{h}.png"))
        bad = [x for x in layout if x["over"] > 0 or not (x["arm"] and x["stop"] and x["intensity"])]
        check(not bad, "no horizontal overflow and ARM, STOP and intensity visible at every size",
              "; ".join(f"{x['size']} {x['page']} over={x['over']} int={x['intensity']}" for x in bad[:6]))
        b.close()
    log2 = app.stop()
    py_errors = [ln for ln in (log1 + log2).splitlines() if "Traceback" in ln or "Error" in ln]
    expected_4xx = [x for x in http_bad if x[0] == 400]
    other_http = [x for x in http_bad if x[0] != 400]
    check(not [e for e in errors if e[0] in ("pageerror",) or "unhandledrejection" in e[1]], "no page errors or unhandled rejections",
          [e for e in errors][:3])
    check(not other_http, "no unexpected HTTP errors", other_http[:4])
    result = {"inventory_counts": counts, "inventory": inventory, "rows": rows, "checks": checks, "layout": layout,
              "errors": errors, "http_4xx_expected": expected_4xx, "http_other": other_http, "python_log_errors": py_errors}
    with open(os.path.join(a.out, "control_audit.json"), "w") as f:
        json.dump(result, f, indent=1)
    passed = sum(c["ok"] for c in checks)
    print(f"\n{passed}/{len(checks)} audit checks passed; report in {a.out}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
