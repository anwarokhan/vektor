"""Fusion script: export the open design for Vektor's rig import (File → .vektor-cad.json).

Install: Utilities → Scripts and Add-Ins → Scripts → + → pick this folder. Run it with your rig open.
It writes, for every visible part: its name, component, world transform and its box in its own axes,
and for every joint: its type, origin and axis. Ball joints give Vektor exact joint centres and revolute
joints give exact motor shaft axes, so the import is more precise than from a STEP file.
Read only: nothing in your design is changed. Units are written in millimetres.
"""
import json
import os
import traceback

import adsk.core
import adsk.fusion

CM = 10.0       # Fusion's internal unit is the centimetre


def _matrix(m):
    a = m.asArray()
    return [[a[0], a[1], a[2], a[3] * CM], [a[4], a[5], a[6], a[7] * CM], [a[8], a[9], a[10], a[11] * CM], [0, 0, 0, 1]]


def _point(p):
    return [p.x * CM, p.y * CM, p.z * CM]


def _vec(v):
    return [v.x, v.y, v.z]


def _local_box(occ):
    """The part's box in its own axes, from the component's bodies in component space."""
    comp = occ.component
    lo, hi = [1e18] * 3, [-1e18] * 3
    found = False
    for b in comp.bRepBodies:
        bb = b.boundingBox
        for p in (bb.minPoint, bb.maxPoint):
            for i, v in enumerate(_point(p)):
                lo[i], hi[i] = min(lo[i], v), max(hi[i], v)
        found = True
    return (lo, hi) if found else None


JOINT_TYPES = {0: "rigid", 1: "revolute", 2: "slider", 3: "cylindrical", 4: "pin-slot", 5: "planar", 6: "ball"}


def _joint(j):
    out = {"name": j.name, "type": JOINT_TYPES.get(j.jointMotion.jointType, str(j.jointMotion.jointType))}
    try:
        geo = getattr(j, "geometryOrOriginOne", None) or getattr(j, "geometry", None)      # joints / as-built joints
        g = geo.geometry if hasattr(geo, "geometry") else geo
        out["origin"] = _point(g.origin)
        try:
            out["axis"] = _vec(g.primaryAxisVector)
        except Exception:
            pass
    except Exception:
        pass
    try:
        out["axis"] = _vec(j.jointMotion.rotationAxisVector)
    except Exception:
        pass
    for k in ("occurrenceOne", "occurrenceTwo"):
        try:
            o = getattr(j, k)
            out[k] = o.fullPathName if o else None
        except Exception:
            out[k] = None
    return out


def run(context):
    ui = None
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not design:
            ui.messageBox("Open your rig design first.")
            return
        root = design.rootComponent
        occs = []
        for occ in root.allOccurrences:
            if not occ.isLightBulbOn or occ.component.bRepBodies.count == 0:
                continue
            box = _local_box(occ)
            if not box:
                continue
            occs.append({"name": occ.name, "component": occ.component.name, "path": occ.fullPathName,
                         "depth": occ.fullPathName.count("+") + 1, "transform": _matrix(occ.transform2),
                         "bbox_min": box[0], "bbox_max": box[1]})
        joints = []
        for coll in (root.allJoints, root.allAsBuiltJoints):
            for j in coll:
                try:
                    joints.append(_joint(j))
                except Exception:
                    continue
        data = {"format": "vektor-cad", "version": 1, "units": "mm", "design": design.parentDocument.name,
                "occurrences": occs, "joints": joints}
        dlg = ui.createFileDialog()
        dlg.title = "Save for Vektor"
        dlg.filter = "Vektor rig (*.vektor-cad.json)"
        dlg.initialFilename = design.parentDocument.name + ".vektor-cad.json"
        if dlg.showSave() != adsk.core.DialogResults.DialogOK:
            return
        with open(dlg.filename, "w", encoding="utf-8") as f:
            json.dump(data, f)
        ui.messageBox(f"Saved {len(occs)} parts and {len(joints)} joints to\n{os.path.basename(dlg.filename)}.\n"
                      "Import it on Vektor's Garage page.")
    except Exception:
        if ui:
            ui.messageBox("Vektor export failed:\n" + traceback.format_exc())
