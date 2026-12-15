"""Print the assembly tree of a STEP file with world bounding boxes (mm)."""
import sys, time
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.TDF import TDF_Label
from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.TopLoc import TopLoc_Location
from OCP.IFSelect import IFSelect_RetDone

def load(path):
    doc = TDocStd_Document(TCollection_ExtendedString("doc"))
    r = STEPCAFControl_Reader()
    r.SetNameMode(True)
    r.SetColorMode(True)
    st = r.ReadFile(path)
    assert st == IFSelect_RetDone, st
    r.Transfer(doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    return doc, st

def name(lab):
    a = TDataStd_Name()
    if lab.FindAttribute(TDataStd_Name.GetID_s(), a):
        return a.Get().ToExtString()
    return "?"

def walk(st, lab, loc, depth, maxdepth, out):
    ref = TDF_Label()
    nm = name(lab)
    if st.IsReference_s(lab):
        st.GetReferredShape_s(lab, ref)
        loc = loc.Multiplied(st.GetLocation_s(lab))
        target = ref
    else:
        target = lab
    shape = st.GetShape_s(target).Located(loc) if not st.IsAssembly_s(target) else None
    kids = TDF_LabelSequence()
    if st.IsAssembly_s(target):
        st.GetComponents_s(target, kids)
    box = Bnd_Box()
    if shape is not None:
        BRepBndLib.Add_s(shape, box)
    out.append((depth, nm, target, loc, kids.Length()))
    if depth < maxdepth:
        for i in range(1, kids.Length() + 1):
            walk(st, kids.Value(i), loc, depth + 1, maxdepth, out)

if __name__ == "__main__":
    t = time.time()
    doc, st = load(sys.argv[1])
    print("loaded", round(time.time() - t, 1), "s")
    roots = TDF_LabelSequence()
    st.GetFreeShapes(roots)
    out = []
    for i in range(1, roots.Length() + 1):
        walk(st, roots.Value(i), TopLoc_Location(), 0, int(sys.argv[2]) if len(sys.argv) > 2 else 2, out)
    for depth, nm, target, loc, nk in out:
        shp = st.GetShape_s(target).Located(loc)
        b = Bnd_Box(); BRepBndLib.Add_s(shp, b, True)
        if b.IsVoid():
            print("  " * depth + nm, "(void)"); continue
        (x0, y0, z0), (x1, y1, z1) = [(p.X(), p.Y(), p.Z()) for p in (b.CornerMin(), b.CornerMax())]
        print("  " * depth + f"{nm}  [{nk}]  x {x0:.0f}..{x1:.0f}  y {y0:.0f}..{y1:.0f}  z {z0:.0f}..{z1:.0f}")
