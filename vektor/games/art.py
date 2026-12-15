"""Game artwork for the UI: a square icon, a title logo and a landscape hero for every game in the
catalogue (vektor/games/catalog.py), supported or not.

Vektor's public build ships no publisher art (see vektor/ui/assets/games/CREDITS.md). For a game you have
installed, it shows the pictures your own launcher already keeps for it (vektor/games/platforms.py):

  icon  your own picture → the installed game's program icon → art fetched from your launcher earlier →
        Steam's local library cache → the Xbox app's tile → GOG's icon → included art → Vektor's drawing
  logo  art fetched from your launcher earlier → Steam's local library cache → included art → Vektor's wordmark
  hero  art fetched from your launcher earlier → Steam's local library cache → the Xbox app's splash screen →
        included art → Vektor's drawing

"Included" art is only what a publisher allows to be shipped (Elite Dangerous, under Frontier's media usage
rules) plus, on a personal build, whatever its owner chose to add under vektor/ui/assets/games/<game>/.
Your own picture and the installed game's program icon are only offered for the supported games.

Downloads never happen while a page waits and never in the motion loop: a single background worker fetches
missing art, only for games installed through Steam or Epic and only from that launcher's own servers, with
timeouts, a size cap, picture-type checks and atomic writes into %APPDATA%\\Vektor\\art. It pauses while the
rig is armed. A failed or damaged download keeps whatever already works. Set VEKTOR_OFFLINE=1, or turn off
"Fetch official game art" in Settings, to stay offline.
"""
import glob
import hashlib
import json
import os
import queue
import re
import threading
import time
import urllib.parse
import urllib.request

from ..platform import icons
from . import catalog, platforms

UI_ASSETS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui", "assets", "games")
ROLES = ("icon", "logo", "hero")
# publishers whose terms let a free, non-commercial app ship their art (with their credit line in CREDITS.md):
# Frontier's Elite Dangerous media usage rules. Everyone else's art comes from the user's own launcher.
SHIPPABLE = ("elite",)
# a personal build (its owner's own copy, never published) may include more art; it carries this marker file
PERSONAL = os.path.isfile(os.path.join(UI_ASSETS, "PERSONAL"))
GAMES = {k: [v["appid"]] for k, v in catalog.BY_KEY.items()}    # every game with artwork -> Steam app ids
SUPPORTED = tuple(icons.GAMES)                                    # games Vektor reads: icons, downloads, report
MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif", "ico": "image/x-icon",
        "svg": "image/svg+xml"}
MAX_BYTES = 6 * 1024 * 1024
TIMEOUT = 6.0
REFRESH_S = 30 * 24 * 3600          # official art is re-checked monthly
RETRY_S = 3600                      # after a failure, wait an hour before trying that game again
ALLOWED_HOSTS = {"api.steampowered.com", "store.steampowered.com", "shared.fastly.steamstatic.com",
                 "shared.akamai.steamstatic.com", "shared.cloudflare.steamstatic.com", "cdn.cloudflare.steamstatic.com",
                 "cdn.akamai.steamstatic.com", "steamcdn-a.akamaihd.net",
                 "cdn1.epicgames.com", "cdn2.epicgames.com", "cdn1.unrealengine.com", "cdn2.unrealengine.com"}
CDN = "https://shared.fastly.steamstatic.com/store_item_assets/"
COMMUNITY = "https://shared.fastly.steamstatic.com/community_assets/images/apps/"
API = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1"
# library file names Steam uses (legacy flat names, then the per-app folders of newer clients)
LIB_NAMES = {"hero": ("library_hero.jpg", "library_hero.png"), "logo": ("logo.png",), "icon": ("icon.jpg",)}


def kind_of(data):
    k = icons.image_kind(data[:16]) if data else None
    if k:
        return k
    head = data[:512].lstrip().lower() if data else b""
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "svg"
    return None


def bundled(game, role):
    """Vektor's own drawing (supported games only), or None."""
    path = os.path.join(UI_ASSETS, game, role + ".svg")
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return f.read()


def included(game, role):
    """Official art shipped in vektor/ui/assets/games/<game>/, or None."""
    for ext in ("jpg", "png"):
        p = os.path.join(UI_ASSETS, game, f"{role}.{ext}")
        if os.path.isfile(p) and 0 < os.path.getsize(p) <= MAX_BYTES:
            with open(p, "rb") as f:
                data = f.read()
            if kind_of(data) == ext:
                return data
    return None


def _esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def placeholder(game, role):
    """Plain text for a game with no picture for this role: its short name or its name."""
    g = catalog.BY_KEY[game]
    if role == "icon":
        body = (f'<rect width="64" height="64" rx="12" fill="#1b2232"/><text x="32" y="38" font-family="Segoe UI,Arial,sans-serif" '
                f'font-size="{18 if len(g["short"]) <= 3 else 14}" font-weight="700" fill="#c9d4e8" text-anchor="middle">{_esc(g["short"])}</text>')
        return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">{body}</svg>'.encode()
    if role == "logo":
        size = min(44, int(540 / (0.6 * max(1, len(g["name"])))))          # long names shrink to fit
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 560 90"><text x="0" y="62" font-family="Segoe UI,Arial,sans-serif" '
                f'font-size="{size}" font-weight="800" fill="#ffffff">{_esc(g["name"])}</text></svg>').encode()
    # a card in the colour of the game's kind, with its short name drawn large and faint on the right
    acc = {"Circuit racing": "#2bd4f5", "Rally and off-road": "#f5a524", "Road and sandbox": "#4cd28a",
           "Trucks, farming and trains": "#f07b3f", "Flight and space": "#9b7bff"}.get(g.get("group"), "#6c7a93")
    lines = "".join(f'<path d="M{x} 413 L{x + 260} 0" stroke="{acc}" stroke-opacity=".07" stroke-width="2"/>' for x in range(-260, 1280, 46))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 413"><defs><linearGradient id="g" x2="1" y2="1">'
            f'<stop offset="0" stop-color="#1b2232"/><stop offset="1" stop-color="#0d121c"/></linearGradient>'
            f'<linearGradient id="a" x2="1"><stop offset="0" stop-color="{acc}" stop-opacity="0"/><stop offset="1" stop-color="{acc}" stop-opacity=".22"/></linearGradient></defs>'
            f'<rect width="1280" height="413" fill="url(#g)"/>{lines}<rect width="1280" height="413" fill="url(#a)"/>'
            f'<text x="1230" y="330" font-family="Segoe UI,Arial,sans-serif" font-size="{260 if len(g["short"]) <= 3 else 200}" '
            f'font-weight="800" fill="{acc}" fill-opacity=".16" text-anchor="end">{_esc(g["short"])}</text>'
            f'<rect y="405" width="1280" height="8" fill="{acc}" fill-opacity=".55"/></svg>').encode()


class Art:
    def __init__(self, home, online=None, getter=None, api=API, cdn=CDN, community=COMMUNITY, allowed=ALLOWED_HOSTS):
        self.home = home
        self.dir = os.path.join(home, "art")
        self.icons_dir = os.path.join(home, "icons")
        os.makedirs(self.dir, exist_ok=True)
        self._online = online
        self.get = getter or self._http_get
        self.api, self.cdn, self.community, self.allowed = api, cdn, community, set(allowed)
        self.busy = None                     # callable: True while the rig is armed (fetching pauses)
        self.q = queue.Queue()
        self.pending = set()
        self.failed = {}                     # game -> monotonic time of the last failure
        self.status = {}                     # game -> last fetch result for the coverage report
        self.lock = threading.Lock()
        self.version = 0                     # bumps whenever cached art changes, so the UI can reload
        self.worker = None

    # ---------- policy
    def online(self, settings=None):
        if os.environ.get("VEKTOR_OFFLINE"):
            return False
        if self._online is not None:
            return self._online
        return bool((settings or {}).get("art_online", True))

    # ---------- local sources
    def cached(self, game, role):
        for ext in ("png", "jpg", "webp", "gif", "ico"):
            p = os.path.join(self.dir, game, f"{role}.{ext}")
            if os.path.isfile(p) and 0 < os.path.getsize(p) <= MAX_BYTES:
                with open(p, "rb") as f:
                    data = f.read()
                if kind_of(data) == ext or (ext == "jpg" and kind_of(data) == "jpg"):
                    return data
        return None

    def steam_library(self, game, role):
        steam = platforms.steam_root()
        if not steam or role not in LIB_NAMES:
            return None
        cache = os.path.join(steam, "appcache", "librarycache")
        for appid in GAMES[game]:
            flat = {"hero": [f"{appid}_library_hero.jpg"], "logo": [f"{appid}_logo.png"], "icon": [f"{appid}_icon.jpg"]}[role]
            cands = [os.path.join(cache, n) for n in flat]
            for name in LIB_NAMES[role]:
                cands += glob.glob(os.path.join(cache, str(appid), name)) + glob.glob(os.path.join(cache, str(appid), "*", name))
            for p in cands:
                try:
                    if os.path.isfile(p) and 0 < os.path.getsize(p) <= MAX_BYTES:
                        with open(p, "rb") as f:
                            data = f.read()
                        if kind_of(data) in ("png", "jpg", "webp"):
                            return data
                except OSError:
                    continue
        return None

    # ---------- resolve one role (never touches the network)
    def resolve(self, game, role, picked=None, running=None):
        """(bytes, mime, source) for a game's icon, logo or hero. Always returns something."""
        if game not in GAMES or role not in ROLES:
            raise ValueError("Unknown game or artwork")
        if role == "icon" and game in SUPPORTED:
            own = icons.custom_icon(game, self.icons_dir)
            if own:
                return own[0], own[1], "custom"
            try:
                got = icons.icon(game, self.icons_dir, picked or {}, running or {}, online=False)
            except OSError:
                got = None
            if got:
                return got[0], got[1], "installed"
        data = self.cached(game, role)
        if data:
            return data, MIME[kind_of(data)], "official"
        data = self.steam_library(game, role)
        if data:
            return data, MIME[kind_of(data)], "steam library"
        where = platforms.installed()
        found = where.get(game) or {}
        if "xbox" in found and role in ("icon", "hero"):
            data = platforms.xbox_picture(found["xbox"], role)
            if data:
                return data, MIME[kind_of(data)], "xbox app"
        if "gog" in found and role == "icon":
            data = platforms.gog_icon(found["gog"])
            if data and kind_of(data) == "ico":
                return data, MIME["ico"], "gog"
        data = included(game, role)
        if data:
            return data, MIME[kind_of(data)], "included"
        data = bundled(game, role)
        if data:
            return data, MIME["svg"], "bundled"
        return placeholder(game, role), MIME["svg"], "name"

    def report(self, settings=None, picked=None, running=None):
        out = {}
        for g in SUPPORTED:
            out[g] = {}
            for r in ROLES:
                data, mime, src = self.resolve(g, r, picked, running)
                out[g][r] = {"source": src, "mime": mime, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16]}
            st = self.status.get(g)
            if st:
                out[g]["fetch"] = st
        return {"games": out, "online": self.online(settings), "version": self.version, "catalogue": len(GAMES)}

    # ---------- background fetching
    def want(self, settings=None):
        """Queue games whose official art is missing or old. Returns how many were queued."""
        if not self.online(settings):
            return 0
        n = 0
        where = platforms.installed()
        for g in GAMES:                         # only games you have through a launcher we can fetch from
            if not ({"steam", "epic"} & set(where.get(g) or {})):
                continue
            meta = self._meta(g)
            fresh = meta and time.time() - meta.get("fetched", 0) < REFRESH_S
            if fresh or g in self.pending or time.monotonic() - self.failed.get(g, -1e9) < RETRY_S:
                continue
            with self.lock:
                self.pending.add(g)
            self.q.put(g)
            n += 1
        if n and (self.worker is None or not self.worker.is_alive()):
            self.worker = threading.Thread(target=self._work, name="vektor-art", daemon=True)
            self.worker.start()
        return n

    def _work(self):
        while True:
            try:
                g = self.q.get(timeout=2.0)
            except queue.Empty:
                return
            while self.busy and self.busy():           # never compete with live motion
                time.sleep(2.0)
            try:
                self.fetch(g)
            finally:
                with self.lock:
                    self.pending.discard(g)

    def fetch(self, game, where=None):
        """Download the icon, logo and hero for one game from the launcher it is installed through (Steam's or
        Epic's own servers). Keeps existing files on any failure; a game you don't have is never fetched."""
        got, errors = {}, []
        where = where if where is not None else (platforms.installed().get(game) or {})
        if "steam" not in where and "epic" in where:
            for role, url in (where["epic"].get("urls") or {}).items():
                if role not in ROLES or not url:
                    continue
                try:
                    got[role] = self._download(url)
                except Exception as e:  # noqa: BLE001 - a bad role never blocks the others
                    errors.append(f"{role}: {type(e).__name__}: {str(e)[:60]}")
        appids = GAMES[game] if "steam" in where else []
        if not where:
            errors.append("not installed through Steam or Epic")
        for appid in appids:
            urls = {}
            try:
                urls = self._asset_urls(appid)
            except Exception as e:      # noqa: BLE001 - any API problem falls back to the plain CDN names
                errors.append(f"asset list: {type(e).__name__}")
            base = self.cdn + f"steam/apps/{appid}/"
            fallbacks = {"hero": [base + "library_hero.jpg"], "logo": [base + "logo.png"], "icon": []}
            for role in ROLES:
                if role in got:
                    continue
                for url in ([urls[role]] if urls.get(role) else []) + fallbacks[role]:
                    try:
                        data = self._download(url)
                    except Exception as e:  # noqa: BLE001 - a bad role never blocks the others
                        errors.append(f"{role}: {type(e).__name__}: {str(e)[:60]}")
                        continue
                    got[role] = data
                    break
        for role, data in got.items():
            self._store(game, role, data)
        ok = bool(got)
        self.status[game] = {"ok": ok, "roles": sorted(got), "errors": errors[:4], "at": int(time.time())}
        if ok:
            self._write_meta(game, {"fetched": time.time(), "roles": sorted(got)})
            self.version += 1
            self.failed.pop(game, None)
        else:
            self.failed[game] = time.monotonic()
        return got

    def _asset_urls(self, appid):
        q = json.dumps({"ids": [{"appid": appid}], "context": {"language": "english", "country_code": "US"},
                        "data_request": {"include_assets": True}}, separators=(",", ":"))
        data = json.loads(self.get(self.api + "?input_json=" + urllib.parse.quote(q), limit=256 * 1024))
        items = data.get("response", {}).get("store_items") or []
        assets = (items[0] if items else {}).get("assets") or {}
        fmt = assets.get("asset_url_format") or ""
        if "${FILENAME}" not in fmt or not re.fullmatch(r"steam/apps/\d+/[\w./${}\-]*(\?t=\d+)?", fmt):
            return {}
        url = lambda name: (self.cdn + fmt.replace("${FILENAME}", name)) if name and re.fullmatch(r"[\w./\-]{3,120}", name) else None
        ci = assets.get("community_icon") or ""
        if ci and not ci.endswith((".jpg", ".png")):
            ci += ".jpg"
        icon = f"{self.community}{appid}/{ci}" if re.fullmatch(r"[0-9a-f]{40}\.(jpg|png)", ci) else None
        return {"hero": url(assets.get("library_hero")), "logo": url(assets.get("library_logo") or assets.get("logo")), "icon": icon}

    def _download(self, url):
        host = urllib.parse.urlparse(url).hostname or ""
        if not url.startswith(("https://", "http://127.0.0.1")) or host not in self.allowed:
            raise ValueError("host not allowed")
        data = self.get(url, limit=MAX_BYTES)
        k = kind_of(data)
        if not data or k not in ("png", "jpg", "webp", "gif"):
            raise ValueError("not a picture")
        return data

    def _store(self, game, role, data):
        k = kind_of(data)
        d = os.path.join(self.dir, game)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, f".{role}.{k}.tmp")
        with open(tmp, "wb") as f:
            f.write(data)
        for ext in ("png", "jpg", "webp", "gif", "ico"):
            p = os.path.join(d, f"{role}.{ext}")
            if ext != k and os.path.isfile(p):
                os.remove(p)
        os.replace(tmp, os.path.join(d, f"{role}.{k}"))

    def _meta(self, game):
        try:
            with open(os.path.join(self.dir, game, "meta.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _write_meta(self, game, meta):
        d = os.path.join(self.dir, game)
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, "meta.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        os.replace(tmp, os.path.join(d, "meta.json"))

    def _http_get(self, url, limit=MAX_BYTES):
        req = urllib.request.Request(url, headers={"User-Agent": "Vektor motion engine (game artwork)"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            if urllib.parse.urlparse(r.geturl()).hostname not in self.allowed:
                raise ValueError("redirected to a host that isn't allowed")
            data = r.read(limit + 1)
        if len(data) > limit:
            raise ValueError("too large")
        return data
