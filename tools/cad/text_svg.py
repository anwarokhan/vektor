"""Extract engraved letter outlines (faces on a given plane) from a body as SVG paths in plane coordinates (mm)."""
import sys, math, json
from cadlib import *
from OCP.BRepTools import BRepTools_WireExplorer, BRepTools
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.TopAbs import TopAbs_REVERSED

def wire_pts(w, f):
    pts = []
    we = BRepTools_WireExplorer(w, f)
    while we.More():
        e = we.Current()
        c = BRepAdaptor_Curve(e)
        d = GCPnts_QuasiUniformDeflection(c, 0.01)
        seg = [c.Value(d.Parameter(i)) for i in range(1, d.NbPoints() + 1)]
        if e.Orientation() == TopAbs_REVERSED:
            seg.reverse()
        pts += [(p.X(), p.Y(), p.Z()) for p in seg]
        we.Next()
    return pts

doc, st = load(sys.argv[1])
roots = Seq(); st.GetFreeShapes(roots)
result = {}
for spec in sys.argv[2:]:
    path, nx, ny, nz, dval = spec.split("|")
    n = (float(nx), float(ny), float(nz)); dval = float(dval)
    out = []
    for i in range(1, roots.Length() + 1):
        find(st, roots.Value(i), TopLoc_Location(), path.split("/"), [], out)
    p, shp = out[0]
    # plane basis
    import numpy as np
    nv = np.array(n); nv /= np.linalg.norm(nv)
    up = np.array([0, 1, 0.]) if abs(nv[1]) < 0.9 else np.array([0, 0, 1.])
    u = np.cross(up, nv); u /= np.linalg.norm(u); v = np.cross(nv, u)
    loops = []
    ex = TopExp_Explorer(shp, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face(ex.Current()); ex.Next()
        s = BRepAdaptor_Surface(f)
        if s.GetType() != GeomAbs_Plane: continue
        pl = s.Plane(); a = pl.Axis().Direction(); o = pl.Location()
        aa = np.array([a.X(), a.Y(), a.Z()])
        if abs(abs(aa @ nv) - 1) > 1e-3: continue
        if abs(abs(nv @ np.array([o.X(), o.Y(), o.Z()])) - abs(dval)) > 0.3: continue
        g = GProp_GProps(); BRepGProp.SurfaceProperties_s(f, g)
        if g.Mass() > 2000: continue          # the big flat face around the text
        w_ex = TopExp_Explorer(f, TopAbs_WIRE)
        while w_ex.More():
            w = TopoDS.Wire(w_ex.Current()); w_ex.Next()
            pts = np.array(wire_pts(w, f))
            loops.append(np.c_[pts @ u, pts @ v].tolist())
    result[path] = loops
    print(path, len(loops), "loops")
json.dump(result, open("text_loops.json", "w"))
