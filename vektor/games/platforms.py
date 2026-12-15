"""Which store or launcher each catalogue game is installed through, and the pictures that launcher keeps.

Vektor's public build ships no publisher art. Instead, for a game you have installed, it shows the art your
own launcher already has for it, read from your PC (or, where the launcher only keeps a link, downloaded from
that launcher's own servers by the art worker):

  Steam     installed if an appmanifest_<appid>.acf is in one of your Steam libraries. Pictures: Steam's local
            library cache (hero, logo, icon); missing ones are fetched from Steam's CDN (art.py).
  Epic      installed if a launcher manifest (*.item) names the game. Pictures: the hero, logo and thumbnail
            links in the launcher's catalogue cache, fetched from Epic's CDN.
  Xbox app  installed if a game folder under an XboxGames root (from each drive's .GamingRoot) has a
            MicrosoftGame.config naming the game. Pictures: the tile, logo and splash screen in its folder.
  GOG       installed if GOG Galaxy's registry entry names the game. Picture: goggame-<id>.ico in its folder.

Everything here only reads files; nothing is written. Each scan is cached for a minute. Every path can be
moved for tests with VEKTOR_STEAM_ROOT, VEKTOR_EPIC_DATA, VEKTOR_XBOX_ROOTS (os.pathsep-separated) and
VEKTOR_GOG_ROOT (a folder of <id>/ game folders with a goggame-<id>.info file each).
"""
import base64
import glob
import json
import os
import re
import string
import threading
import time
import xml.etree.ElementTree as ET

from . import catalog
from ..platform import icons

MAX_BYTES = 6 * 1024 * 1024
TTL = 60.0
EXTRA = re.compile(r"^(?:\s|[-:–—'’®™]|standard|deluxe|premium|ultimate|gold|champions|complete|edition|"
                   r"game of the year|goty|pc|windows|steam|epic)*$")
_lock = threading.Lock()
_cache = {"at": -1e9, "found": {}}


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", "", (s or "").lower().replace("&", "and")).strip()


def match(name):
    """The catalogue key a launcher's display name refers to, or None. Exact first, then the catalogue name
    followed only by edition words ("Forza Horizon 5 Premium Edition"), never a longer different title."""
    n = _norm(name)
    if not n:
        return None
    best = None
    for key, g in catalog.BY_KEY.items():
        for cand in {_norm(g["name"]), _norm(re.sub(r"\(.*?\)", "", g["name"]))}:
            if not cand:
                continue
            if n == cand:
                return key
            if n.startswith(cand + " ") and EXTRA.match(n[len(cand):]) and (best is None or len(cand) > best[0]):
                best = (len(cand), key)
    return best[1] if best else None


def _read(path, limit=MAX_BYTES):
    try:
        if os.path.isfile(path) and 0 < os.path.getsize(path) <= limit:
            with open(path, "rb") as f:
                return f.read()
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- Steam
def steam_root():
    return os.environ.get("VEKTOR_STEAM_ROOT") or icons.steam_root()


def _steam_libraries():
    root = steam_root()
    if not root:
        return []
    libs = [root]
    vdf = _read(os.path.join(root, "steamapps", "libraryfolders.vdf"), 1 << 20) or b""
    for m in re.finditer(rb'"path"\s+"([^"]+)"', vdf):
        p = os.path.normpath(m.group(1).decode("utf-8", "replace").replace("\\\\", "\\"))
        if p not in libs:
            libs.append(p)
    return libs


def _steam():
    ids = {g["appid"]: k for k, g in catalog.BY_KEY.items() if g.get("appid")}
    out = {}
    for lib in _steam_libraries():
        for acf in glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf")):
            m = re.search(r"appmanifest_(\d+)\.acf$", acf)
            if m and int(m.group(1)) in ids:
                out.setdefault(ids[int(m.group(1))], {"appid": int(m.group(1)), "library": lib})
    return out


# ---------------------------------------------------------------- Epic
def epic_data():
    return os.environ.get("VEKTOR_EPIC_DATA") or os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                                                             "Epic", "EpicGamesLauncher", "Data")


def _epic_catalog():
    """CatalogItemId -> {role: url} from the launcher's catalogue cache (base64 JSON)."""
    raw = _read(os.path.join(epic_data(), "Catalog", "catcache.bin"), 64 << 20)
    if not raw:
        return {}
    try:
        items = json.loads(base64.b64decode(raw))
    except (ValueError, TypeError):
        try:
            items = json.loads(raw)
        except ValueError:
            return {}
    out = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not isinstance(it.get("id"), str):
            continue
        imgs = {i.get("type"): i.get("url") for i in it.get("keyImages") or [] if isinstance(i, dict) and isinstance(i.get("url"), str)}
        out[it["id"]] = {"hero": imgs.get("DieselGameBox") or imgs.get("DieselStoreFrontWide") or imgs.get("OfferImageWide"),
                         "logo": imgs.get("DieselGameBoxLogo"),
                         "icon": imgs.get("Thumbnail") or imgs.get("DieselGameBoxTall")}
    return out


def _epic():
    out = {}
    cat = None
    for path in glob.glob(os.path.join(epic_data(), "Manifests", "*.item")):
        try:
            m = json.loads(_read(path, 1 << 20) or b"{}")
        except ValueError:
            continue
        key = match(m.get("DisplayName"))
        if not key or key in out:
            continue
        if cat is None:
            cat = _epic_catalog()
        out[key] = {"catalog_item": m.get("CatalogItemId"), "install": m.get("InstallLocation"),
                    "urls": {r: u for r, u in (cat.get(m.get("CatalogItemId")) or {}).items() if u}}
    return out


# ---------------------------------------------------------------- Xbox app
def _xbox_roots():
    env = os.environ.get("VEKTOR_XBOX_ROOTS")
    if env is not None:
        return [p for p in env.split(os.pathsep) if p]
    if os.name != "nt":
        return []
    roots = []
    for d in string.ascii_uppercase:
        raw = _read(f"{d}:\\.GamingRoot", 4096)
        if raw and raw[:4] == b"RGBX":
            # "RGBX", a little-endian count, then UTF-16 folder paths relative to the drive, NUL-terminated
            text = raw[8:].decode("utf-16-le", "ignore")
            for part in text.split("\x00"):
                if part.strip():
                    roots.append(os.path.join(f"{d}:\\", part.strip().lstrip("\\")))
        elif os.path.isdir(f"{d}:\\XboxGames"):
            roots.append(f"{d}:\\XboxGames")
    return roots


def _xbox_config(path):
    try:
        root = ET.fromstring(_read(path, 1 << 20) or b"")
    except ET.ParseError:
        return None
    vis = next((e for e in root.iter() if e.tag.split("}")[-1] == "ShellVisuals"), None)
    if vis is None:
        return None
    return dict(vis.attrib)


def _xbox():
    out = {}
    for root in _xbox_roots():
        for game_dir in glob.glob(os.path.join(root, "*")):
            content = os.path.join(game_dir, "Content")
            cfg = _xbox_config(os.path.join(content, "MicrosoftGame.config"))
            if not cfg:
                continue
            key = match(cfg.get("DefaultDisplayName")) or match(os.path.basename(game_dir))
            if key and key not in out:
                out[key] = {"content": content, "visuals": cfg}
    return out


def xbox_picture(info, role):
    v = info.get("visuals") or {}
    names = {"icon": ("Square150x150Logo", "Square480x480Logo", "StoreLogo", "Square44x44Logo"),
             "logo": (), "hero": ("SplashScreenImage",)}[role]
    for attr in names:
        rel = v.get(attr)
        if not rel or ".." in rel.replace("\\", "/").split("/"):
            continue
        p = os.path.join(info["content"], *re.split(r"[\\/]", rel))
        cands = [p] + glob.glob(os.path.splitext(p)[0] + ".scale-*" + os.path.splitext(p)[1])
        for c in cands:
            data = _read(c)
            if data and icons.image_kind(data[:16]) in ("png", "jpg"):
                return data
    return None


# ---------------------------------------------------------------- GOG
def _gog():
    out = {}
    root = os.environ.get("VEKTOR_GOG_ROOT")
    entries = []
    if root:
        for d in glob.glob(os.path.join(root, "*")):
            for info in glob.glob(os.path.join(d, "goggame-*.info")):
                try:
                    j = json.loads(_read(info, 1 << 20) or b"{}")
                    entries.append((str(j.get("gameId") or ""), j.get("name"), d))
                except ValueError:
                    pass
    elif os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games") as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    gid = winreg.EnumKey(k, i)
                    try:
                        with winreg.OpenKey(k, gid) as g:
                            entries.append((gid, winreg.QueryValueEx(g, "gameName")[0], winreg.QueryValueEx(g, "path")[0]))
                    except OSError:
                        continue
        except (OSError, ImportError):
            pass
    for gid, name, path in entries:
        key = match(name)
        if key and key not in out and re.fullmatch(r"\d{1,20}", gid or ""):
            out[key] = {"id": gid, "path": path}
    return out


def gog_icon(info):
    return _read(os.path.join(info["path"], f"goggame-{info['id']}.ico"))


# ---------------------------------------------------------------- all launchers
def installed(refresh=False):
    """{game key: {"steam": {...}, "epic": {...}, "xbox": {...}, "gog": {...}}} for the games you have."""
    with _lock:
        if not refresh and time.monotonic() - _cache["at"] < TTL:
            return _cache["found"]
    found = {}
    for name, scan in (("steam", _steam), ("epic", _epic), ("xbox", _xbox), ("gog", _gog)):
        try:
            for key, info in scan().items():
                found.setdefault(key, {})[name] = info
        except OSError:
            continue
    with _lock:
        _cache.update(at=time.monotonic(), found=found)
    return found


def forget():
    with _lock:
        _cache["at"] = -1e9
