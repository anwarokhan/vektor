"""Server side of CAD import: store the upload, read it in a separate low-priority process, keep the
proposal until the user saves it. Nothing here changes the active rig."""
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid

from . import detect as D
from . import upper as U
from ..platform import proc

MAX_UPLOAD = 400 << 20
TIMEOUT_S = 180
_lock = threading.Lock()
_proposals = {}          # upload id -> proposal (kept for an hour)


def _folder(home):
    d = os.path.join(home, "cad")
    os.makedirs(d, exist_ok=True)
    return d


def safe_file(name):
    base = os.path.basename(str(name or "")).strip() or "model.step"
    base = re.sub(r"[^\w.\- ()]", "_", base)[:120]
    return base


def import_bytes(home, name, stream, n):
    fname = safe_file(name)
    path = os.path.join(_folder(home), time.strftime("%Y%m%d-%H%M%S-") + fname)
    left = n
    with open(path + ".part", "wb") as f:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                raise ValueError("The upload stopped early.")
            f.write(chunk)
            left -= len(chunk)
    os.replace(path + ".part", path)
    flags = 0x00004000 | 0x08000000 if os.name == "nt" else 0       # below-normal priority, no console window
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        res = subprocess.run(proc.module_cmd("vektor.cad.importer") + [path], cwd=root, env=env,
                             capture_output=True, text=True, timeout=TIMEOUT_S, creationflags=flags,
                             preexec_fn=(lambda: os.nice(10)) if os.name != "nt" else None)
    except subprocess.TimeoutExpired:
        raise ValueError(f"Reading the model took longer than {TIMEOUT_S} s. Export only the rig (not the whole room) and try again.")
    try:
        proposal = json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise ValueError("Couldn't read the model: " + (res.stderr.strip().splitlines() or ["unknown error"])[-1][:200])
    if isinstance(proposal.get("source"), dict):
        proposal["source"]["file"] = fname          # the name you picked, not the stored copy's
    pid = uuid.uuid4().hex[:12]
    with _lock:
        now = time.time()
        for k in [k for k, v in _proposals.items() if now - v["at"] > 3600]:
            del _proposals[k]
        _proposals[pid] = {"at": now, "p": proposal, "file": fname}
    proposal["id"] = pid
    return proposal


def with_model(upper, model):
    """The cockpit placed and sized by the model's own frame (its reference point is the frame's middle and
    bottom), with the centre of mass kept where it was measured."""
    ref, size = model["ref"], model["size"]
    com = [upper.get("side", 0) + upper.get("com_side", 0), upper.get("height", 0) + upper.get("com_height", 0),
           upper.get("forward", 0) + upper.get("com_forward", 0)]
    out = dict(upper, length=size["length"], width=size["width"], forward=ref[2], side=ref[0], height=round(max(0.0, ref[1]), 1))
    out.update(com_forward=round(com[2] - ref[2], 1), com_side=round(com[0] - ref[0], 1), com_height=round(max(0.0, com[1] - out["height"]), 1))
    return out


def save(engine, body):
    """Turn a reviewed proposal into a saved rig (body: id, option, name, stroke, overwrite). Never activates it."""
    with _lock:
        rec = _proposals.get(str(body.get("id")))
    if not rec or not rec["p"].get("ok"):
        raise ValueError("That import has expired. Import the model again.")
    p = rec["p"]
    opts = p["forward_options"]
    i = int(body.get("option", 0))
    if not 0 <= i < len(opts):
        raise ValueError("Pick which way is forward.")
    o = opts[i]
    # the upper rig: the groups ticked in the review (or, untouched, the ones Vektor sorted there)
    ticked = body.get("upper_groups")
    if ticked is None:
        ticked = [g["id"] for g in p.get("groups") or [] if g["kind"] == "upper"]
    if not isinstance(ticked, list) or not all(isinstance(g, str) for g in ticked):
        raise ValueError("Tick the parts that make up the upper rig.")
    at = o.get("parts_at") or {}
    unknown = [g for g in ticked if g not in at]
    if unknown:
        raise ValueError("Some of the ticked parts aren't in this model. Import it again.")
    screens = {g["id"] for g in p.get("groups") or [] if g.get("screens")}
    upper = D.upper_rig([at[g] for g in ticked], frame=[at[g] for g in ticked if g not in screens])
    # the upper rig part by part, drawn in place of Vektor's generic one (display only)
    items = [it for g in ticked for it in (o.get("model_at") or {}).get(g, [])]
    model = U.assemble(items, o.get("extrusion"), rec["file"]) if items else None
    if model and upper:
        from ..core import upper_models
        upper = with_model(upper, model)
        upper.update(model=upper_models.save(engine.home, model), model_name=rec["file"][:80])
    meta = {"source": "cad", "file": rec["file"], "format": p["source"].get("format"), "imported": time.strftime("%Y-%m-%d %H:%M"),
            "confidence": p.get("confidence"), "summary": p.get("summary"), "evidence": p.get("evidence"),
            "warnings": p.get("warnings"), "forward_deg": o["deg"],
            "upper_groups": [g["name"] for g in p.get("groups") or [] if g["id"] in ticked]}
    if p["kind"] == "upper":
        if not upper:
            raise ValueError("Tick at least one part of the upper rig.")
        target = body.get("target") or engine.settings.get("rig_profile")
        ck = {k: upper[k] for k in ("model", "model_name", "length", "width", "com_forward", "com_side", "com_height", "com_from") if k in upper}
        return engine.do("rig_upper_model", {"target": target, "cockpit": ck}, wait=True, timeout=5)
    if p["kind"] == "knauf6":
        ck = upper or body.get("cockpit") or {}
        if not ck:
            # no upper rig in the model: the standard one, scaled down for a desktop-size platform
            k = min(1.0, max(0.15, float(o["fit"].get("rod_length", 320)) / 320.0))
            if k < 0.8:
                from ..core.rigs_config import HEX_COCKPIT
                ck = {a: round(v * k, 1) for a, v in HEX_COCKPIT.items()}
        data = {"rig": "knauf6", "hex_layout": {"preset": "imported", "template": "custom", "legs": o["legs"],
                                                "params": o["fit"], "cockpit": ck}}
    else:
        stroke = float(body.get("stroke") or p.get("stroke") or 100)
        if not 10 <= stroke <= 500:
            raise ValueError("The stroke must be between 10 and 500 mm.")
        lay = o["sfx4_layout"]
        pos = lay["positions"]
        length = (pos["fl"][1] + pos["fr"][1]) / 2 - (pos["rl"][1] + pos["rr"][1]) / 2
        width = ((pos["fl"][0] - pos["fr"][0]) + (pos["rl"][0] - pos["rr"][0])) / 2
        # geometry from the model; motion amounts, speeds and steps stay at Vektor's defaults until you change them
        margin = min(5.0, max(1.0, round(stroke * 0.05, 1)))
        cfg = {"length": round(length, 1), "width": round(width, 1), "travel": stroke, "margin": margin,
               "center": round(stroke / 2, 1)}
        if upper:
            lay = dict(lay, cockpit=upper)
        data = {"rig": "sfx4", "sfx4_layout": lay, "sfx4_config": cfg}
        meta["stroke"] = stroke
    return engine.do("rig_import", {"name": body.get("name"), "data": data, "meta": meta, "overwrite": bool(body.get("overwrite"))},
                     wait=True, timeout=5)
