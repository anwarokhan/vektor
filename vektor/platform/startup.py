"""Start-with-Windows toggle: a small .vbs in the user's Startup folder that launches Vektor hidden, in the tray.

Works for both the installed app (Vektor.exe --minimized) and a copy run from source (pythonw -m vektor
--minimized). The installer's "Start Vektor with Windows" box runs `Vektor.exe --set-startup on`, so the
app's own switch in Settings and the installer manage the same file.
"""
import os
import sys

from . import proc

NAME = "Vektor.vbs"


def startup_folder():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def enabled():
    folder = startup_folder()
    return bool(folder) and os.path.isfile(os.path.join(folder, NAME))


def set_enabled(on):
    folder = startup_folder()
    if os.name != "nt" or not folder:
        raise ValueError("Start with Windows only works on Windows.")
    path = os.path.join(folder, NAME)
    if not on:
        if os.path.isfile(path):
            os.remove(path)
        return False
    cmd = proc.app_cmd("--minimized")
    root = (os.path.dirname(sys.executable) if proc.FROZEN
            else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    q = lambda s: s.replace('"', '""')
    line = " ".join(f'""{q(a)}""' if i == 0 else q(a) for i, a in enumerate(cmd))
    script = (
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.CurrentDirectory = "{q(root)}"\r\n'
        f'sh.Run "{line}", 0, False\r\n'
    )
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    return True
