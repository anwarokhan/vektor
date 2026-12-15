"""Local web server for the Vektor window (127.0.0.1 only).

GET  /                    the app
GET  /api/meta            games, axes, presets, rig types
GET  /api/state           latest engine snapshot
GET  /api/stream          Server-Sent Events, about 30 snapshots per second
GET  /api/profile?game=x  tuning profile for a game
GET  /api/ports           serial ports
GET  /api/recordings      saved recordings
GET  /api/wrc             WRC telemetry setup check
POST /api/profile         {game, profile}
POST /api/action          {kind, value}

POSTs must carry the X-Vektor header and JSON; requests must name this machine in Host.
Together that keeps web pages in your normal browser from poking the rig.
"""
import json
import mimetypes
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import __version__, STAGE
from ..core.profiles import AXIS_DEFAULT, GAMES, PRESETS, default_profile
from ..core import rigs_config as RC
from ..core.recorder import list_recordings
from ..core.telemetry import AXES
from ..games import catalog, wrc_setup
from ..platform import win32
from ..rigs import SIM_PORT

UI_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui")
STREAM_HZ = 30


def _finite(v):
    """Replace NaN and infinity with None so the browser's JSON parser never rejects a snapshot."""
    if isinstance(v, float):
        return v if v == v and v not in (float("inf"), float("-inf")) else None
    if isinstance(v, dict):
        return {k: _finite(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_finite(x) for x in v]
    return v


def dumps(obj, **kw):
    try:
        return json.dumps(obj, allow_nan=False, **kw)
    except ValueError:
        return json.dumps(_finite(obj), allow_nan=False, **kw)


def check_recording(folder, value):
    """Read a whole recording before the engine replays it, so a damaged file is refused here with a
    reason instead of failing inside the motion loop."""
    from ..core import recorder as R
    name = R.safe_name((value or {}).get("name") if isinstance(value, dict) else None)
    try:
        R.Replay(os.path.join(folder, name))
    except Exception as e:       # any reading problem means the engine must never see this file
        why = "it's empty" if isinstance(e, ValueError) and "empty" in str(e).lower() else "the file is damaged or incomplete"
        raise ValueError(f"Can't replay {name}: {why}.") from None


def make_handler(engine, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    from ..cad import service as cad
    from ..games.art import Art
    art = Art(engine.home)
    art.busy = lambda: engine.safety.state != "off"          # no downloads while the rig is armed

    class Handler(BaseHTTPRequestHandler):
        server_version = "Vektor/" + __version__
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        # ---- helpers
        def _host_ok(self):
            return self.headers.get("Host", "") in allowed_hosts

        def _send(self, code, body, ctype="application/json", extra=None):
            if isinstance(body, (dict, list)) or body is None:
                body = dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            extra = dict(extra or {})
            self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 256 * 1024:
                raise ValueError("Request too large")
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        # ---- GET
        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            url = urlparse(self.path)
            path = url.path
            q = parse_qs(url.query)
            try:
                if path == "/api/state":
                    return self._send(200, engine.state())
                if path == "/api/stream":
                    return self._stream()
                if path == "/api/meta":
                    return self._send(200, {
                        "version": __version__, "stage": STAGE, "axes": AXES, "axis_default": AXIS_DEFAULT,
                        "games": {k: {"name": v[0], "kind": v[1], "short": v[2]} for k, v in GAMES.items()},
                        "presets": list(PRESETS), "rigs": {"sfx4": "SFX4 4DOF", "knauf6": "6DOF hexapod"},
                        "hex_templates": RC.HEX_TEMPLATES, "hex_params": RC.HEX_PARAMS,
                        "sims": catalog.listing(GAMES), "sim_groups": catalog.GROUPS})
                if path == "/api/upper_model":
                    from ..core import upper_models
                    m = upper_models.load(engine.home, (q.get("id") or [""])[0])
                    if m is None:
                        return self._send(404, {"error": "No such upper-rig model."})
                    return self._send(200, m, extra={"Cache-Control": "max-age=31536000, immutable"})
                if path == "/api/profile":
                    game = (q.get("game") or [""])[0]
                    if game not in GAMES:
                        return self._send(404, {"error": "Unknown game"})
                    return self._send(200, {"game": game, "profile": engine.profiles.get(game),
                                            "default": default_profile(game)})
                if path == "/api/ports":
                    ports = win32.serial_ports()
                    return self._send(200, {"ports": ports, "sim": SIM_PORT})
                if path == "/api/recordings":
                    return self._send(200, {"recordings": list_recordings(engine.rec_dir)})
                if path.startswith("/api/icon/") and path.endswith(".png"):       # older pages: same as the art icon
                    path = "/api/art/" + path[len("/api/icon/"):-4] + "/icon"
                if path == "/api/art":
                    s = engine.settings.snapshot()
                    art.want(s)                                    # background; this request doesn't wait
                    return self._send(200, art.report(s, s.get("game_paths") or {}, dict(engine.sources.exe_paths)))
                if path.startswith("/api/art/"):
                    parts = path.split("/")
                    if len(parts) != 5:
                        return self._send(404, {"error": "not found"})
                    game, role = parts[3], parts[4]
                    try:
                        data, mime, src = art.resolve(game, role, engine.settings.get("game_paths") or {}, dict(engine.sources.exe_paths))
                    except ValueError:
                        return self._send(404, {"error": "unknown game or artwork"})
                    return self._send(200, data, mime, {"Cache-Control": "no-cache", "X-Vektor-Art": src})
                if path == "/api/customicons":
                    from ..platform import icons
                    folder = os.path.join(engine.home, "icons")
                    return self._send(200, {"games": [g for g in icons.GAMES if icons.custom_icon(g, folder)]})
                if path == "/api/rigprofiles":
                    return self._send(200, engine._rig_profiles_info())
                if path == "/api/garage":
                    return self._send(200, engine.garage())
                if path == "/api/hud":                  # read only: is the HUD in Move mode (the page shows a grip)
                    from ..platform import overlay
                    from ..core import themes
                    return self._send(200, {"moving": overlay.moving(), "open": overlay.is_open(),
                                            "theme": themes.valid(engine.settings.get("ui_theme"))})
                if path == "/api/flight":               # flight recorder saves, newest first
                    return self._send(200, {"saves": engine.flight.list(), "seconds": 60})
                if path.startswith("/api/flight/"):
                    name = path[len("/api/flight/"):]
                    try:
                        if "download" in q:
                            with open(engine.flight.path(name), "rb") as f:
                                blob = f.read()
                            return self._send(200, blob, "application/gzip",
                                              {"Content-Disposition": f'attachment; filename="{name}"'})
                        return self._send(200, engine.flight.load(name))
                    except (ValueError, OSError) as e:
                        return self._send(404, {"error": str(e)})
                if path == "/api/session":
                    out = engine.stats.live()
                    if q.get("timeline"):
                        out["timeline"] = engine.stats.timeline_live()
                    return self._send(200, out)
                if path == "/api/sessions":
                    return self._send(200, {"sessions": engine.stats.list()})
                if path.startswith("/api/sessions/"):
                    return self._send(200, engine.stats.get(path.rsplit("/", 1)[1]))
                if path == "/api/styles":            # worked out in a separate process
                    from ..core import tailor
                    name = (q.get("rig") or [""])[0]
                    rig = engine.rig_profiles.get(RC.safe_name(name)) if name else tailor.rig_from_settings(engine.settings.snapshot())
                    return self._send(200, tailor.call({"op": "catalogue", "game": (q.get("game") or ["ac"])[0], "rig": rig}))
                if path == "/api/cockpit":
                    return self._static("/assets/cockpit.json")
                if path == "/api/wrc":
                    return self._send(200, wrc_setup.inspect())
                if path == "/themes.css":
                    from ..core import themes
                    return self._send(200, themes.css(), "text/css; charset=utf-8", {"Cache-Control": "no-cache"})
                return self._static(path)
            except ConnectionError:        # the window closed mid-request (WinError 10053/10054, broken pipe)
                return None
            except (ValueError, OSError, KeyError, TypeError) as e:
                return self._send(400, {"ok": False, "error": str(e)})

        def _static(self, path):
            if path in ("", "/"):
                path = "/index.html"
            full = os.path.normpath(os.path.join(UI_DIR, path.lstrip("/")))
            if not full.startswith(os.path.normpath(UI_DIR) + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if full.endswith(".js"):
                ctype = "text/javascript"
            with open(full, "rb") as f:
                body = f.read()
            extra = {}
            if full.endswith(".html") and b'data-theme="vektor"' in body:
                # paint the saved theme from the first frame; the id is checked against the catalog
                from ..core import themes
                tid = themes.valid(engine.settings.get("ui_theme"))
                body = body.replace(b'data-theme="vektor"', f'data-theme="{tid}"'.encode(), 1)
            if full.endswith(".html"):
                # the HUD page may be previewed inside Vektor's own window; nothing else may frame a page
                extra["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
                                                    "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
                                                    + ("frame-ancestors 'self'" if full.endswith("overlay.html") else "frame-ancestors 'none'"))
            return self._send(200, body, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""), extra)

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            last = None
            ping = time.monotonic()
            while engine.running:
                snap = engine.state()
                if snap and snap.get("t") != last:
                    last = snap.get("t")
                    self.wfile.write(b"data: " + dumps(snap, separators=(",", ":")).encode() + b"\n\n")
                    self.wfile.flush()
                    ping = time.monotonic()
                elif time.monotonic() - ping > 10:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    ping = time.monotonic()
                time.sleep(1.0 / STREAM_HZ)

        # ---- POST
        def do_POST(self):
            path = urlparse(self.path).path
            ctype = self.headers.get("Content-Type") or ""
            if path == "/api/cad/import" and self._host_ok() and self.headers.get("X-Vektor") == "1" \
                    and ctype.startswith("application/octet-stream"):
                return self._cad_import()
            if not self._host_ok() or self.headers.get("X-Vektor") != "1" or not ctype.startswith("application/json"):
                return self._send(403, {"error": "forbidden"})
            try:
                body = self._json_body()
                if path == "/api/ui_show":              # a second launch: bring Vektor's window forward
                    fn = getattr(engine, "ui_show", None)
                    if not callable(fn):
                        raise ValueError("No window in this mode.")
                    threading.Thread(target=fn, name="vektor-show", daemon=True).start()
                    return self._send(200, {"ok": True, "result": "shown"})
                if path == "/api/app_quit":             # park, disarm and quit Vektor (the uninstaller uses this)
                    fn = getattr(engine, "app_quit", None)
                    if not callable(fn):
                        raise ValueError("Quitting from here isn't available in this mode.")
                    threading.Thread(target=fn, name="vektor-quit", daemon=True).start()
                    return self._send(200, {"ok": True, "result": "quitting"})
                if path == "/api/action":
                    if body.get("kind") == "replay" and body.get("value"):
                        check_recording(engine.rec_dir, body.get("value"))
                    result = engine.do(str(body.get("kind")), body.get("value"), wait=True)
                    return self._send(200, {"ok": True, "result": result})
                if path == "/api/pickexe":
                    from ..platform import icons
                    game = str(body.get("game"))
                    if game not in icons.GAMES:
                        raise ValueError("Unknown game")
                    exe = icons.pick_exe(f"Choose the .exe for {game}")   # blocks this request only
                    if not exe:
                        return self._send(200, {"ok": True, "result": None})
                    return self._send(200, {"ok": True, "result": engine.do("game_path", {"game": game, "path": exe}, wait=True)})
                if path == "/api/pickicon":
                    from ..platform import icons
                    game = str(body.get("game"))
                    if game not in icons.GAMES:
                        raise ValueError("Unknown game")
                    folder = os.path.join(engine.home, "icons")
                    if body.get("clear"):
                        icons.clear_custom(game, folder)
                        return self._send(200, {"ok": True, "result": "cleared"})
                    img = icons.pick_image(f"Choose a picture for {GAMES[game][0]}")   # blocks this request only
                    if not img:
                        return self._send(200, {"ok": True, "result": None})
                    return self._send(200, {"ok": True, "result": icons.set_custom(game, folder, img)})
                if path == "/api/profile":
                    p = engine.put_profile(body.get("game"), body.get("profile") or {})
                    return self._send(200, {"ok": True, "profile": p})
                if path == "/api/ghost":               # compare two profiles on a recording, offline (ghost.py)
                    from ..core import recorder as R, tailor
                    from ..core.profiles import GAMES as _G
                    name = R.safe_name(body.get("name"))
                    rec = os.path.join(engine.rec_dir, name)
                    try:
                        import gzip as _gz
                        with _gz.open(rec, "rt", encoding="utf-8") as f:
                            head = json.loads(f.readline())
                    except (OSError, ValueError):
                        raise ValueError("Can't read that recording.")
                    game = head.get("game") if head.get("game") in _G else "ac"
                    rig = tailor.rig_from_settings(engine.settings.snapshot())
                    styles = None
                    profs, names = [], []
                    for spec in (body.get("a"), body.get("b")):
                        spec = str(spec or "current")
                        if spec == "current":
                            profs.append(engine.profile_for(game))
                            names.append("Your profile")
                        elif spec.startswith("style:"):
                            if styles is None:
                                styles = tailor.call({"op": "catalogue", "game": game, "rig": rig})
                            st = next((x for x in styles.get("styles", []) if x["id"] == spec[6:]), None)
                            if not st:
                                raise ValueError("That style doesn't fit this game.")
                            profs.append(st["profile"])
                            names.append(st["name"])
                        else:
                            raise ValueError("Pick your profile or a style.")
                    res = tailor.call({"op": "ghost", "path": rec, "profiles": profs, "names": names,
                                       "axes": list(engine.rig.axes), "game": game}, timeout=120)
                    res["game"] = game
                    return self._send(200, {"ok": True, "result": res})
                if path == "/api/demo_lap":         # writes a recording file; replaying it is a separate, normal action
                    from ..core import demo_lap
                    return self._send(200, {"ok": True, "result": demo_lap.write(engine.rec_dir)})
                if path == "/api/session/delete":
                    engine.stats.delete(body.get("id"))
                    return self._send(200, {"ok": True, "sessions": engine.stats.list()})
                if path == "/api/tailor":
                    from ..core import tailor
                    rig = tailor.rig_from_settings(engine.settings.snapshot())
                    return self._send(200, {"ok": True, "result": tailor.call({"op": "fit", "game": body.get("game"),
                                                                               "profile": body.get("profile"), "rig": rig})})
                if path == "/api/cad/save":
                    return self._send(200, {"ok": True, "result": cad.save(engine, body)})
                if path == "/api/ui":               # display only: dashboard layout and HUD options
                    from ..core import ui_prefs
                    upd = ui_prefs.clean(body)
                    engine.settings.update(**upd)
                    return self._send(200, {"ok": True, "result": upd})
                if path == "/api/hud":              # the in-game HUD window (Windows); display only
                    from ..core import ui_prefs
                    from ..platform import overlay
                    if "move" in body and "on" not in body:       # Move HUD on/off without reopening it
                        found = overlay.set_move(bool(body.get("move")))
                        return self._send(200, {"ok": True, "result": {"open": found, "moving": overlay.moving()}})
                    if not body.get("on"):
                        return self._send(200, {"ok": True, "result": {"open": False, "closed": overlay.close_hud()}})
                    prev = engine.settings.get("hud") or {}
                    h = ui_prefs.clean({"hud": body})["hud"]
                    if "pos" not in body and prev.get("pos") and prev.get("corner") == h["corner"]:
                        h["pos"] = prev["pos"]                     # keep where it was dragged until a corner is picked

                    def moved(pos):
                        cur = dict(engine.settings.get("hud") or h)
                        cur["pos"] = pos
                        engine.settings.update(hud=cur)
                    engine.settings.update(hud=h)
                    ok, msg = overlay.open_hud(f"http://127.0.0.1:{port}/overlay.html?" + ui_prefs.query(h, "hud"),
                                               os.path.join(engine.home, "window"), h["opacity"], h["clickthrough"], h["corner"],
                                               overlay.size_for(h["layout"], h["size"]), h.get("pos"), moved)
                    return self._send(200, {"ok": True, "result": {"open": ok, "message": msg, "moving": overlay.moving()}})
                if path == "/api/theme":            # display only: never touches motion settings
                    from ..core import themes
                    tid = str(body.get("id") or "")
                    if tid not in themes.ids():
                        raise ValueError("Unknown theme")
                    engine.settings.update(ui_theme=tid)
                    return self._send(200, {"ok": True, "result": tid})
                return self._send(404, {"error": "not found"})
            except ConnectionError:
                return None
            except (ValueError, TypeError, KeyError, TimeoutError, OSError) as e:
                return self._send(400, {"ok": False, "error": str(e)})

        def _cad_import(self):
            """Upload a rig model (raw bytes) and get a proposal back. Parsing runs in its own process."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= cad.MAX_UPLOAD:
                    raise ValueError(f"Pick a model under {cad.MAX_UPLOAD >> 20} MB.")
                name = (parse_qs(urlparse(self.path).query).get("name") or ["model.step"])[0]
                result = cad.import_bytes(engine.home, name, self.rfile, n)
                return self._send(200, {"ok": True, "result": result})
            except ConnectionError:
                return None
            except (ValueError, OSError) as e:
                return self._send(400, {"ok": False, "error": str(e)})

        def do_OPTIONS(self):
            self._send(403, {"error": "forbidden"})

    return Handler


class Server:
    def __init__(self, engine, port):
        self.port = port
        self.httpd = None
        for p in [port] + list(range(port + 1, port + 10)):
            try:
                self.httpd = ThreadingHTTPServer(("127.0.0.1", p), make_handler(engine, p))
                self.port = p
                break
            except OSError:
                continue
        if self.httpd is None:
            raise OSError("No free local port for the Vektor window")
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="vektor-http", daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/"

    def start(self):
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
