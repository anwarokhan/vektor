"""The in-game HUD window (Windows): a small, frameless, always-on-top panel showing overlay.html.

It opens the HUD page in its own Chrome or Edge app window (a separate browser profile), then turns that
window into a game-bar style panel:

  * the title bar and borders are removed (window styles) and anything the browser still draws around the
    page is cut away with a window region, so only the page shows, with rounded corners;
  * it is sized so the page area is exactly the chosen HUD size (scaled for the screen's DPI) and placed in
    a corner of the work area, or where you dragged it last;
  * it stays on top, out of the taskbar and Alt+Tab, never takes focus, is partly see-through and, unless
    you are moving it, ignores the mouse so clicks go to the game.

A small keeper thread re-applies the region and the topmost flag about once a second and follows the mouse
when you drag the panel (any time; with Ctrl held when clicks pass through to the game). Works over games in windowed or
borderless mode; exclusive full-screen games draw over every window, so there the OBS link or a second
screen is the way to see it. Display only: the page reads the same stream as the main window and sends
nothing; this module never touches motion.
"""
import ctypes as C
import os
import subprocess
import threading
import time

from . import native, window

TITLE = "Vektor HUD"            # overlay.html's <title>
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
# page size in CSS pixels for each preset and layout (the page scales its contents to fit)
SIZES = {"row": {"s": (300, 150), "m": (360, 180), "l": (440, 220)},
         "col": {"s": (210, 220), "m": (250, 270), "l": (310, 330)}}
MARGIN = 16                      # gap to the screen edge, CSS px
RADIUS = 12                      # corner radius, CSS px

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CAPTION, WS_THICKFRAME, WS_SYSMENU, WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0xC00000, 0x40000, 0x80000, 0x20000, 0x10000
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST, WS_EX_TOOLWINDOW = 0x80000, 0x20, 0x8, 0x80
WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x40000, 0x8000000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_NOZORDER = 0x1, 0x2, 0x10, 0x20, 0x4
HWND_TOPMOST = -1

_lock = threading.Lock()
_state = {"hwnd": None, "size": (360, 180), "corner": "top-right", "pos": None, "opacity": 0.85,
          "click": True, "move": False, "on_moved": None, "thread": None}


def size_for(layout, size):
    return SIZES.get(layout, SIZES["row"]).get(size, SIZES["row"]["m"])


def _api():
    from ctypes import wintypes as W
    u = C.WinDLL("user32", use_last_error=True)
    g = C.WinDLL("gdi32", use_last_error=True)
    proc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u.EnumWindows.argtypes = [proc, W.LPARAM]
    u.EnumChildWindows.argtypes = [W.HWND, proc, W.LPARAM]
    u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    u.IsWindowVisible.argtypes = [W.HWND]
    u.IsWindow.argtypes = [W.HWND]
    long_ptr = C.c_ssize_t
    u.GetWindowLongPtrW.restype = long_ptr
    u.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
    u.SetWindowLongPtrW.restype = long_ptr
    u.SetWindowLongPtrW.argtypes = [W.HWND, C.c_int, long_ptr]
    u.SetLayeredWindowAttributes.argtypes = [W.HWND, W.DWORD, W.BYTE, W.DWORD]
    u.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
    u.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
    u.SetWindowRgn.argtypes = [W.HWND, W.HRGN, W.BOOL]
    u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    u.ShowWindow.argtypes = [W.HWND, C.c_int]
    u.GetCursorPos.argtypes = [C.POINTER(W.POINT)]
    u.GetAsyncKeyState.argtypes = [C.c_int]
    u.GetAsyncKeyState.restype = C.c_short
    u.WindowFromPoint.argtypes = [W.POINT]
    u.WindowFromPoint.restype = W.HWND
    u.GetAncestor.argtypes = [W.HWND, W.UINT]
    u.GetAncestor.restype = W.HWND
    u.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
    u.MonitorFromWindow.restype = W.HMONITOR
    u.MonitorFromPoint.argtypes = [W.POINT, W.DWORD]
    u.MonitorFromPoint.restype = W.HMONITOR

    class MONITORINFO(C.Structure):
        _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]
    u.GetMonitorInfoW.argtypes = [W.HMONITOR, C.POINTER(MONITORINFO)]
    g.CreateRoundRectRgn.argtypes = [C.c_int] * 6
    g.CreateRoundRectRgn.restype = W.HRGN
    g.DeleteObject.argtypes = [W.HANDLE]
    return u, g, proc, W, MONITORINFO


def _signed(v):
    """32-bit style bits as the signed value the API returns and takes (WS_POPUP sets the top bit)."""
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >= 1 << 31 else v


def _dpi_aware():
    """Work in physical pixels on this thread (per-monitor v2), so sizes and positions match the screen."""
    try:
        C.windll.user32.SetThreadDpiAwarenessContext(C.c_void_p(-4))
    except (AttributeError, OSError):
        pass


def _dpi(hwnd):
    try:
        d = C.windll.user32.GetDpiForWindow(hwnd)
        return d if d else 96
    except (AttributeError, OSError):
        return 96


def find():
    if os.name != "nt":
        return None
    if native.ACTIVE is not None:                       # Vektor's own HUD window
        return native.ACTIVE.hud_hwnd
    u, _, proc, _, _ = _api()
    found = []

    def each(hwnd, _):
        if u.IsWindowVisible(hwnd):
            title, cls = C.create_unicode_buffer(64), C.create_unicode_buffer(64)
            u.GetWindowTextW(hwnd, title, 64)
            u.GetClassNameW(hwnd, cls, 64)
            if title.value == TITLE and cls.value.startswith("Chrome_WidgetWin"):
                found.append(hwnd)
                return False
        return True
    u.EnumWindows(proc(each), 0)
    return found[0] if found else None


def _rect(u, W, hwnd):
    r = W.RECT()
    u.GetWindowRect(hwnd, C.byref(r))
    return r.left, r.top, r.right, r.bottom


def _content(u, proc, W, hwnd):
    """Screen rectangle of the page itself (the browser's render widget), or None."""
    best = []

    def each(child, _):
        cls = C.create_unicode_buffer(64)
        u.GetClassNameW(child, cls, 64)
        if cls.value == "Chrome_RenderWidgetHostHWND" and u.IsWindowVisible(child):
            l, t, r, b = _rect(u, W, child)
            if r - l > 20 and b - t > 20:
                best.append((l, t, r, b))
        return True
    u.EnumChildWindows(hwnd, proc(each), 0)
    return max(best, key=lambda x: (x[2] - x[0]) * (x[3] - x[1])) if best else None


def _work_area(u, W, MI, hwnd=None, point=None):
    mi = MI()
    mi.cbSize = C.sizeof(MI)
    mon = u.MonitorFromPoint(W.POINT(*point), 2) if point else u.MonitorFromWindow(hwnd, 2)
    if not mon or not u.GetMonitorInfoW(mon, C.byref(mi)):
        return 0, 0, 1920, 1040
    w = mi.rcWork
    return w.left, w.top, w.right, w.bottom


def _apply(full=True):
    """Make the window a frameless, sized, placed and clipped panel. Called on open and by the keeper."""
    st = _state
    hwnd = st["hwnd"]
    u, g, proc, W, MI = _api()
    if not hwnd or not u.IsWindow(hwnd):
        return False
    style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
    want = (style & ~(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)) | WS_POPUP
    ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    want_ex = (ex | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
    through = st["click"] and not st["move"]
    layered = through or st["opacity"] < 0.995          # see-through or click-through need a layered window
    want_ex = (want_ex | WS_EX_LAYERED) if layered else (want_ex & ~WS_EX_LAYERED)
    want_ex = (want_ex | WS_EX_TRANSPARENT) if through else (want_ex & ~WS_EX_TRANSPARENT)
    changed = (want != style) or (want_ex != ex)
    if changed:
        u.SetWindowLongPtrW(hwnd, GWL_STYLE, _signed(want))
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, want_ex)
        if (ex & WS_EX_TOOLWINDOW) == 0 or (ex & WS_EX_APPWINDOW):
            u.ShowWindow(hwnd, 0)                       # SW_HIDE then show: the taskbar drops the button
            u.ShowWindow(hwnd, 4)                       # SW_SHOWNOACTIVATE
        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        time.sleep(0.15)                                # let the browser lay the page out again
    if layered:
        u.SetLayeredWindowAttributes(hwnd, 0, max(40, min(255, int(st["opacity"] * 255))), 0x2)     # LWA_ALPHA
    if full:
        dpi = _dpi(hwnd)
        k = dpi / 96.0
        cw, ch = (round(v * k) for v in st["size"])
        l, t, r, b = _rect(u, W, hwnd)
        c = _content(u, proc, W, hwnd) or (l, t, r, b)
        # grow or shrink the window so the page area is exactly cw x ch
        nw, nh = (r - l) + cw - (c[2] - c[0]), (b - t) + ch - (c[3] - c[1])
        offx, offy = c[0] - l, c[1] - t
        if st["pos"]:
            px, py = st["pos"]
            wl, wt, wr, wb = _work_area(u, W, MI, point=(px, py))
            px, py = max(wl, min(wr - cw, px)), max(wt, min(wb - ch, py))
        else:
            wl, wt, wr, wb = _work_area(u, W, MI, hwnd=hwnd)
            m = round(MARGIN * k)
            px = wl + m if "left" in st["corner"] else wr - cw - m
            py = wt + m if st["corner"].startswith("top") else wb - ch - m
        u.SetWindowPos(hwnd, HWND_TOPMOST, px - offx, py - offy, nw, nh, SWP_NOACTIVATE)
        time.sleep(0.05)
    _clip(u, g, proc, W, hwnd)
    u.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    return True


def _clip(u, g, proc, W, hwnd):
    """Show only the page: a rounded region around the render widget, in window coordinates."""
    l, t, _, _ = _rect(u, W, hwnd)
    c = _content(u, proc, W, hwnd)
    if not c:
        return
    rad = round(RADIUS * _dpi(hwnd) / 96.0) * 2
    key = (c[0] - l, c[1] - t, c[2] - l, c[3] - t, rad)
    if _state.get("clip") == key and time.monotonic() - _state.get("clip_at", 0) < 5:
        return                                           # unchanged; still re-applied every 5 s in case it was reset
    _state["clip_at"] = time.monotonic()
    rgn = g.CreateRoundRectRgn(key[0], key[1], key[2] + 1, key[3] + 1, rad, rad)
    if rgn and not u.SetWindowRgn(hwnd, rgn, True):
        g.DeleteObject(rgn)                              # on success the system owns the region
    else:
        _state["clip"] = key


def _keeper():
    """Keeps the panel styled and on top, and lets you drag it at any time: press on it and move. When
    click-through is on, hold Ctrl while dragging (plain clicks then go to the game underneath)."""
    _dpi_aware()
    u, g, proc, W, MI = _api()
    VK_LBUTTON, VK_CONTROL = 0x01, 0x11
    last_full = 0.0
    drag = None
    was_down = True                 # a press that started before the HUD opened is never a drag
    while True:
        with _lock:
            hwnd = _state["hwnd"]
            if not hwnd or not u.IsWindow(hwnd):
                _state["hwnd"] = None
                _state["thread"] = None
                return
            through = _state["click"] and not _state["move"]
        now = time.monotonic()
        try:
            pt = W.POINT()
            u.GetCursorPos(C.byref(pt))
            down = bool(u.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            if down and not was_down and drag is None:
                ctrl = bool(u.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                c = _content(u, proc, W, hwnd)
                if c and c[0] <= pt.x < c[2] and c[1] <= pt.y < c[3] and (ctrl or not through):
                    drag = (pt.x - c[0], pt.y - c[1], c[0] - _rect(u, W, hwnd)[0], c[1] - _rect(u, W, hwnd)[1])
            elif down and drag:
                with _lock:
                    _state["pos"] = (pt.x - drag[0], pt.y - drag[1])
                    u.SetWindowPos(hwnd, HWND_TOPMOST, _state["pos"][0] - drag[2], _state["pos"][1] - drag[3],
                                   0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
            elif not down and drag:
                drag = None
                with _lock:
                    _apply(full=True)                # keep it on screen
                cb = _state.get("on_moved")
                if cb:
                    try:
                        cb(list(_state["pos"]))
                    except Exception:   # noqa: BLE001 - saving the spot must never kill the keeper
                        pass
            was_down = down
            if drag is None and now - last_full > 1.2:
                with _lock:
                    _apply(full=False)
                last_full = now
        except OSError:
            pass
        time.sleep(0.012 if drag else 0.03)


def open_hud(url, profile_dir, opacity=0.85, clickthrough=True, corner="top-right", size=(360, 180), pos=None,
             on_moved=None):
    """Open (or restyle) the HUD window. Returns (ok, message)."""
    if os.name != "nt":
        return False, "The in-game window needs Windows. Use the OBS link, or open the HUD page in a browser."
    corner = corner if corner in CORNERS else "top-right"
    _dpi_aware()
    if native.ACTIVE is not None:
        hwnd = native.ACTIVE.open_hud(url, size)          # Vektor's own window; a new layout just reloads it
        if not hwnd:
            return False, "The HUD window didn't open. Try again."
    else:
        hwnd = _open_in_browser(url, profile_dir, size)
        if isinstance(hwnd, tuple):
            return hwnd
    with _lock:
        _state.update(hwnd=hwnd, size=tuple(size), corner=corner, pos=tuple(pos) if pos else None, url=url,
                      opacity=opacity, click=bool(clickthrough), on_moved=on_moved, clip=None)
        try:
            _apply(full=True)
        except OSError as e:
            return False, f"The HUD opened but couldn't be turned into an overlay: {e}"
        if not _state.get("thread"):
            t = threading.Thread(target=_keeper, name="vektor-hud", daemon=True)
            _state["thread"] = t
            t.start()
    return True, ("HUD on. Clicks pass through to the game; hold Ctrl and drag to move it." if clickthrough
                  else "HUD on. Drag it to move it.")


def _open_in_browser(url, profile_dir, size):
    """The fallback HUD: a Chrome or Edge app window. Returns its handle, or (False, message)."""
    hwnd = find()
    if hwnd and _state.get("url") not in (None, url):
        close_hud()                                     # a different layout or size: reopen with the new page
        time.sleep(0.6)
        hwnd = None
    if not hwnd:
        exe = window.find_browser()
        if not exe:
            return (False, "Chrome or Edge is needed for the HUD window.")
        w, h = size
        args = [exe, f"--app={url}", f"--user-data-dir={os.path.join(profile_dir, 'hud')}", f"--window-size={w + 16},{h + 40}",
                "--window-position=-32000,-32000", "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate", "--hide-scrollbars"]
        try:
            subprocess.Popen(args, creationflags=0x08000000, close_fds=True)
        except OSError as e:
            return (False, f"Couldn't open the HUD window: {e}")
        end = time.monotonic() + 8.0
        while time.monotonic() < end and not hwnd:
            time.sleep(0.2)
            hwnd = find()
        if not hwnd:
            return (False, "The HUD window didn't appear. It may have opened as a normal window; try again.")
        time.sleep(0.4)                                 # the page area appears a moment after the window
    return hwnd


def set_move(on):
    """Let the HUD be dragged (it takes the mouse while this is on), or lock it in place again."""
    with _lock:
        _state["move"] = bool(on)
        if _state["hwnd"]:
            try:
                _apply(full=False)
            except OSError:
                pass
        return _state["hwnd"] is not None


def is_open():
    try:
        return find() is not None
    except OSError:
        return False


def moving():
    return bool(_state["move"])


def close_hud():
    with _lock:
        _state["move"] = False
    if native.ACTIVE is not None:
        return native.ACTIVE.close_hud()
    hwnd = find()
    if not hwnd:
        return False
    u = _api()[0]
    u.PostMessageW(hwnd, 0x0010, 0, 0)          # WM_CLOSE
    return True
