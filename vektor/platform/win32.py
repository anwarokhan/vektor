"""Windows access through ctypes only: shared memory, serial ports, processes, controllers.

Everything here degrades to a harmless no-op off Windows so the engine and tests run anywhere.
Serial and shared-memory code is carried over from SFX4 Motion 1.0.1.
"""
import ctypes as C
import os
import struct

IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    from ctypes import wintypes as W
else:  # minimal stand-ins so structure definitions still import
    class W:  # noqa: N801
        DWORD = C.c_uint32; WORD = C.c_uint16; BYTE = C.c_uint8; BOOL = C.c_int; HANDLE = C.c_void_p
        LPCWSTR = C.c_wchar_p; SHORT = C.c_int16; LONG = C.c_int32; UINT = C.c_uint


class DCB(C.Structure):
    _fields_ = [("length", W.DWORD), ("baud", W.DWORD), ("flags", W.DWORD), ("reserved", W.WORD),
                ("xonlim", W.WORD), ("xofflim", W.WORD), ("bits", W.BYTE), ("parity", W.BYTE), ("stop", W.BYTE),
                ("xon", C.c_char), ("xoff", C.c_char), ("error", C.c_char), ("eof", C.c_char), ("event", C.c_char),
                ("reserved1", W.WORD)]


class Timeouts(C.Structure):
    _fields_ = [(x, W.DWORD) for x in ("interval", "readmulti", "readconst", "writemulti", "writeconst")]


class Comstat(C.Structure):
    _fields_ = [("flags", W.DWORD), ("inqueue", W.DWORD), ("outqueue", W.DWORD)]


_k32 = None


def kernel():
    global _k32
    if not IS_WINDOWS:
        raise OSError("This feature needs Windows.")
    if _k32 is None:
        k = C.WinDLL("kernel32", use_last_error=True)
        sig = {
            "CreateFileW": (W.HANDLE, [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]),
            "CloseHandle": (W.BOOL, [W.HANDLE]),
            "GetCommState": (W.BOOL, [W.HANDLE, C.POINTER(DCB)]),
            "SetCommState": (W.BOOL, [W.HANDLE, C.POINTER(DCB)]),
            "SetCommTimeouts": (W.BOOL, [W.HANDLE, C.POINTER(Timeouts)]),
            "PurgeComm": (W.BOOL, [W.HANDLE, W.DWORD]),
            "ReadFile": (W.BOOL, [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]),
            "WriteFile": (W.BOOL, [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]),
            "ClearCommError": (W.BOOL, [W.HANDLE, C.POINTER(W.DWORD), C.POINTER(Comstat)]),
            "OpenFileMappingW": (W.HANDLE, [W.DWORD, W.BOOL, W.LPCWSTR]),
            "MapViewOfFile": (C.c_void_p, [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t]),
            "UnmapViewOfFile": (W.BOOL, [C.c_void_p]),
            "CreateToolhelp32Snapshot": (W.HANDLE, [W.DWORD, W.DWORD]),
        }
        for name, (ret, args) in sig.items():
            f = getattr(k, name)
            f.restype = ret
            f.argtypes = args
        _k32 = k
    return _k32


# ---------------------------------------------------------------- serial

def serial_ports():
    if not IS_WINDOWS:
        return []
    import winreg
    result = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            i = 0
            while True:
                try:
                    result.append(winreg.EnumValue(key, i)[1])
                    i += 1
                except OSError:
                    break
    except OSError:
        pass
    return sorted(set(result), key=lambda p: (len(p), p))


class Serial:
    """115200 8-N-1, DTR/RTS off (so opening the port doesn't reset the ESP32), non-blocking reads."""

    def __init__(self, port, baud=115200):
        if not port.upper().startswith("COM") or not port[3:].isdigit():
            raise ValueError("Choose a COM port.")
        self.k = kernel()
        self.handle = None
        h = self.k.CreateFileW("\\\\.\\" + port, 0xC0000000, 0, None, 3, 0, None)
        if h == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        self.handle = h
        try:
            d = DCB()
            d.length = C.sizeof(d)
            if not self.k.GetCommState(h, C.byref(d)):
                raise C.WinError(C.get_last_error())
            d.baud = baud
            d.flags = 1
            d.bits = 8
            d.parity = 0
            d.stop = 0
            if not self.k.SetCommState(h, C.byref(d)):
                raise C.WinError(C.get_last_error())
            if not self.k.SetCommTimeouts(h, C.byref(Timeouts(0xFFFFFFFF, 0, 0, 0, 100))):
                raise C.WinError(C.get_last_error())
            self.k.PurgeComm(h, 0x0C)
        except Exception:
            self.close()
            raise

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("ascii")
        done = W.DWORD()
        buf = C.create_string_buffer(data)
        if not self.k.WriteFile(self.handle, buf, len(data), C.byref(done), None) or done.value != len(data):
            raise OSError("Serial write failed or timed out.")

    def read(self):
        errors = W.DWORD()
        s = Comstat()
        if not self.k.ClearCommError(self.handle, C.byref(errors), C.byref(s)):
            raise C.WinError(C.get_last_error())
        if errors.value:
            raise OSError("Serial line error.")
        if not s.inqueue:
            return b""
        size = min(s.inqueue, 4096)
        buf = C.create_string_buffer(size)
        done = W.DWORD()
        if not self.k.ReadFile(self.handle, buf, size, C.byref(done), None):
            raise C.WinError(C.get_last_error())
        return buf.raw[:done.value]

    def close(self):
        if self.handle is not None:
            self.k.CloseHandle(self.handle)
            self.handle = None


# ---------------------------------------------------------------- shared memory

class Mapping:
    """Read-only view of a named shared-memory page (Assetto Corsa / ACC)."""

    def __init__(self, name, size):
        self.k = kernel()
        self.handle = None
        self.pointer = None
        self.size = size
        h = self.k.OpenFileMappingW(4, False, name)
        if not h:
            raise OSError("Shared memory not available.")
        self.handle = h
        self.pointer = self.k.MapViewOfFile(h, 4, 0, 0, size)
        if not self.pointer:
            self.close()
            raise C.WinError(C.get_last_error())

    def read(self):
        return C.string_at(self.pointer, self.size)

    def close(self):
        if self.pointer:
            self.k.UnmapViewOfFile(self.pointer)
            self.pointer = None
        if self.handle:
            self.k.CloseHandle(self.handle)
            self.handle = None


# ---------------------------------------------------------------- processes

class PROCESSENTRY32W(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD),
                ("szExeFile", C.c_wchar * 260)]


def process_names():
    """Lower-case names of running executables (empty off Windows)."""
    if not IS_WINDOWS:
        return set()
    k = kernel()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if snap == C.c_void_p(-1).value or not snap:
        return set()
    names = set()
    try:
        first = k.Process32FirstW
        nxt = k.Process32NextW
        first.argtypes = nxt.argtypes = [W.HANDLE, C.POINTER(PROCESSENTRY32W)]
        first.restype = nxt.restype = W.BOOL
        e = PROCESSENTRY32W()
        e.dwSize = C.sizeof(e)
        ok = first(snap, C.byref(e))
        while ok:
            names.add(e.szExeFile.lower())
            ok = nxt(snap, C.byref(e))
    finally:
        k.CloseHandle(snap)
    return names


def exe_paths(wanted):
    """Full paths of running executables whose lower-case names are in `wanted` (Windows only)."""
    if not IS_WINDOWS or not wanted:
        return {}
    k = kernel()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if snap == C.c_void_p(-1).value or not snap:
        return {}
    out = {}
    try:
        first, nxt = k.Process32FirstW, k.Process32NextW
        first.argtypes = nxt.argtypes = [W.HANDLE, C.POINTER(PROCESSENTRY32W)]
        k.OpenProcess.restype = W.HANDLE
        k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
        e = PROCESSENTRY32W()
        e.dwSize = C.sizeof(e)
        ok = first(snap, C.byref(e))
        while ok:
            name = e.szExeFile.lower()
            if name in wanted and name not in out:
                h = k.OpenProcess(0x1000, False, e.th32ProcessID)   # PROCESS_QUERY_LIMITED_INFORMATION
                if h:
                    buf = C.create_unicode_buffer(1024)
                    n = W.DWORD(1024)
                    if k.QueryFullProcessImageNameW(h, 0, buf, C.byref(n)):
                        out[name] = buf.value
                    k.CloseHandle(h)
            ok = nxt(snap, C.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


# ---------------------------------------------------------------- controllers

class XINPUT_GAMEPAD(C.Structure):
    _fields_ = [("wButtons", W.WORD), ("bLeftTrigger", W.BYTE), ("bRightTrigger", W.BYTE),
                ("sThumbLX", W.SHORT), ("sThumbLY", W.SHORT), ("sThumbRX", W.SHORT), ("sThumbRY", W.SHORT)]


class XINPUT_STATE(C.Structure):
    _fields_ = [("dwPacketNumber", W.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class JOYINFOEX(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("dwFlags", W.DWORD), ("dwXpos", W.DWORD), ("dwYpos", W.DWORD),
                ("dwZpos", W.DWORD), ("dwRpos", W.DWORD), ("dwUpos", W.DWORD), ("dwVpos", W.DWORD),
                ("dwButtons", W.DWORD), ("dwButtonNumber", W.DWORD), ("dwPOV", W.DWORD),
                ("dwReserved1", W.DWORD), ("dwReserved2", W.DWORD)]


XINPUT_LB, XINPUT_RB = 0x0100, 0x0200


def gamepad_from_xinput(state):
    """XINPUT_STATE -> normalized dict (pure function, testable anywhere)."""
    g = state.Gamepad
    def stick(v):
        return max(-1.0, min(1.0, v / 32767.0))
    return {
        "x": stick(g.sThumbLX), "y": stick(g.sThumbLY),
        "rx": stick(g.sThumbRX), "ry": stick(g.sThumbRY),
        "lt": g.bLeftTrigger / 255.0, "rt": g.bRightTrigger / 255.0,
        "rudder": (1.0 if g.wButtons & XINPUT_RB else 0.0) - (1.0 if g.wButtons & XINPUT_LB else 0.0),
    }


def joystick_from_joyinfo(j):
    def axis(v):
        return max(-1.0, min(1.0, (v - 32767.5) / 32767.5))
    return {"x": axis(j.dwXpos), "y": -axis(j.dwYpos), "throttle": (65535 - j.dwZpos) / 65535.0,
            "rudder": axis(j.dwRpos), "buttons": j.dwButtons}


class Controllers:
    """Polls the first connected XInput pad and the first winmm joystick (HOTAS / stick)."""

    def __init__(self):
        self._xinput = None
        self._winmm = None
        if IS_WINDOWS:
            for dll in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                try:
                    self._xinput = C.WinDLL(dll)
                    break
                except OSError:
                    continue
            try:
                self._winmm = C.WinDLL("winmm")
            except OSError:
                self._winmm = None

    def gamepad(self):
        if not self._xinput:
            return None
        st = XINPUT_STATE()
        for i in range(4):
            if self._xinput.XInputGetState(i, C.byref(st)) == 0:
                return gamepad_from_xinput(st)
        return None

    def joystick(self):
        if not self._winmm:
            return None
        j = JOYINFOEX()
        j.dwSize = C.sizeof(j)
        j.dwFlags = 0xFF  # JOY_RETURNALL
        for jid in range(2):
            if self._winmm.joyGetPosEx(jid, C.byref(j)) == 0:
                return joystick_from_joyinfo(j)
        return None


# ---------------------------------------------------------------- timer resolution

class TimerResolution:
    """Ask Windows for 1 ms timer resolution only while motion is running (saves power when idle)."""

    def __init__(self):
        self.active = False
        self._winmm = C.WinDLL("winmm") if IS_WINDOWS else None

    def set(self, fine):
        if not self._winmm or fine == self.active:
            return
        (self._winmm.timeBeginPeriod if fine else self._winmm.timeEndPeriod)(1)
        self.active = fine


def unpack_floats(data, offset, count):
    return struct.unpack_from(f"<{count}f", data, offset)
