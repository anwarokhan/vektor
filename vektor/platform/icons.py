"""Game icons for the UI, taken from what is already on this PC.

Vektor ships no game artwork. On Windows, for each game it looks (in this order) at:
  1. an executable you picked yourself on the Games page,
  2. the running game's executable,
  3. Steam: installed games (by app id or name), then the icon Steam keeps for every game
     you own, even uninstalled ones (Steam\\appcache\\librarycache),
  4. the EA app's install folders (F1, WRC),
  5. online: the game's official Steam icon, downloaded once from Steam's servers
     (app info from api.steamcmd.net, picture from Steam's CDN),
and asks Windows for the program's own icon. Results are cached in %APPDATA%\\Vektor\\icons.

Your own picture always wins: choose one on the Games page, or drop a file named after the game
(ac, acc, dirt2, wrc, f1, ace7, ace8 + .png/.jpg/.webp/.gif/.ico) into %APPDATA%\\Vektor\\icons\\custom.
"""
import glob
import os
import re
import struct
import threading
import time
import zlib

from . import win32

GAMES = {
    # key: (steam app ids, steam name regex, executables inside the install folder, EA registry names)
    "ac":    ([244210], r"^Assetto Corsa$", ["AssettoCorsa.exe", "acs.exe"], []),
    "acc":   ([805550], r"Assetto Corsa Competizione", ["AC2.exe", "acc.exe", "AC2/Binaries/Win64/AC2-Win64-Shipping.exe"], []),
    "dirt2": ([690790], r"DiRT Rally 2", ["dirtrally2.exe"], []),
    "wrc":   ([1849250], r"EA SPORTS.{0,4}WRC|^WRC$", ["WRC.exe", "WRC/Binaries/Win64/WRC.exe"], ["EA SPORTS WRC", "WRC"]),
    "f1":    ([3059520], r"F1.{0,3}25", ["F1_25.exe"], ["F1 25", "F1® 25"]),
    "ace7":  ([502500], r"ACE COMBAT.{0,3}7", ["Ace7Game.exe"], []),
    "ace8":  ([2288340], r"ACE COMBAT.{0,3}8", ["Ace8Game.exe", "AceCombat8.exe"], []),
}
EXE_SKIP = re.compile(r"crash|unins|setup|redist|launcher|eac|easyanticheat|report|helper|ue4prereq|dxsetup", re.I)
_locks = {g: threading.Lock() for g in GAMES}
_misses = {}
ONLINE_RETRY_S = 600          # after a failed download, wait 10 minutes before trying again
_online_misses = {}


def png_rgba(w, h, rgba):
    raw = b"".join(b"\x00" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def steam_root():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
    except (OSError, ImportError):
        return None


def steam_libraries():
    steam = steam_root()
    if not steam:
        return []
    libs = [steam]
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
            for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                if p not in libs:
                    libs.append(p)
    except OSError:
        pass
    return libs


def _acf(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return {}
    return dict(re.findall(r'"(appid|name|installdir)"\s+"([^"]*)"', text))


def _exe_in(root, exes):
    for e in exes:
        p = os.path.join(root, *e.split("/"))
        if os.path.isfile(p):
            return p
    best = None
    for p in glob.glob(os.path.join(root, "*.exe")) + glob.glob(os.path.join(root, "*", "*.exe")):
        if EXE_SKIP.search(os.path.basename(p)):
            continue
        s = os.path.getsize(p)
        if best is None or s > best[0]:
            best = (s, p)
    return best[1] if best else None


def find_exe(game, picked=None, running_paths=None):
    ids, name_re, exes, ea = GAMES[game]
    for p in (picked or {}).get(game), (running_paths or {}).get(game):
        if p and os.path.isfile(p):
            return p
    for lib in steam_libraries():
        apps = os.path.join(lib, "steamapps")
        for acf in glob.glob(os.path.join(apps, "appmanifest_*.acf")):
            a = _acf(acf)
            if not a.get("installdir"):
                continue
            if (a.get("appid", "").isdigit() and int(a["appid"]) in ids) or re.search(name_re, a.get("name", ""), re.I):
                p = _exe_in(os.path.join(apps, "common", a["installdir"]), exes)
                if p:
                    return p
    for name in ea:          # EA app
        for key in (r"SOFTWARE\WOW6432Node\EA Games" + "\\" + name, r"SOFTWARE\EA Games" + "\\" + name):
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                    p = _exe_in(winreg.QueryValueEx(k, "Install Dir")[0], exes)
                    if p:
                        return p
            except (OSError, ImportError):
                pass
        for base in (r"C:\Program Files\EA Games", r"C:\Program Files (x86)\EA Games", r"C:\Program Files\Electronic Arts"):
            p = os.path.join(base, name)
            if os.path.isdir(p):
                p = _exe_in(p, exes)
                if p:
                    return p
    return None


def _get(url, timeout=5.0, limit=4 << 20):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Vektor motion engine (game icon lookup)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit + 1)


def steam_online_icon(game, timeout=5.0):
    """Download the game's official Steam icon. Returns (bytes, kind) or None."""
    import json
    for appid in GAMES[game][0]:
        try:
            info = json.loads(_get(f"https://api.steamcmd.net/v1/info/{appid}", timeout))
            common = info["data"][str(appid)]["common"]
        except Exception:
            continue
        icon_hash, client = common.get("icon"), common.get("clienticon")
        steam = steam_root()
        if client and steam and re.fullmatch(r"[0-9a-f]{40}", client):       # Steam may already have it on disk
            p = os.path.join(steam, "steam", "games", client + ".ico")
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    data = f.read()
                if image_kind(data):
                    return data, image_kind(data)
        urls = []
        if icon_hash and re.fullmatch(r"[0-9a-f]{40}", icon_hash):          # 184 x 184 JPG
            urls += [f"https://shared.fastly.steamstatic.com/community_assets/images/apps/{appid}/{icon_hash}.jpg",
                     f"https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/{appid}/{icon_hash}.jpg",
                     f"https://shared.akamai.steamstatic.com/community_assets/images/apps/{appid}/{icon_hash}.jpg"]
        if client and re.fullmatch(r"[0-9a-f]{40}", client):                # Windows shortcut icon
            urls += [f"https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/{appid}/{client}.ico"]
        for u in urls:
            try:
                data = _get(u, timeout)
            except Exception:
                continue
            kind = image_kind(data)
            if kind and len(data) <= MAX_IMAGE:
                return data, kind
    return None


def steam_cached_icon(game):
    """The small icon Steam stores for owned games (also when they aren't installed)."""
    steam = steam_root()
    if not steam:
        return None
    cache = os.path.join(steam, "appcache", "librarycache")
    for appid in GAMES[game][0]:
        p = os.path.join(cache, f"{appid}_icon.jpg")
        if os.path.isfile(p):
            return p
        folder = os.path.join(cache, str(appid))
        if os.path.isdir(folder):
            for f in os.listdir(folder):
                if re.fullmatch(r"[0-9a-f]{40}\.(jpg|png)", f, re.I):
                    return os.path.join(folder, f)
    return None


def extract_icon(path, size=64):
    """PNG bytes of a program's icon, or None."""
    if not win32.IS_WINDOWS:
        return None
    import ctypes as C
    import ctypes.wintypes as W
    u = C.WinDLL("user32", use_last_error=True)
    g = C.WinDLL("gdi32", use_last_error=True)

    class ICONINFO(C.Structure):
        _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
                    ("hbmMask", W.HBITMAP), ("hbmColor", W.HBITMAP)]

    class BITMAPINFOHEADER(C.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    u.PrivateExtractIconsW.argtypes = [W.LPCWSTR, C.c_int, C.c_int, C.c_int, C.POINTER(W.HICON),
                                       C.POINTER(W.UINT), W.UINT, W.UINT]
    u.GetIconInfo.argtypes = [W.HICON, C.POINTER(ICONINFO)]
    u.GetDC.restype = W.HDC
    u.GetDC.argtypes = [W.HWND]
    u.ReleaseDC.argtypes = [W.HWND, W.HDC]
    u.DestroyIcon.argtypes = [W.HICON]
    g.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, C.c_void_p, C.c_void_p, W.UINT]
    g.DeleteObject.argtypes = [W.HGDIOBJ]
    hicon = W.HICON()
    iid = W.UINT()
    if u.PrivateExtractIconsW(path, 0, size, size, C.byref(hicon), C.byref(iid), 1, 0) < 1 or not hicon:
        return None
    info = ICONINFO()
    try:
        if not u.GetIconInfo(hicon, C.byref(info)) or not info.hbmColor:
            return None
        bmi = BITMAPINFOHEADER(C.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = (C.c_ubyte * (size * size * 4))()
        hdc = u.GetDC(None)
        try:
            if g.GetDIBits(hdc, info.hbmColor, 0, size, buf, C.byref(bmi), 0) == 0:
                return None
            data = bytearray(buf)
            if not any(data[3::4]):      # old icons: no alpha channel, use the mask instead
                mbuf = (C.c_ubyte * (size * size * 4))()
                if g.GetDIBits(hdc, info.hbmMask, 0, size, mbuf, C.byref(bmi), 0):
                    m = bytes(mbuf)
                    for i in range(0, len(data), 4):
                        data[i + 3] = 0 if m[i] else 255
        finally:
            u.ReleaseDC(None, hdc)
        for i in range(0, len(data), 4):           # BGRA -> RGBA
            data[i], data[i + 2] = data[i + 2], data[i]
        return png_rgba(size, size, bytes(data))
    finally:
        if info.hbmColor:
            g.DeleteObject(info.hbmColor)
        if info.hbmMask:
            g.DeleteObject(info.hbmMask)
        u.DestroyIcon(hicon)


def forget(game, folder):
    for ext in ("png", "jpg", "ico"):
        p = os.path.join(folder, f"{game}.{ext}")
        if os.path.isfile(p):
            os.remove(p)
    _misses.pop(game, None)


IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif",
               "ico": "image/x-icon"}
MAX_IMAGE = 4 * 1024 * 1024


def image_kind(data):
    """File type from the first bytes, or None if it isn't a picture a browser can show."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"\x00\x00\x01\x00":
        return "ico"
    return None


def custom_icon(game, folder):
    """Your own picture for a game (icons/custom/<game>.<ext>), as (bytes, mime), or None."""
    cdir = os.path.join(folder, "custom")
    for ext in IMAGE_TYPES:
        p = os.path.join(cdir, f"{game}.{ext}")
        if os.path.isfile(p) and os.path.getsize(p) <= MAX_IMAGE:
            with open(p, "rb") as f:
                data = f.read()
            kind = image_kind(data)
            if kind:
                return data, IMAGE_TYPES[kind]
    return None


def clear_custom(game, folder):
    cdir = os.path.join(folder, "custom")
    for ext in IMAGE_TYPES:
        p = os.path.join(cdir, f"{game}.{ext}")
        if os.path.isfile(p):
            os.remove(p)


def set_custom(game, folder, src):
    """Copy a picture you chose into icons/custom as this game's icon."""
    if game not in GAMES:
        raise ValueError("Unknown game")
    if os.path.getsize(src) > MAX_IMAGE:
        raise ValueError("That picture is over 4 MB. Pick a smaller one.")
    with open(src, "rb") as f:
        data = f.read()
    kind = image_kind(data)
    if not kind:
        raise ValueError("That file isn't a PNG, JPG, WebP, GIF or ICO picture.")
    clear_custom(game, folder)
    cdir = os.path.join(folder, "custom")
    os.makedirs(cdir, exist_ok=True)
    with open(os.path.join(cdir, f"{game}.{kind}"), "wb") as f:
        f.write(data)
    return kind


def icon(game, folder, picked=None, running_paths=None, online=None):
    """(bytes, mime) for a game's icon, or None if nothing was found (retried after a minute)."""
    if game not in GAMES:
        return None
    os.makedirs(folder, exist_ok=True)
    own = custom_icon(game, folder)
    if own:
        return own
    if online is None:
        online = win32.IS_WINDOWS and not os.environ.get("VEKTOR_OFFLINE")
    with _locks[game]:
        for ext, mime in (("png", "image/png"), ("jpg", "image/jpeg"), ("ico", "image/x-icon")):
            p = os.path.join(folder, f"{game}.{ext}")      # found while this request waited
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    return f.read(), mime
        hint = bool((picked or {}).get(game) or (running_paths or {}).get(game))
        if time.monotonic() - _misses.get(game, -1e9) < 60 and not hint:
            return None
        exe = find_exe(game, picked, running_paths)
        data = extract_icon(exe) if exe else None
        if data:
            with open(os.path.join(folder, game + ".png"), "wb") as f:
                f.write(data)
            return data, "image/png"
        cached = steam_cached_icon(game)
        if cached:
            with open(cached, "rb") as f:
                data = f.read()
            ext = "png" if data[:4] == b"\x89PNG" else "jpg"
            with open(os.path.join(folder, f"{game}.{ext}"), "wb") as f:
                f.write(data)
            return data, "image/png" if ext == "png" else "image/jpeg"
        if online and time.monotonic() - _online_misses.get(game, -1e9) >= ONLINE_RETRY_S:
            got = steam_online_icon(game)
            if got:
                data, kind = got
                ext = "jpg" if kind == "jpg" else kind
                if ext in ("png", "jpg", "ico"):
                    with open(os.path.join(folder, f"{game}.{ext}"), "wb") as f:
                        f.write(data)
                return data, IMAGE_TYPES[kind]
            _online_misses[game] = time.monotonic()
        _misses[game] = time.monotonic()
        return None


def pick_exe(title="Choose the game's .exe"):
    """Windows file picker for an .exe. Returns the path or None (blocks until closed)."""
    return pick_file(title, "Programs (*.exe)\0*.exe\0\0")


def pick_image(title="Choose a picture"):
    return pick_file(title, "Pictures (*.png;*.jpg;*.jpeg;*.webp;*.gif;*.ico)\0*.png;*.jpg;*.jpeg;*.webp;*.gif;*.ico\0\0")


def pick_file(title, filt):
    """Windows file picker. Returns the path or None (blocks until closed)."""
    if not win32.IS_WINDOWS:
        raise ValueError("Picking a file only works on Windows.")
    import ctypes as C
    import ctypes.wintypes as W

    class OPENFILENAMEW(C.Structure):
        _fields_ = [("lStructSize", W.DWORD), ("hwndOwner", W.HWND), ("hInstance", W.HINSTANCE),
                    ("lpstrFilter", W.LPCWSTR), ("lpstrCustomFilter", W.LPWSTR), ("nMaxCustFilter", W.DWORD),
                    ("nFilterIndex", W.DWORD), ("lpstrFile", W.LPWSTR), ("nMaxFile", W.DWORD),
                    ("lpstrFileTitle", W.LPWSTR), ("nMaxFileTitle", W.DWORD), ("lpstrInitialDir", W.LPCWSTR),
                    ("lpstrTitle", W.LPCWSTR), ("Flags", W.DWORD), ("nFileOffset", W.WORD), ("nFileExtension", W.WORD),
                    ("lpstrDefExt", W.LPCWSTR), ("lCustData", W.LPARAM), ("lpfnHook", C.c_void_p),
                    ("lpTemplateName", W.LPCWSTR), ("pvReserved", C.c_void_p), ("dwReserved", W.DWORD),
                    ("FlagsEx", W.DWORD)]

    comdlg = C.WinDLL("comdlg32")
    comdlg.GetOpenFileNameW.argtypes = [C.POINTER(OPENFILENAMEW)]
    buf = C.create_unicode_buffer(1024)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = C.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = filt
    ofn.lpstrFile = C.cast(buf, W.LPWSTR)
    ofn.nMaxFile = 1024
    ofn.lpstrTitle = title
    ofn.Flags = 0x00001000 | 0x00000800 | 0x00080000 | 0x00000008   # FILEMUSTEXIST|PATHMUSTEXIST|EXPLORER|NOCHANGEDIR
    if not comdlg.GetOpenFileNameW(C.byref(ofn)):
        return None
    return buf.value or None
