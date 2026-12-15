"""Tessellate every leaf solid of a STEP assembly (world coordinates, mm) and save per-leaf meshes.

usage: python3 mesh_dump.py file.step out.pkl [linear_deflection]
Output: list of dicts {path, verts (N,3 float32), tris (M,3 int32), bbox}
"""
import sys, pickle, time, re
import numpy as np
from cadlib import load, name, Seq, TopLoc_Location, TopExp_Explorer, TopAbs_FACE, TopoDS
from OCP.TDF import TDF_Label
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_REVERSED

SKIP = re.compile(r"screw|washer|nut\b|M6 NUT|circlip|sleeve|bolt|din_|iso_|^m\d|WS2812|THERM|electronic board|"
                  r"PCB Component|Board:|Shaft circlip|Vibration_damping|Test Mannequin|SRH 00|STP70|SZ 8020", re.I)


def leaves(st, lab, loc, path, out):
    ref = TDF_Label()
    nm = name(lab)
    if st.IsReference_s(lab):
        st.GetReferredShape_s(lab, ref)
        loc = loc.Multiplied(st.GetLocation_s(lab))
        target = ref
    else:
        target = lab
    p = path + [nm]
    if SKIP.search(nm):
        return
    if st.IsAssembly_s(target):
        kids = Seq()
        st.GetComponents_s(target, kids)
        for i in range(1, kids.Length() + 1):
            leaves(st, kids.Value(i), loc, p, out)
    else:
        out.append(("/".join(p), st.GetShape_s(target), loc))


def mesh(shape, loc, lin, ang=0.5):
    BRepMesh_IncrementalMesh(shape, lin, False, ang, True)
    vs, ts, off = [], [], 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    trsf = loc.Transformation()
    while ex.More():
        f = TopoDS.Face(ex.Current()); ex.Next()
        floc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(f, floc)
        if tri is None:
            continue
        t = loc.Multiplied(floc).Transformation()
        nb = tri.NbNodes()
        pts = np.empty((nb, 3), np.float64)
        for i in range(1, nb + 1):
            p = tri.Node(i).Transformed(t)
            pts[i - 1] = (p.X(), p.Y(), p.Z())
        nt = tri.NbTriangles()
        idx = np.empty((nt, 3), np.int64)
        rev = f.Orientation() == TopAbs_REVERSED
        for i in range(1, nt + 1):
            a, b, c = tri.Triangle(i).Get()
            idx[i - 1] = (a, c, b) if rev else (a, b, c)
        vs.append(pts); ts.append(idx - 1 + off); off += nb
    if not vs:
        return None, None
    return np.vstack(vs).astype(np.float32), np.vstack(ts).astype(np.int32)


if __name__ == "__main__":
    t0 = time.time()
    doc, st = load(sys.argv[1])
    lin = float(sys.argv[3]) if len(sys.argv) > 3 else 1.5
    roots = Seq(); st.GetFreeShapes(roots)
    items = []
    for i in range(1, roots.Length() + 1):
        leaves(st, roots.Value(i), TopLoc_Location(), [], items)
    print(len(items), "leaves, loaded in", round(time.time() - t0), "s", flush=True)
    out = []
    for k, (path, shp, loc) in enumerate(items):
        v, t = mesh(shp, loc, lin)
        if v is None:
            continue
        out.append({"path": path, "verts": v, "tris": t, "bbox": (v.min(0), v.max(0))})
        if k % 25 == 0:
            print(k, path[-70:], len(t), round(time.time() - t0), "s", flush=True)
    pickle.dump(out, open(sys.argv[2], "wb"))
    print("tris total", sum(len(o["tris"]) for o in out), "time", round(time.time() - t0), "s")
