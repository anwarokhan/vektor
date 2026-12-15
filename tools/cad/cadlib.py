"""Shared CAD helpers."""
import sys, collections, pickle
from tree import load, name
from OCP.TDF import TDF_Label
from OCP.collections import Sequence_TDF_Label as Seq
from OCP.TopLoc import TopLoc_Location
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_FACE, TopAbs_WIRE, TopAbs_EDGE
from OCP.TopoDS import TopoDS
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp

def find(st, lab, loc, want, path, out):
    ref = TDF_Label()
    nm = name(lab)
    if st.IsReference_s(lab):
        st.GetReferredShape_s(lab, ref); loc = loc.Multiplied(st.GetLocation_s(lab)); target = ref
    else:
        target = lab
    p = path + [nm]
    if all(w in "/".join(p) for w in want):
        out.append((p, st.GetShape_s(target).Located(loc)))
    kids = Seq()
    if st.IsAssembly_s(target):
        st.GetComponents_s(target, kids)
        for i in range(1, kids.Length() + 1):
            find(st, kids.Value(i), loc, want, p, out)

