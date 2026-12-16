"""Read a rig model and propose Vektor geometry.  python -m vektor.cad.importer <file> [--json]

Accepted: STEP (.step/.stp, AP203/214/242) from Fusion, SolidWorks, Onshape, Inventor or FreeCAD, and the
.vektor-cad.json written by Vektor's Fusion exporter (tools/fusion/VektorExport). Other CAD formats can't be
read outside their own programs, so the answer explains how to export a STEP instead.

The server runs this in a separate, low-priority process with a time limit, so reading a large model never
competes with the motion engine.
"""
import json
import math
import os
import sys

from . import detect as D
from . import upper as U
from . import step as S

NOT_READABLE = {
    ".f3d": "Fusion archives (.f3d) can only be opened by Fusion. In Fusion, use File → Export → STEP, or run "
            "Vektor's exporter (Utilities → Scripts and Add-Ins → VektorExport), then import that file.",
    ".f3z": "Fusion archives can only be opened by Fusion. Export a STEP file from Fusion and import that.",
    ".sldasm": "SolidWorks files can only be read by CAD programs. Turn the assembly into one STEP file and import "
               "that: in SolidWorks, File → Save As → STEP AP214 (*.step); without SolidWorks, upload the whole unzipped "
               "folder to Fusion (Data panel → Upload, pick every file) or Onshape, open the .SLDASM, then export STEP.",
    ".sldprt": "That's a single SolidWorks part. Open the rig's assembly (the .SLDASM in the same folder) in SolidWorks, "
               "Fusion or Onshape, export it as one STEP file and import that.",
    ".iam": "Inventor assemblies need Inventor. Export as STEP (*.stp) and import that.",
    ".ipt": "That's a single Inventor part. Export the rig assembly as STEP and import that.",
    ".catproduct": "CATIA products need CATIA. Export as STEP and import that.",
    ".iges": "IGES files have no assembly structure for Vektor to read. Export a STEP file instead.",
    ".igs": "IGES files have no assembly structure for Vektor to read. Export a STEP file instead.",
    ".stl": "STL meshes have no parts or names, only triangles, so Vektor can't find the legs. Export a STEP file instead.",
    ".obj": "OBJ meshes have no assembly structure. Export a STEP file instead.",
    ".3mf": "3MF files are for printing and have no assembly structure. Export a STEP file instead.",
}


def parts_from_step(path):
    st = S.load(path)
    out = []
    for o in S.parts(st):
        if o["depth"] == 0 or not o.get("shape"):
            continue
        c, axes, half = S.world_box(o)
        cyl, _ = S.world_features(o) if o["leaf"] else ([], [])
        part = D.Part(o["name"], o["product"], c, axes, half, o["depth"], o["leaf"], cyl, o["path"])
        if o["leaf"]:
            part.vtx = lambda o=o: S.world_vertices(o)      # measured only for parts that might be profile
        out.append(part)
    return out, {"format": "STEP", "units": "mm" if st.scale == 1.0 else f"converted to mm (×{st.scale:g})",
                 "occurrences": len(out), "entities": len(st.raw)}


def parts_from_json(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != "vektor-cad":
        raise ValueError("This JSON file wasn't written by Vektor's CAD exporter.")
    k = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}.get(data.get("units", "mm"), 1.0)
    out = []
    for o in data.get("occurrences", []):
        lo, hi, M = o["bbox_min"], o["bbox_max"], o.get("transform")       # local box and 4x4 world transform
        if M:
            c = [sum(M[i][j] * (lo[j] + hi[j]) / 2 * k for j in range(3)) + M[i][3] * k for i in range(3)]
            axes = [[M[0][i], M[1][i], M[2][i]] for i in range(3)]
        else:
            c, axes = [(a + b) / 2 * k for a, b in zip(lo, hi)], [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        half = [(b - a) / 2 * k for a, b in zip(lo, hi)]
        out.append(D.Part(o.get("name", ""), o.get("component", ""), c, axes, half, o.get("depth", 1), True))
    # ball joints from Fusion joints are exact: add them as tiny parts so the joint search finds them
    for j in data.get("joints", []):
        if j.get("type") == "ball" and j.get("origin"):
            p = [v * k for v in j["origin"]]
            out.append(D.Part("joint " + j.get("name", ""), "ball joint", p, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [8, 8, 8], 1, True))
    return out, {"format": "Vektor Fusion export", "units": "mm", "occurrences": len(out), "joints": len(data.get("joints", []))}


def _parts_report(parts, det, options, kinds=None):
    """Sort the model's other parts (platform, upper rig, base) into groups the user can re-sort, and measure
    each group for every forward choice so the upper rig's size, placement and centre of mass can be worked
    out from whichever groups end up ticked. Adds parts_at, model_at and upper to each option."""
    kinds = kinds or D.classify(parts, det)
    groups = D.group_parts(parts, kinds)
    glist = [{"id": f"g{i}", "name": name[:60], "kind": kind, "parts": len(ps),
              "litres": round(sum(D._volume(p) for p in ps) / 1e6, 2)} for i, (name, kind, ps) in enumerate(groups)]
    gid = {id(p): g["id"] for g, (_, _, ps) in zip(glist, groups) for p in ps}
    up_parts = [p for g, (_, _, ps) in zip(glist, groups) if g["kind"] == "upper" for p in ps]
    for o in options:
        to = o.pop("_to", None) or D.option_frame(det, o["deg"])
        o["parts_at"] = {g["id"]: D.measure(ps, to) for g, (_, _, ps) in zip(glist, groups)}
        # every upper-rig part as something to draw, by group (display only)
        o["model_at"], ext = {}, False
        if up_parts:
            items, ext = U.build(up_parts, to, det["up"])
            for ids, it in items:
                o["model_at"].setdefault(gid.get(ids[0], "g0"), []).append(it)
        o["extrusion"] = ext
        o["upper"] = D.upper_rig([o["parts_at"][g["id"]] for g in glist if g["kind"] == "upper"],
                                 frame=[o["parts_at"][g["id"]] for g in glist if g["kind"] == "upper" and not _all_screens(o, g["id"])])
    for g in glist:
        g["screens"] = _all_screens(options[0], g["id"])
    options[0]["_groups"] = glist


def _seat_first(options):
    """Put first the forward choice where the seat sits behind the pedals and wheel (the driver faces forward).
    True if the model has a seat to go by."""
    def score(o):
        its = [it for v in (o.get("model_at") or {}).values() for it in v if it["t"] == "box"]
        seat = [it["c"] for it in its if it.get("k") == "seat"]
        front = [it["c"] for it in its if it.get("k") in ("pedals", "wheel", "wheelbase")]
        if not seat or not front:
            return None
        s, f = seat[0], [sum(q[i] for q in front) / len(front) for i in range(3)]
        d = math.hypot(f[0] - s[0], f[2] - s[2]) or 1.0
        return (f[2] - s[2]) / d
    scores = [score(o) for o in options]
    if any(v is None for v in scores):
        return False
    best = max(range(len(options)), key=lambda i: scores[i])
    options.insert(0, options.pop(best))
    return True


def _all_screens(o, g):
    its = (o.get("model_at") or {}).get(g) or []
    return bool(its) and all(it.get("g") == "screens" for it in its)


def propose(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in NOT_READABLE:
        return {"ok": False, "error": NOT_READABLE[ext]}
    try:
        if ext == ".json":
            parts, src = parts_from_json(path)
        else:
            parts, src = parts_from_step(path)
    except S.StepError as e:
        return {"ok": False, "error": str(e)}
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        return {"ok": False, "error": f"Couldn't read the model: {e}"}
    src["file"] = os.path.basename(path)
    if not parts:
        return {"ok": False, "error": "The model has no solid parts Vektor can measure.", "source": src}
    hexd = D.detect_hexapod(parts)
    sfx = D.detect_sfx4(parts) if not hexd else None
    if hexd:
        options = []
        c, up = hexd["centre"], hexd["up"]
        x, y = D._perp(up)
        ring = hexd["ring"]
        for i in range(6):          # a pair of top joints at the front, or the gap between pairs
            m = D.scl(D.add(D.sub(ring[i], c), D.sub(ring[(i + 1) % 6], c)), 0.5)
            deg = math.degrees(math.atan2(D.dot(m, x), D.dot(m, y)))
            if all(abs((deg - o + 180) % 360 - 180) > 5 for o in (q["deg"] for q in options)):
                options.append({"deg": round(deg, 1)})
        for o in options:
            legs, fit = D.to_vektor_hex(hexd, o["deg"])
            o["legs"], o["fit"] = legs, fit
        _parts_report(parts, hexd, options)
        groups = options[0].pop("_groups")
        if _seat_first(options):
            hexd["evidence"].append("Forward picked from the seat towards the pedals and wheel")
        options[0]["_groups"] = groups
        rot = hexd["subtype"] == "rotary"
        L0 = options[0]["legs"]
        summary = {"type": "6DOF rotary (crank arms)" if rot else "6DOF linear actuators", "legs": 6,
                   "rod_length_mm": round(hexd["rod_len"], 1),
                   "arm_length_mm": round(sum(L["arm_len"] for L in L0) / 6, 1) if rot else None,
                   "top_joint_height_mm": round(sum(L["upper"][1] for L in L0) / 6, 1),
                   "base_radius_mm": options[0]["fit"]["base_radius"], "top_radius_mm": options[0]["fit"]["top_radius"]}
        return {"ok": True, "kind": "knauf6", "subtype": hexd["subtype"], "confidence": hexd["confidence"], "source": src,
                "summary": summary, "forward_options": options, "evidence": hexd["evidence"], "warnings": hexd["warnings"],
                "groups": options[0].pop("_groups")}
    if sfx:
        options = []
        for flip in (False, True):
            lay = D.to_vektor_sfx4(sfx, flip)
            options.append({"deg": 180.0 if flip else 0.0, "sfx4_layout": lay})
        _parts_report(parts, sfx, options)
        groups = options[0].pop("_groups")
        if _seat_first(options):
            sfx["evidence"].append("Forward picked from the seat towards the pedals and wheel")
        options[0]["_groups"] = groups
        lay = options[0]["sfx4_layout"]["positions"]
        length = (lay["fl"][1] + lay["fr"][1]) / 2 - (lay["rl"][1] + lay["rr"][1]) / 2
        width = ((lay["fl"][0] - lay["fr"][0]) + (lay["rl"][0] - lay["rr"][0])) / 2
        summary = {"type": "SFX4 (four linear actuators)", "actuators": 4, "front_to_rear_mm": round(abs(length), 1),
                   "left_to_right_mm": round(abs(width), 1), "casing_length_mm": round(sfx["casing"], 1), "stroke_mm": sfx["stroke"]}
        return {"ok": True, "kind": "sfx4", "subtype": "sfx4", "confidence": sfx["confidence"], "source": src, "summary": summary,
                "forward_options": options, "stroke": sfx["stroke"], "evidence": sfx["evidence"], "warnings": sfx["warnings"],
                "groups": options[0].pop("_groups")}
    upd = U.detect_upper(parts)
    if upd:
        options = [{"deg": 0.0, "_to": U.upper_frame(upd, False)}, {"deg": 180.0, "_to": U.upper_frame(upd, True)}]
        kinds = {id(p): "upper" for p in parts if p.leaf}
        _parts_report(parts, upd, options, kinds)
        up = options[0]["upper"] or {}
        summary = {"type": "Upper rig only (" + ("aluminium profile" if upd["extrusion"] else "frame") + ")",
                   "length_mm": up.get("length"), "width_mm": up.get("width")}
        return {"ok": True, "kind": "upper", "subtype": upd["subtype"], "confidence": upd["confidence"], "source": src,
                "summary": summary, "forward_options": options, "evidence": upd["evidence"],
                "warnings": ["There's no motion platform in this model. Pick which rig it sits on; the rig's own legs or "
                             "actuators stay as they are."], "groups": options[0].pop("_groups")}
    big = sorted({p.label() for p in parts if p.size > 100})[:12]
    if sum(1 for p in parts if p.leaf) <= 3:
        return {"ok": False, "source": src, "found": big,
                "error": "This file is a single part (the whole rig merged into one or a few solids), not an assembly, so "
                         "Vektor can't tell the legs, joints and plates apart. Export the assembly instead, with each part "
                         "kept separate (in Fusion, export the top-level component; in SolidWorks, save the .SLDASM as STEP)."}
    return {"ok": False, "source": src,
            "error": "Vektor couldn't find six legs (rods with joints at both ends) or four upright actuators in this model. "
                     "Check that the rig is one assembly with each joint and actuator as its own part, or enter the numbers by hand.",
            "found": big}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print("usage: python -m vektor.cad.importer <file.step|file.vektor-cad.json>")
        return 2
    res = propose(argv[0])
    print(json.dumps(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
