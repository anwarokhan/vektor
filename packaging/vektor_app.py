"""Entry point of the installed Vektor.exe and vektor-cli.exe (PyInstaller builds).

  Vektor.exe [--minimized] [--no-window] [--port N]   start Vektor, like `python -m vektor`
  vektor-cli.exe --run-module vektor.cad.importer F    run one of Vektor's helper modules (used internally)
  Vektor.exe --set-startup on|off                      turn Start with Windows on or off (used by the installer)
  Vektor.exe --quit                                    ask a running Vektor to park, disarm and quit (uninstaller)
"""
import json
import os
import runpy
import sys
import urllib.request


def _quit_running():
    from vektor.core.settings import Settings
    from vektor.platform import window
    url = window.SingleInstance.__new__(window.SingleInstance)
    url.folder = Settings().folder
    base = url.running_url()
    if not base:
        return 0
    try:
        req = urllib.request.Request(base.rstrip("/") + "/api/app_quit", data=b"{}",
                                     headers={"Content-Type": "application/json", "X-Vektor": "1"})
        urllib.request.urlopen(req, timeout=5).read()
    except OSError:
        return 0
    import time
    for _ in range(40):                    # wait up to 10 s for it to park and close
        time.sleep(0.25)
        try:
            urllib.request.urlopen(base.rstrip("/") + "/api/meta", timeout=1)
        except OSError:
            return 0
    return 1


def run(argv):
    if argv[:1] == ["--run-module"] and len(argv) >= 2:
        sys.argv = [argv[1]] + argv[2:]
        runpy.run_module(argv[1], run_name="__main__", alter_sys=True)
        return 0
    if argv[:1] == ["--set-startup"] and len(argv) == 2:
        from vektor.platform import startup
        try:
            startup.set_enabled(argv[1] == "on")
        except (OSError, ValueError):
            return 1
        return 0
    if argv[:1] == ["--quit"]:
        return _quit_running()
    from vektor.__main__ import main
    return main(argv)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
