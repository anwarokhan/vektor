"""Open the UI as its own app window (Chrome or Edge --app), falling back to the default browser."""
import ctypes as C
import os
import shutil
import subprocess
import webbrowser

CANDIDATES = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
]


def find_browser():
    for c in CANDIDATES:
        p = os.path.expandvars(c)
        if os.path.isfile(p):
            return p
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    return None


def open_window(url, profile_dir):
    exe = find_browser()
    if exe:
        args = [exe, f"--app={url}", f"--user-data-dir={profile_dir}", "--window-size=1380,880",
                "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"]
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        try:
            subprocess.Popen(args, creationflags=flags, close_fds=True)
            return True
        except OSError:
            pass
    return webbrowser.open(url)


TITLE = "Vektor"            # the page <title>; an --app window shows exactly this


def find_window():
    """Handle of an open Vektor app window, or None (Windows only)."""
    if os.name != "nt":
        return None
    from ctypes import wintypes as W
    u = C.WinDLL("user32", use_last_error=True)
    proc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u.EnumWindows.argtypes = [proc, W.LPARAM]
    u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    u.IsWindowVisible.argtypes = [W.HWND]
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


def focus_window(hwnd):
    from ctypes import wintypes as W
    u = C.WinDLL("user32", use_last_error=True)
    u.IsIconic.argtypes = [W.HWND]
    u.ShowWindow.argtypes = [W.HWND, C.c_int]
    u.SetForegroundWindow.argtypes = [W.HWND]
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)          # SW_RESTORE
    u.ShowWindow(hwnd, 5)              # SW_SHOW
    u.SetForegroundWindow(hwnd)


def show(url, profile_dir):
    """Bring the Vektor window to the front, or open one if none is open."""
    try:
        hwnd = find_window()
        if hwnd:
            focus_window(hwnd)
            return True
    except Exception:
        pass
    return open_window(url, profile_dir)


class SingleInstance:
    """Only one Vektor per settings folder. On Windows a named mutex; the first instance writes its
    UI address to instance.json so a second launch can show that window and quit."""

    def __init__(self, folder):
        self.folder, self.handle = folder, None
        self.first = True
        if os.name != "nt":
            return
        import hashlib
        from ctypes import wintypes as W
        k = C.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = W.HANDLE
        k.CreateMutexW.argtypes = [C.c_void_p, W.BOOL, W.LPCWSTR]
        tag = hashlib.sha1(os.path.abspath(folder).lower().encode()).hexdigest()[:16]
        C.set_last_error(0)
        self.handle = k.CreateMutexW(None, False, f"Local\\VektorMotion-{tag}")
        self.first = C.get_last_error() != 183      # ERROR_ALREADY_EXISTS

    def publish(self, url):
        import json
        try:
            with open(os.path.join(self.folder, "instance.json"), "w") as f:
                json.dump({"url": url, "pid": os.getpid()}, f)
        except OSError:
            pass

    def running_url(self):
        import json
        try:
            with open(os.path.join(self.folder, "instance.json")) as f:
                return json.load(f).get("url")
        except (OSError, ValueError):
            return None
