"""Vektor's own windows: the main window and the in-game HUD, hosted inside Vektor itself (Windows).

The pages are drawn by Microsoft's WebView2 runtime, the web view component built into Windows 10 and 11
(the same one many desktop apps use), through pywebview. Vektor never starts Chrome or Edge for them: the
windows belong to Vektor.exe, carry its name and icon, and close when Vektor quits.

  * Main window: closing it hides it to the tray (Open in the tray menu brings it back); Quit closes all.
  * HUD: a frameless, always-on-top panel; overlay.py then sizes it, places it and makes it click-through.

If pywebview or the WebView2 runtime isn't available (running from source without `pip install pywebview`,
or a Windows install missing the runtime), Vektor falls back to its earlier app window in Chrome or Edge.
Everything here runs only on Windows; on other systems `available()` is False.
"""
import os
import sys
import threading
import time

TITLE = "Vektor"
HUD_TITLE = "Vektor HUD"
ACTIVE = None            # the running Shell, when Vektor's windows are native


def webview2_installed():
    """True if the Evergreen WebView2 runtime is registered (per machine or per user)."""
    if os.name != "nt":
        return False
    import winreg
    key = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node" + key[8:]),
                       (winreg.HKEY_LOCAL_MACHINE, key), (winreg.HKEY_CURRENT_USER, key)):
        try:
            with winreg.OpenKey(root, path) as k:
                v = winreg.QueryValueEx(k, "pv")[0]
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def available():
    if os.name != "nt" or os.environ.get("VEKTOR_BROWSER_WINDOW"):
        return False
    if not webview2_installed():
        print("WebView2 runtime not found; using the browser window.", file=sys.stderr)
        return False
    try:
        import webview  # noqa: F401  (pywebview)
        import clr_loader  # noqa: F401  (pythonnet's loader; the Windows backend needs it)
    except Exception as e:  # noqa: BLE001 - not installed, or its .NET bridge can't load
        print(f"pywebview isn't usable ({type(e).__name__}: {e}); using the browser window.", file=sys.stderr)
        return False
    return True


class Shell:
    """Owns the GUI thread (the main thread) while Vektor runs with native windows."""

    def __init__(self, url, storage, start_hidden, has_tray, on_quit):
        import webview
        self.webview = webview
        self.url, self.has_tray, self.on_quit = url, has_tray, on_quit
        self.storage = storage
        self.quitting = False
        self.hud = None
        self.hud_hwnd = None
        self.hud_url = None
        self._hud_ready = threading.Event()
        self._lock = threading.Lock()
        webview.settings["ALLOW_DOWNLOADS"] = True                  # exported rigs, recordings
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # help links open in your browser
        self.main = webview.create_window(TITLE, url, width=1400, height=880, min_size=(1000, 680),
                                          hidden=start_hidden, background_color="#070b14", text_select=True)
        self.main.events.closing += self._closing

    # ---- main window
    def _closing(self):
        if self.quitting or not self.has_tray:
            if not self.quitting:
                threading.Thread(target=self.quit, daemon=True).start()
            return True
        self.main.hide()                     # keep running in the tray, like closing the window always did
        return False

    def show_main(self):
        try:
            self.main.show()
            self.main.restore()
        except Exception:  # noqa: BLE001 - a window call during shutdown is harmless
            pass

    def run(self):
        """Block on the GUI loop until every window is closed (Quit)."""
        global ACTIVE
        ACTIVE = self
        os.makedirs(self.storage, exist_ok=True)
        try:
            self.webview.start(gui="edgechromium", private_mode=False, storage_path=self.storage, debug=False)
        finally:
            ACTIVE = None

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        try:
            self.on_quit()
        finally:
            for w in list(self.webview.windows):
                try:
                    w.destroy()
                except Exception:  # noqa: BLE001
                    pass

    # ---- HUD
    def open_hud(self, url, size):
        """Create or reuse the HUD window showing url; returns its window handle (HWND) or None."""
        with self._lock:
            if self.hud is not None and self.hud_hwnd:
                if url != self.hud_url:
                    self.hud.load_url(url)
                    self.hud_url = url
                return self.hud_hwnd
            if self.hud is None:                                 # a slow first start may still be on its way: reuse it
                self._hud_ready.clear()
                w, h = size
                self.hud = self.webview.create_window(HUD_TITLE, url, width=w, height=h, frameless=True, on_top=True,
                                                      resizable=False, focus=False, easy_drag=False, hidden=False,
                                                      background_color="#070b14", x=-32000, y=-32000)
                self.hud_url = url
                self.hud.events.shown += lambda: self._hud_ready.set()
                self.hud.events.closed += self._hud_closed
            hud = self.hud
        # WebView2's first start (cold runtime, slow disk) can take well over 10 s
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self._hud_ready.is_set() or _hwnd_of(hud):
                break
            time.sleep(0.1)
        while time.monotonic() < deadline:                       # the native form exists once shown
            hwnd = _hwnd_of(hud)
            if hwnd:
                with self._lock:
                    if self.hud is hud:
                        self.hud_hwnd = hwnd
                        if url != self.hud_url:
                            hud.load_url(url)
                            self.hud_url = url
                return hwnd
            time.sleep(0.1)
        return None

    def _hud_closed(self):
        with self._lock:
            self.hud, self.hud_hwnd, self.hud_url = None, None, None

    def close_hud(self):
        w = self.hud
        if w is None:
            return False
        try:
            w.destroy()
        except Exception:  # noqa: BLE001
            pass
        self._hud_closed()
        return True


def _hwnd_of(win):
    try:
        return int(win.native.Handle.ToInt64())
    except Exception:  # noqa: BLE001 - not created yet
        return None

