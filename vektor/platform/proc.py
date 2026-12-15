"""How Vektor starts its own helper processes (model import, style search), from source or as an installed app.

From source the helper is `python -B -m <module>`. In the installed app (a PyInstaller build) there is no
python.exe, so the console twin of Vektor.exe, vektor-cli.exe, runs the module instead: it is the same program
built with a console so the helper's output can be read through a pipe.
"""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))


def module_cmd(module):
    if FROZEN:
        here = os.path.dirname(sys.executable)
        cli = os.path.join(here, "vektor-cli.exe" if os.name == "nt" else "vektor-cli")
        return [cli if os.path.isfile(cli) else sys.executable, "--run-module", module]
    return [sys.executable, "-B", "-m", module]


def app_cmd(*args):
    """The command that starts Vektor itself (used by Start with Windows)."""
    if FROZEN:
        return [sys.executable, *args]
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return [w if os.path.isfile(w) else exe, "-m", "vektor", *args]
