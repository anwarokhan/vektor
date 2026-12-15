"""Windows-only check of the installed-style build's own windows (run by CI after PyInstaller).

Starts dist\\Vektor\\Vektor.exe with its window, then checks:
  * a window titled "Vektor" belongs to Vektor.exe (not chrome.exe or msedge.exe) and shows the page;
  * no Chrome or Edge browser process was started (msedgewebview2.exe, the WebView2 runtime, is expected);
  * closing the window hides it to the tray and /api/ui_show brings it back;
  * the HUD opens as Vektor's own frameless, topmost, tool window, not in the taskbar, and draws its page;
  * /api/app_quit closes everything, the HUD included.
Saves screenshots to the folder given as the first argument. Exit code 0 only if every check passes.
"""
import ctypes as C
import ctypes.wintypes as W
import json
import os
import subprocess
import sys
import time
import urllib.request

OUT = sys.argv[1] if len(sys.argv) > 1 else "gui-check"
os.makedirs(OUT, exist_ok=True)
EXE = os.path.abspath(os.path.join("dist", "Vektor", "Vektor.exe"))
PORT = 47561
BASE = f"http://127.0.0.1:{PORT}"
u = C.WinDLL("user32", use_last_error=True)
proc_t = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
u.EnumWindows.argtypes = [proc_t, W.LPARAM]
u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
u.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
u.GetWindowLongPtrW.restype = C.c_ssize_t
u.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
u.IsWindowVisible.argtypes = [W.HWND]
u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
results = []


def check(ok, what):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + what, flush=True)


def windows():
    found = []

    def each(h, _):
        t, c = C.create_unicode_buffer(256), C.create_unicode_buffer(256)
        u.GetWindowTextW(h, t, 256)
        u.GetClassNameW(h, c, 256)
        pid = W.DWORD()
        u.GetWindowThreadProcessId(h, C.byref(pid))
        if t.value in ("Vektor", "Vektor HUD"):
            found.append({"hwnd": h, "title": t.value, "cls": c.value, "pid": pid.value, "visible": bool(u.IsWindowVisible(h))})
        return True
    u.EnumWindows(proc_t(each), 0)
    return found


def processes():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    return [line.split('","')[0].strip('"').lower() for line in out.splitlines() if line]


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Vektor": "1"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def shot(hwnd, name):
    from PIL import ImageGrab, ImageStat
    r = W.RECT()
    u.GetWindowRect(hwnd, C.byref(r))
    img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
    img.save(os.path.join(OUT, name + ".png"))
    st = ImageStat.Stat(img.convert("L"))
    colours = len(set(img.convert("RGB").resize((64, 32)).getdata()))
    print(f"   {name}: {r.right - r.left}x{r.bottom - r.top} mean {st.mean[0]:.1f} stddev {st.stddev[0]:.1f} colours {colours}")
    return st.mean[0], st.stddev[0], colours


before = set(processes())
env = dict(os.environ, VEKTOR_HOME=os.path.join(os.environ.get("RUNNER_TEMP", "."), "vk-gui"), VEKTOR_OFFLINE="1")
p = subprocess.Popen([EXE, "--port", str(PORT)], env=env)
try:
    main = None
    for _ in range(60):
        time.sleep(0.5)
        main = next((w for w in windows() if w["title"] == "Vektor" and w["visible"]), None)
        if main:
            break
    check(main is not None, "Vektor opens its main window")
    if main:
        check(main["pid"] == p.pid, f"the main window belongs to Vektor.exe (class {main['cls']})")
        time.sleep(6)                                          # let the page draw
        m, sd, n = shot(main["hwnd"], "main-window")
        check(sd > 12 and n > 20, "the main window shows Vektor's page")
    new = set(processes()) - before
    print("   new processes:", sorted(new))
    check(not ({"chrome.exe", "msedge.exe"} & new), "no Chrome or Edge browser was started")
    check("msedgewebview2.exe" in new, "the page is drawn by the WebView2 runtime")
    if main:
        u.PostMessageW(main["hwnd"], 0x0010, 0, 0)            # WM_CLOSE: hides to the tray
        time.sleep(2)
        check(p.poll() is None, "closing the window keeps Vektor running in the tray")
        check(not any(w["title"] == "Vektor" and w["visible"] for w in windows()), "the closed window is hidden")
        post("/api/ui_show", {})
        time.sleep(2)
        check(any(w["title"] == "Vektor" and w["visible"] for w in windows()), "a second launch brings the window back")
    for clickthrough, opacity in ((False, 1.0), (True, 0.9)):
        r = post("/api/hud", {"on": True, "clickthrough": clickthrough, "opacity": opacity, "size": "m"})
        print("   HUD:", r.get("result"))
        time.sleep(5)
        hud = next((w for w in windows() if w["title"] == "Vektor HUD"), None)
        tag = f"click-through {clickthrough}, opacity {opacity}"
        check(hud is not None and hud["pid"] == p.pid, f"the HUD is Vektor's own window ({tag})")
        if hud:
            ex = u.GetWindowLongPtrW(hud["hwnd"], -20)
            style = u.GetWindowLongPtrW(hud["hwnd"], -16)
            check(ex & 0x8 and ex & 0x80 and not (style & 0xC00000), f"HUD is topmost, a tool window, with no title bar ({tag})")
            m, sd, n = shot(hud["hwnd"], f"hud-{'through' if clickthrough else 'solid'}")
            check(sd > 8 and n > 12, f"the HUD draws its page ({tag})")
    # changes apply to the open HUD without closing it: a bigger size and another corner
    hud = next((w for w in windows() if w["title"] == "Vektor HUD"), None)
    if hud:
        r0 = W.RECT(); u.GetWindowRect(hud["hwnd"], C.byref(r0))
        post("/api/hud", {"on": True, "clickthrough": False, "opacity": 1.0, "size": "l", "corner": "bottom-left"})
        time.sleep(3)
        hud2 = next((w for w in windows() if w["title"] == "Vektor HUD"), None)
        r1 = W.RECT()
        if hud2:
            u.GetWindowRect(hud2["hwnd"], C.byref(r1))
        print(f"   HUD before {r0.right - r0.left}x{r0.bottom - r0.top} at {r0.left},{r0.top}; after {r1.right - r1.left}x{r1.bottom - r1.top} at {r1.left},{r1.top}")
        check(hud2 is not None and hud2["hwnd"] == hud["hwnd"], "changing the HUD's settings keeps the same window open")
        check(hud2 is not None and (r1.right - r1.left) > (r0.right - r0.left) and r1.left < r0.left, "the open HUD takes the new size and corner")
    post("/api/app_quit", {})
    for _ in range(40):
        if p.poll() is not None:
            break
        time.sleep(0.25)
    check(p.poll() is not None, "Quit closes Vektor")
    check(not windows(), "Quit closes the main window and the HUD")
finally:
    if p.poll() is None:
        p.kill()
print(f"{sum(results)}/{len(results)} GUI checks passed")
sys.exit(0 if all(results) else 1)
