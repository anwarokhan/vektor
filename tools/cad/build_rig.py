"""Turn the two tessellated STEP models into Vektor's rig visualizer data.

Inputs: hex.pkl (Hexapod_7.25_Planetary Gearboxes), up.pkl (Upper Frame Model AL Extursion 4040)
Output: rig.bin (float32 positions, uint32 indices) + rig.json (meshes, groups, legs)

Final frame (mm): +Z forward, +Y up, +X driver's left. Origin on the floor under the platform centre.
"""
import json, pickle, re, sys
import numpy as np
import fast_simplification as fs

hexd = pickle.load(open("hex.pkl", "rb"))
upd = pickle.load(open("up.pkl", "rb"))

# ---------------------------------------------------------------- hexapod frame -> final frame
uj = [o for o in hexd if re.search(r"/Ball Joints v8[^/]*:1/", o["path"]) or o["path"].split("/")[1].startswith("Ball Joints v8")]
def centre(objs):
    v = np.vstack([o["verts"] for o in objs]); return (v.min(0) + v.max(0)) / 2
tops = {}
for o in hexd:
    top = o["path"].split("/")[1]
    tops.setdefault(top, []).append(o)
upper_joints_hex = [centre(tops[k]) for k in sorted(tops) if k.startswith("Ball Joints v8")]
cx = np.mean([p[0] for p in upper_joints_hex]); cz = np.mean([p[2] for p in upper_joints_hex])
FLOOR = min(o["bbox"][0][1] for o in hexd)
MOUNT_TOP = max(o["bbox"][1][1] for o in tops["Main Frame-Top:1"])
print("hex centre", round(cx, 1), round(cz, 1), "floor", FLOOR, "top", MOUNT_TOP)

def hex_to_final(v):
    v = np.asarray(v, np.float64)
    out = np.empty_like(v)
    out[..., 0] = v[..., 2] - cz          # hex z  -> left
    out[..., 1] = v[..., 1] - FLOOR
    out[..., 2] = cx - v[..., 0]          # hex -x -> forward (cable clip side is the back)
    return out

# Upper frame: its long rails sit on the platform's two angle irons; frame z (forward) runs along hex -x.
FRAME_CX = 262.5          # frame centre between the two long rails
FRAME_MOUNT_Z = float(sys.argv[1]) if len(sys.argv) > 1 else -372.0   # frame z over the platform centre (middle cross rail)
FRAME_BOTTOM = -40.0
def up_to_final(v):
    v = np.asarray(v, np.float64)
    out = np.empty_like(v)
    out[..., 0] = v[..., 0] - FRAME_CX
    out[..., 1] = v[..., 1] - FRAME_BOTTOM + (MOUNT_TOP - FLOOR)
    out[..., 2] = v[..., 2] - FRAME_MOUNT_Z
    return out

# ---------------------------------------------------------------- classify
def cls_up(path):
    p = path.split("/")[1]
    if re.search(r"SPARCO|Seat 002", p): return "seat", 16000
    if "Model Monitor" in p: return "monitor", 3500
    if re.search(r"MOZA  F1 Wheel", p): return "wheel", 7000
    if re.search(r"Pedal Set", p): return "pedals", 8000
    if re.search(r"Moza R9 Base", p): return "wheelbase", 3500
    if re.search(r"Rally Handbrake|MOZA-SHIFT", p): return "controls", 1800
    if re.search(r"Flag Indicator|E-Stop|Kindle|Side Mount|Raspberry", p): return "dash", 900
    if re.search(r"Wheel Base Cross Bar", p): return "frame", 900
    if re.search(r"Laser Cut", p): return "frame", 300
    return "frame", 500  # extrusions

def cls_hex(path):
    p = path.split("/")[1]
    if p.startswith("Servo Motor Arm"): return "arm", None
    if p.startswith("Model Motor"): return "lowerjoint", 400
    if re.match(r"Component5[3489]", p): return None, None          # rods + rod ends: drawn live
    if p.startswith("Ball Joints v8") or p.startswith("Component33"): return "upperjoint", 400
    if p.startswith("Main Frame-Top"): return "top", 1600
    if p.startswith("50:1 Planetary"): return "drive", 2200
    return "base", 7000

def cluster(v, t, cell):
    q = np.floor(np.asarray(v, np.float64) / cell).astype(np.int64)
    _, inv, cnt = np.unique(q, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    sums = np.zeros((len(cnt), 3)); np.add.at(sums, inv, v)
    nv = sums / cnt[:, None]
    nt = inv[t]
    keep = (nt[:, 0] != nt[:, 1]) & (nt[:, 1] != nt[:, 2]) & (nt[:, 0] != nt[:, 2])
    nt = nt[keep]
    nt = np.unique(np.sort(nt, 1), axis=0, return_index=True)[1]
    nt = inv[t][keep][np.sort(nt)]
    used, nt2 = np.unique(nt, return_inverse=True)
    return nv[used], nt2.reshape(-1, 3)


def simplify(v, t, target):
    if target is None or len(t) <= target:
        return v, t
    try:   # quadric decimation first (keeps shape best), then vertex clustering if it stalls
        v2, t2 = fs.simplify(np.asarray(v, np.float32), np.asarray(t, np.int64), target_reduction=1 - target / len(t), agg=8)
    except Exception:
        v2, t2 = v, t
    if len(t2) <= target * 1.15:
        return v2, t2
    lo, hi = 0.2, 80.0
    best = (v2, t2)
    for _ in range(14):
        mid = (lo * hi) ** 0.5
        cv, ct = cluster(np.asarray(v, np.float64), np.asarray(t), mid)
        if len(ct) > target:
            lo = mid
        else:
            hi = mid; best = (cv, ct)
    return best


def merge(objs):
    vs, ts, off = [], [], 0
    for o in objs:
        vs.append(o["verts"]); ts.append(o["tris"] + off); off += len(o["verts"])
    return np.vstack(vs), np.vstack(ts)

def weld(v, t, tol=0.05):
    q = np.round(v / tol).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    t2 = inv.ravel()[t]
    keep = (t2[:, 0] != t2[:, 1]) & (t2[:, 1] != t2[:, 2]) & (t2[:, 0] != t2[:, 2])
    return v[first], t2[keep]

meshes = []   # (name, group, moving, verts, tris)

# ---------------------------------------------------------------- legs (hexapod)
arms = {k: centre(v) for k, v in tops.items() if k.startswith("Servo Motor Arm")}
gear = {k: v for k, v in tops.items() if k.startswith("50:1 Planetary")}
lowerj = {k: v for k, v in tops.items() if k.startswith("Model Motor")}
upperj = {k: centre(v) for k, v in tops.items() if k.startswith("Ball Joints v8")}

def ball_centre(objs):
    bj = [o for o in objs if "Ball Joint" in o["path"]]
    return centre(bj or objs)

legs = []
used_g, used_l, used_u = set(), set(), set()
for ak in sorted(arms, key=lambda k: int(k.split(":")[-1])):
    ac = arms[ak]
    # gearbox whose output flange is closest to this arm
    best = None
    for gk, objs in gear.items():
        fl = [o for o in objs if "output flange" in o["path"]]
        fc = centre(fl)
        d = np.linalg.norm(fc - ac)
        if best is None or d < best[0]:
            best = (d, gk, fl, objs)
    _, gk, fl, gobjs = best; used_g.add(gk)
    gv = np.vstack([o["verts"] for o in gobjs]).astype(np.float64)
    gc = gv.mean(0)
    # shaft axis: principal direction of the whole gearbox + motor
    w, vecs = np.linalg.eigh(np.cov((gv - gc).T))
    axis = vecs[:, -1]; axis[1] = 0; axis /= np.linalg.norm(axis)
    flv = np.vstack([o["verts"] for o in fl]).astype(np.float64)
    fcen = (flv.min(0) + flv.max(0)) / 2
    armv = np.vstack([o["verts"] for o in tops[ak]]).astype(np.float64)
    # pivot: on the shaft axis through the flange centre, at the arm's axial position
    s = ((armv.mean(0) - fcen) @ axis)
    pivot = fcen + s * axis
    # lower joint: nearest "Model Motor" ball joint to the far end of the arm
    lk = min((k for k in lowerj if k not in used_l), key=lambda k: np.linalg.norm(ball_centre(lowerj[k]) - armv.mean(0)))
    used_l.add(lk)
    lower = ball_centre(lowerj[lk])
    uk = min((k for k in upperj if k not in used_u), key=lambda k: np.linalg.norm(upperj[k][[0, 2]] - lower[[0, 2]]))
    used_u.add(uk)
    upper = upperj[uk]
    r = lower - pivot; r_perp = r - (r @ axis) * axis
    legs.append({"arm": ak, "gear": gk, "lowerj": lk, "upperj": uk,
                 "pivot": hex_to_final(pivot).round(2).tolist(),
                 "axis": (hex_to_final(pivot + axis) - hex_to_final(pivot)).round(5).tolist(),
                 "lower": hex_to_final(lower).round(2).tolist(),
                 "upper": hex_to_final(upper).round(2).tolist(),
                 "arm_len": round(float(np.linalg.norm(r_perp)), 1),
                 "rod_len": round(float(np.linalg.norm(upper - lower)), 1)})
    print(ak, "->", gk, lk, uk, "arm", legs[-1]["arm_len"], "rod", legs[-1]["rod_len"])

# moving parts per leg: the arm + its lower ball joint
for i, L in enumerate(legs):
    v, t = merge(tops[L["arm"]] + lowerj[L["lowerj"]])
    v, t = weld(hex_to_final(v), t)
    v, t = simplify(v, t, 1600)
    meshes.append((f"arm{i}", "arm", f"arm{i}", v, t))

# static + platform hexapod parts
groups = {}
for o in hexd:
    top = o["path"].split("/")[1]
    if top.startswith("Servo Motor Arm") or top.startswith("Model Motor"):
        continue
    g, tgt = cls_hex(o["path"])
    if g is None:
        continue
    groups.setdefault((g, top), []).append(o)
for (g, top), objs in groups.items():
    v, t = merge(objs)
    v, t = weld(hex_to_final(v), t)
    v, t = simplify(v, t, cls_hex("x/" + top)[1])
    moving = "platform" if g in ("top", "upperjoint") else "static"
    meshes.append((top, g, moving, v, t))

# upper frame (all on the platform)
ugroups = {}
for o in upd:
    top = o["path"].split("/")[1]
    lo, hi = o["bbox"]
    if np.linalg.norm(hi - lo) < 6:
        continue
    ugroups.setdefault(top, []).append(o)
for top, objs in ugroups.items():
    g, tgt = cls_up("x/" + top)
    v, t = merge(objs)
    # drop stray triangles far outside the rig
    ok = np.all(np.abs(v) < 3000, axis=1)
    t = t[ok[t].all(1)]
    v, t = weld(up_to_final(v), t)
    v, t = simplify(v, t, tgt)
    meshes.append((top, g, "platform", v, t))

# ---------------------------------------------------------------- write
blob = bytearray()
manifest = {"units": "0.1 mm int16 positions, uint16 indices", "frame": "+Z forward, +Y up, +X left", "meshes": [], "legs": legs,
            "platform_centre": hex_to_final(np.array([cx, np.mean([p[1] for p in upper_joints_hex]), cz])).round(2).tolist(),
            "mount_top": round(float(MOUNT_TOP - FLOOR), 1), "frame_mount_z": FRAME_MOUNT_Z}
total = 0
for name, g, moving, v, t in meshes:
    if len(t) == 0:
        continue
    q = np.round(np.asarray(v, np.float64) * 10).astype(np.int16)      # 0.1 mm units
    assert np.abs(np.asarray(v)).max() < 3270 and len(v) < 65536
    t = np.asarray(t, np.uint16)
    vo = len(blob); blob += q.tobytes()
    if len(blob) % 4: blob += b"\0" * (4 - len(blob) % 4)
    io = len(blob); blob += t.tobytes()
    if len(blob) % 4: blob += b"\0" * (4 - len(blob) % 4)
    manifest["meshes"].append({"name": name, "group": g, "moving": moving, "v": [vo, len(v)], "i": [io, len(t) * 3]})
    total += len(t)
open("rig.bin", "wb").write(blob)
json.dump(manifest, open("rig.json", "w"), indent=1)
lo = np.min([np.asarray(m[3]).min(0) for m in meshes], 0); hi = np.max([np.asarray(m[3]).max(0) for m in meshes], 0)
print(len(manifest["meshes"]), "meshes", total, "triangles", len(blob) // 1024, "KB", "bounds", lo.round(), hi.round())
