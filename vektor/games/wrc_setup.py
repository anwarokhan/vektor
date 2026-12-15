"""Set up EA SPORTS WRC's UDP telemetry for Vektor without disturbing other tools.

WRC reads Documents/My Games/WRC/telemetry/config.json; each entry there names a packet
"structure" (a JSON file listing channels), an ip, port, frequencyHz and bEnabled.
Vektor:
  * backs up config.json before touching it,
  * appends one entry (structure "vektor") and never edits or removes anyone else's,
  * writes vektor.json next to the game's own structure files, copying their "versions" block,
  * reads the game's own channel type list if it can find one, so the decoder unpacks the right sizes.
"""
import glob
import json
import os
import shutil
import time
from .decoders import WRC_CHANNELS, wrc_format

STRUCTURE_ID = "vektor"
PACKET_ID = "session_update"
DEFAULT_PORT = 20790


def default_folder():
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return os.path.join(docs, "My Games", "WRC", "telemetry")


def _entries(node, out):
    """Find every list entry that looks like a UDP packet config ({structure, packet, port})."""
    if isinstance(node, dict):
        for v in node.values():
            _entries(v, out)
    elif isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node) and any("structure" in x and "port" in x for x in node):
            out.append(node)
        for v in node:
            _entries(v, out)
    return out


def _find_structure_dir(folder, existing_ids):
    for path in glob.glob(os.path.join(folder, "**", "*.json"), recursive=True):
        if os.path.basename(path).lower() == "config.json" or os.sep + "readme" in path.lower():
            continue
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("id") in existing_ids and "packets" in doc:
            return os.path.dirname(path), doc.get("versions")
    return None, None


def _channel_types(folder):
    """Look for the game's channel catalogue (a JSON list of {id/name, type}) and return {name: type}."""
    found = {}
    for path in glob.glob(os.path.join(folder, "**", "*.json"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        items = doc.get("channels") if isinstance(doc, dict) else None
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and "type" in it and (it.get("id") or it.get("name")):
                    found[it.get("id") or it.get("name")] = str(it["type"]).lower()
    return found


def inspect(folder=None):
    folder = folder or default_folder()
    cfg_path = os.path.join(folder, "config.json")
    info = {"folder": folder, "config_found": os.path.isfile(cfg_path), "installed": False, "port": None,
            "structure_dir": None, "types": {}, "problems": []}
    if not info["config_found"]:
        info["problems"].append("config.json not found. Start and quit WRC once so it creates the telemetry folder.")
        return info
    try:
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        info["problems"].append(f"config.json could not be read: {e}")
        return info
    lists = _entries(cfg, [])
    if not lists:
        info["problems"].append("No UDP packet list found in config.json.")
        return info
    ours = [e for lst in lists for e in lst if e.get("structure") == STRUCTURE_ID]
    if ours:
        info["installed"] = True
        info["port"] = ours[0].get("port")
        info["enabled"] = bool(ours[0].get("bEnabled", True))
    ids = {e.get("structure") for lst in lists for e in lst if e.get("structure") != STRUCTURE_ID}
    sdir, _ = _find_structure_dir(folder, ids)
    info["structure_dir"] = sdir
    if sdir is None:
        info["problems"].append("Couldn't find the game's own structure files next to config.json.")
    cat = _channel_types(folder)
    info["types"] = {c: cat.get(c, "float32") for c in WRC_CHANNELS}
    missing = [c for c in WRC_CHANNELS if cat and c not in cat]
    if cat and missing:
        info["problems"].append("This WRC version doesn't list: " + ", ".join(missing))
    return info


def install(folder=None, port=DEFAULT_PORT, frequency=60):
    """Add Vektor's packet. Returns (info, backup_path). Raises ValueError with a readable reason."""
    folder = folder or default_folder()
    info = inspect(folder)
    hard = [p for p in info["problems"] if not p.startswith("This WRC version")]
    if hard:
        raise ValueError(" ".join(hard))
    cfg_path = os.path.join(folder, "config.json")
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    lists = _entries(cfg, [])
    ids = {e.get("structure") for lst in lists for e in lst if e.get("structure") != STRUCTURE_ID}
    sdir, versions = _find_structure_dir(folder, ids)
    backup = cfg_path + time.strftime(".vektor-backup-%Y%m%d-%H%M%S")
    n = 1
    while os.path.exists(backup):          # two repairs in the same second keep both backups
        n += 1
        backup = cfg_path + time.strftime(".vektor-backup-%Y%m%d-%H%M%S") + f"-{n}"
    shutil.copy2(cfg_path, backup)
    structure = {"versions": versions or {"schema": 1, "data": 3}, "id": STRUCTURE_ID,
                 "header": {"channels": []}, "packets": [{"id": PACKET_ID, "channels": list(WRC_CHANNELS)}]}
    with open(os.path.join(sdir, STRUCTURE_ID + ".json"), "w", encoding="utf-8") as f:
        json.dump(structure, f, indent="\t")
    target = lists[0]
    entry = next((e for lst in lists for e in lst if e.get("structure") == STRUCTURE_ID), None)
    if entry is None:
        entry = {}
        target.append(entry)
    entry.update({"structure": STRUCTURE_ID, "packet": PACKET_ID, "ip": "127.0.0.1", "port": int(port),
                  "frequencyHz": int(frequency), "bEnabled": True})
    tmp = cfg_path + ".vektor-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent="\t")
    os.replace(tmp, cfg_path)
    info = inspect(folder)
    return info, backup


def layout(info):
    types = [info.get("types", {}).get(c, "float32") for c in WRC_CHANNELS]
    return wrc_format(types)
