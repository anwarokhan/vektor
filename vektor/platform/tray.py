"""Windows tray icon (Shell_NotifyIcon through ctypes). Menu: Open Vektor, Stop motion, Quit.

run() blocks in a Win32 message loop on the calling thread until Quit is chosen.
If anything here fails, the app keeps running without a tray icon.
"""
import ctypes as C
import ctypes.wintypes as W
import os

WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
ID_OPEN, ID_STOP, ID_QUIT = 1001, 1002, 1003
LR_LOADFROMFILE, IMAGE_ICON = 0x10, 1
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
MF_STRING, MF_SEPARATOR = 0x0, 0x800

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class NOTIFYICONDATAW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", C.c_wchar * 128),
                ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", C.c_wchar * 256),
                ("uVersion", W.UINT), ("szInfoTitle", C.c_wchar * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", C.c_byte * 16), ("hBalloonIcon", W.HICON)]


class Tray:
    def __init__(self, icon_path, on_open, on_stop, on_quit):
        self.on_open, self.on_stop, self.on_quit = on_open, on_stop, on_quit
        self.u = C.WinDLL("user32", use_last_error=True)
        self.s = C.WinDLL("shell32", use_last_error=True)
        k = C.WinDLL("kernel32", use_last_error=True)
        u = self.u
        u.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.restype = W.HWND
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
                                      W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        u.LoadImageW.restype = W.HANDLE
        u.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT]
        u.CreatePopupMenu.restype = W.HMENU
        u.AppendMenuW.argtypes = [W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR]
        u.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, W.LPVOID]
        u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        self.s.Shell_NotifyIconW.argtypes = [W.DWORD, C.POINTER(NOTIFYICONDATAW)]
        k.GetModuleHandleW.restype = W.HMODULE
        hinst = k.GetModuleHandleW(None)
        self._proc = WNDPROC(self._wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "VektorTray"
        u.RegisterClassW(C.byref(wc))
        self.hwnd = u.CreateWindowExW(0, "VektorTray", "Vektor", 0, 0, 0, 0, 0, None, None, hinst, None)
        hicon = u.LoadImageW(None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE) if os.path.isfile(icon_path) else None
        self.nid = NOTIFYICONDATAW()
        self.nid.cbSize = C.sizeof(NOTIFYICONDATAW)
        self.nid.hWnd = self.hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAY
        self.nid.hIcon = hicon
        self.nid.szTip = "Vektor motion engine"
        if not self.s.Shell_NotifyIconW(NIM_ADD, C.byref(self.nid)):
            raise OSError("Tray icon could not be added")

    def _menu(self):
        u = self.u
        m = u.CreatePopupMenu()
        u.AppendMenuW(m, MF_STRING, ID_OPEN, "Open Vektor")
        u.AppendMenuW(m, MF_STRING, ID_STOP, "Stop motion")
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u.AppendMenuW(m, MF_STRING, ID_QUIT, "Quit")
        pt = W.POINT()
        u.GetCursorPos(C.byref(pt))
        u.SetForegroundWindow(self.hwnd)
        cmd = u.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, self.hwnd, None)
        u.DestroyMenu(m)
        if cmd:
            self._command(cmd)

    def _command(self, cmd):
        if cmd == ID_OPEN:
            self.on_open()
        elif cmd == ID_STOP:
            self.on_stop()
        elif cmd == ID_QUIT:
            self.on_quit()
            self.u.DestroyWindow(self.hwnd)

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TRAY:
                if lp in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.on_open()
                elif lp == WM_RBUTTONUP:
                    self._menu()
                return 0
            if msg == WM_CLOSE:
                self._command(ID_QUIT)
                return 0
            if msg == WM_DESTROY:
                self.s.Shell_NotifyIconW(NIM_DELETE, C.byref(self.nid))
                self.u.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return self.u.DefWindowProcW(hwnd, msg, wp, lp)

    def quit(self):
        """Ask the tray loop to finish (safe from another thread)."""
        self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def run(self):
        msg = W.MSG()
        while self.u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(C.byref(msg))
            self.u.DispatchMessageW(C.byref(msg))
