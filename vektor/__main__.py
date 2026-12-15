"""Run Vektor:  python -m vektor  [--minimized] [--no-window] [--port N]"""
import argparse
import os
import signal
import sys
import threading

from . import APP_NAME, __version__
from .core.engine import Engine
from .core.settings import Settings
from .platform import native, window
from .server.http import Server

HERE = os.path.dirname(os.path.abspath(__file__))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vektor", description=f"{APP_NAME} {__version__} motion engine")
    ap.add_argument("--minimized", action="store_true", help="start in the tray without opening the window")
    ap.add_argument("--no-window", action="store_true", help="never open the window (headless)")
    ap.add_argument("--no-tray", action="store_true", help="don't add a tray icon")
    ap.add_argument("--port", type=int, help="local UI port (default from settings)")
    args = ap.parse_args(argv)

    settings = Settings()
    _log_to_file(settings.folder)
    profile_dir = os.path.join(settings.folder, "window")
    instance = window.SingleInstance(settings.folder)
    if not instance.first:
        # Vektor is already running (maybe only in the tray): show its window instead of starting again
        url = instance.running_url()
        if url and not args.no_window and not _ask_to_show(url):
            window.show(url, profile_dir)
        print(f"{APP_NAME} is already running.", flush=True)
        return 0
    engine = Engine(settings)
    engine.start()
    server = Server(engine, args.port or int(settings.get("ui_port", 47320)))
    server.start()
    instance.publish(server.url)
    hidden = bool(args.minimized or settings.get("start_minimized"))
    want_tray = os.name == "nt" and not args.no_tray
    shell = None
    if not args.no_window and native.available():
        try:   # Vektor's own window (WebView2); otherwise the Chrome/Edge app window below
            shell = native.Shell(server.url, os.path.join(settings.folder, "webview"), hidden, want_tray,
                                 lambda: quit_all())
        except Exception as e:  # noqa: BLE001
            print(f"Native window unavailable, using the browser window: {e}", file=sys.stderr)
            shell = None
    open_ui = shell.show_main if shell else (lambda: window.show(server.url, profile_dir))
    engine.ui_show = open_ui                                 # POST /api/ui_show (a second launch)

    print(f"{APP_NAME} {__version__} running at {server.url}" + (" in its own window" if shell else ""), flush=True)
    if not shell and not (hidden or args.no_window):
        open_ui()

    done = threading.Event()

    def quit_all(*_):
        if os.name == "nt":
            try:                                   # the HUD panel is its own window; close it with Vektor
                from .platform import overlay
                overlay.close_hud()
            except Exception:  # noqa: BLE001 - quitting must never fail because of the HUD
                pass
        if done.is_set():
            return
        done.set()
        engine.shutdown()
        server.stop()
        if tray_box:
            tray_box[0].quit()

    tray_box = []
    if shell:
        # The window owns the main thread, so the tray icon runs its own message loop on a second thread.
        if want_tray:
            ready = threading.Event()

            def tray_thread():
                try:
                    from .platform.tray import Tray
                    t = Tray(os.path.join(HERE, "ui", "assets", "vektor.ico"), lambda: engine.ui_show(),
                             lambda: engine.do("estop"), lambda: threading.Thread(target=shell.quit, daemon=True).start())
                    tray_box.append(t)
                except Exception as e:  # noqa: BLE001 - keep running without a tray
                    print(f"Tray icon unavailable: {e}", file=sys.stderr)
                    shell.has_tray = False
                    return
                finally:
                    ready.set()
                t.run()
            threading.Thread(target=tray_thread, name="vektor-tray", daemon=True).start()
            ready.wait(5)
        engine.app_quit = lambda: threading.Thread(target=shell.quit, daemon=True).start()
        try:
            shell.run()                   # until Quit closes every window
        except Exception as e:  # noqa: BLE001 - WebView2 couldn't start: carry on with the browser window
            import traceback
            traceback.print_exc()
            print(f"Vektor's own window couldn't start ({e}); using the browser window instead.", file=sys.stderr, flush=True)
            if not shell.quitting and not done.is_set():
                engine.ui_show = lambda: window.show(server.url, profile_dir)
                if not hidden:
                    window.show(server.url, profile_dir)
                engine.app_quit = quit_all
                while not done.wait(0.5):
                    pass
        quit_all()
        return 0

    tray = None
    if os.name == "nt" and not args.no_tray:
        try:
            from .platform.tray import Tray
            tray = Tray(os.path.join(HERE, "ui", "assets", "vektor.ico"), open_ui,
                        lambda: engine.do("estop"), quit_all)
        except Exception as e:  # keep running without a tray
            print(f"Tray icon unavailable: {e}", file=sys.stderr)
            tray = None
    engine.app_quit = tray.quit if tray else quit_all      # POST /api/app_quit (used by the uninstaller)
    if tray:
        tray.run()
        if not done.is_set():
            quit_all()
    else:
        signal.signal(signal.SIGINT, quit_all)
        try:
            signal.signal(signal.SIGTERM, quit_all)
        except (ValueError, AttributeError):
            pass
        try:
            while not done.wait(0.5):
                pass
        except KeyboardInterrupt:
            quit_all()
    return 0


def _log_to_file(folder):
    """With no console (pythonw, Vektor.exe) print output and errors go to %APPDATA%\\Vektor\\vektor.log."""
    if sys.stdout is not None and sys.stderr is not None:
        try:
            if sys.stdout.isatty():
                return
        except (AttributeError, ValueError):
            pass
        if not getattr(sys, "frozen", False) and os.path.basename(sys.executable).lower() != "pythonw.exe":
            return
    try:
        path = os.path.join(folder, "vektor.log")
        if os.path.isfile(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + ".old")
        f = open(path, "a", encoding="utf-8", buffering=1)
        import datetime
        f.write(f"\n--- {APP_NAME} {__version__} started {datetime.datetime.now():%Y-%m-%d %H:%M:%S} ({sys.executable}, Python {sys.version.split()[0]})\n")
        sys.stdout = sys.stderr = f
    except OSError:
        pass


def _ask_to_show(url):
    """Ask the running Vektor to bring its own window forward. False if it can't (then open the page)."""
    import urllib.request
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/ui_show", data=b"{}",
                                     headers={"Content-Type": "application/json", "X-Vektor": "1"})
        return urllib.request.urlopen(req, timeout=3).status == 200
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(main())
