"""Upper-rig models from CAD imports (frame bars, monitors, seat, wheel...), kept as files of their own.

A rig profile only names its model (cockpit.model, a 12-character id made from the content), so the live
state the app streams many times a second stays small, and two rigs with the same upper rig share one file.
Display only: nothing here changes motion.
"""
import hashlib
import json
import os
import re

ID = re.compile(r"^[0-9a-f]{12}$")
MAX_BYTES = 4 << 20


def folder(home):
    return os.path.join(home, "upper")


def save(home, model):
    text = json.dumps(model, separators=(",", ":"), sort_keys=True)
    if len(text) > MAX_BYTES:
        raise ValueError("The upper rig in this model is too detailed to keep. Leave some parts out.")
    mid = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    os.makedirs(folder(home), exist_ok=True)
    path = os.path.join(folder(home), mid + ".json")
    if not os.path.exists(path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    return mid


def load(home, mid):
    if not isinstance(mid, str) or not ID.match(mid):
        return None
    try:
        with open(os.path.join(folder(home), mid + ".json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) and isinstance(m.get("items"), list) else None
