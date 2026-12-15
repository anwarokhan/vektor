"""App settings in %APPDATA%\\Vektor\\settings.json (or $VEKTOR_HOME), written atomically."""
import copy
import json
import os
import threading

DEFAULTS = {
    "rig": "sfx4",                 # sfx4 | knauf6 | none
    "port": "",
    "auto_connect": True,
    "game": "auto",
    "intensity": 0.6,              # master 0..1
    "ramp_s": 1.5,                 # ramp in/out time
    "max_speed": 3.0,              # full-scale moves per second allowed at the output
    "park_after_s": 0.35,          # stale data -> park at neutral
    "auto_disarm_s": 120.0,        # parked this long -> disarm
    "accept_lan_telemetry": False,
    "port_codemasters": 20777,
    "port_wrc": 20790,
    "flight_input": "auto",        # auto | gamepad | joystick
    "flight_invert_pitch": False,
    "start_minimized": False,
    "ui_port": 47320,
    "sfx4_config": {},
    "knauf6": {},
    "wrc_layout": None,
    "rig_profile": "Default",
    "sfx4_layout": None,           # filled from rigs_config.SFX4_LAYOUT
    "hex_layout": None,            # filled from rigs_config.HEX_LAYOUT
    "game_paths": {},              # game -> .exe you picked (used for its icon)
    "ui_theme": "vektor",          # colour theme id from ui/themes.json (display only)
    "art_online": True,            # fetch official game art from Steam in the background when online
    "dashboard": None,             # Drive page layout (display only)
    "hud": None,                   # HUD / stream view options (display only)
    "default_rig": "",             # rig profile the Garage offers when Vektor opens on another one ("" = none)
}


def home():
    path = os.environ.get("VEKTOR_HOME")
    if not path:
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
        path = os.path.join(base, "Vektor")
    os.makedirs(path, exist_ok=True)
    return path


class Settings:
    def __init__(self, folder=None):
        self.folder = folder or home()
        self.path = os.path.join(self.folder, "settings.json")
        self.lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        self.rev = 0                    # goes up on every change, so readers can tell when to recompute
        try:
            with open(self.path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in DEFAULTS:
                        self.data[k] = v
        except (OSError, ValueError):
            pass

    def get(self, key, default=None):
        with self.lock:
            return copy.deepcopy(self.data.get(key, default))

    def update(self, **values):
        with self.lock:
            for k, v in values.items():
                if k in DEFAULTS:
                    self.data[k] = v
            self.rev += 1
            self._save()

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)
