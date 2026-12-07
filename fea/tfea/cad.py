"""STEP assembly ingest: flatten to leaf parts with names, mass properties and tessellation."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.XCAFDoc import XCAFDoc_DocumentTool


@dataclass
class Part:
    id: int
    name: str                 # leaf name (instance suffix stripped)
    path: list[str]           # assembly names from root to parent
    shape: TopoDS_Shape       # located in assembly coordinates, mm
    n_solids: int
    volume: float             # mm^3
    com: np.ndarray           # mm
    inertia: np.ndarray       # 3x3 about COM for unit density, mm^5
    bbox: np.ndarray          # [[xmin,ymin,zmin],[xmax,ymax,zmax]]
    verts: np.ndarray = field(repr=False, default=None)   # tessellation (n,3) float32
    tris: np.ndarray = field(repr=False, default=None)    # (m,3) int32

    @property
    def full_name(self) -> str:
        return "/".join(self.path + [self.name])


def _label_name(label: TDF_Label) -> str:
    n = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), n):
        return n.Get().ToExtString()
    return ""


_SUFFIX = re.compile(r"(\s*<\d+>|\s*\(\d+\)|:\d+)+$")


def _clean(name: str) -> str:
    """Drop CAD instance decorations: "thing:1", "thing <1>", "thing (2) (1)"."""
    return _SUFFIX.sub("", name).strip() or name


def tessellate(shape: TopoDS_Shape, lin_defl: float = 0.1, ang_defl: float = 0.4):
    BRepMesh_IncrementalMesh(shape, lin_defl, False, ang_defl, True)
    verts, tris, off = [], [], 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        face = TopoDS.Face_s(ex.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            trsf = loc.Transformation()
            n = tri.NbNodes()
            v = np.empty((n, 3))
            for i in range(1, n + 1):
                p = tri.Node(i).Transformed(trsf)
                v[i - 1] = (p.X(), p.Y(), p.Z())
            t = np.empty((tri.NbTriangles(), 3), dtype=np.int32)
            for i in range(1, tri.NbTriangles() + 1):
                a, b, c = tri.Triangle(i).Get()
                t[i - 1] = (a - 1, b - 1, c - 1)
            if face.Orientation() == TopAbs_REVERSED:
                t = t[:, ::-1]
            verts.append(v)
            tris.append(t + off)
            off += n
        ex.Next()
    if not verts:
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int32)
    return np.vstack(verts).astype(np.float32), np.vstack(tris)


def _make_part(pid: int, name: str, path: list[str], shape: TopoDS_Shape) -> Part | None:
    n_solids = 0
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        n_solids += 1
        ex.Next()
    if n_solids == 0:
        return None
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    vol = g.Mass()
    if vol <= 1e-6:
        return None
    c = g.CentreOfMass()
    m = g.MatrixOfInertia()   # about the COM
    inertia = np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    verts, tris = tessellate(shape)
    if len(verts):
        bbox = np.array([verts.min(0), verts.max(0)], dtype=float)
    else:
        b = Bnd_Box()
        BRepBndLib.Add_s(shape, b)
        x0, y0, z0, x1, y1, z1 = b.Get()
        bbox = np.array([[x0, y0, z0], [x1, y1, z1]])
    return Part(pid, _clean(name), path, shape, n_solids, vol,
                np.array([c.X(), c.Y(), c.Z()]), inertia, bbox, verts, tris)


def load_step(path: str, progress=lambda m, **k: None) -> list[Part]:
    """Read a STEP assembly and return its leaf parts in assembly coordinates."""
    doc = TDocStd_Document(TCollection_ExtendedString("tfea"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(path) != 1:   # IFSelect_RetDone
        raise ValueError(f"could not read STEP file: {path}")
    progress("file parsed; building the shapes (the longest step for a big assembly, with nothing to count)")
    reader.Transfer(doc)
    progress("shapes built; measuring and triangulating each part")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    parts: list[Part] = []

    def walk(label: TDF_Label, loc: TopLoc_Location, path: list[str]):
        name = _label_name(label)
        if tool.IsReference_s(label):
            ref = TDF_Label()
            tool.GetReferredShape_s(label, ref)
            loc = loc * tool.GetLocation_s(label)
            ref_name = _label_name(ref)
            if not name or name.startswith("=>"):
                name = ref_name
            label = ref
        if name in ("", "SOLID", "COMPOUND", "COMPSOLID", "SHELL") and path:
            name = path[-1]   # anonymous body: take the name of its parent
        if tool.IsAssembly_s(label):
            seq = TDF_LabelSequence()
            tool.GetComponents_s(label, seq)
            for i in range(1, seq.Length() + 1):
                walk(seq.Value(i), loc, path + [_clean(name)])
        else:
            shape = tool.GetShape_s(label).Moved(loc)
            p = _make_part(len(parts), name or f"part{len(parts)}", path, shape)
            if p is not None:
                parts.append(p)
                progress(f"part {len(parts)}: {p.name}", tick=True)

    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    for i in range(1, roots.Length() + 1):
        walk(roots.Value(i), TopLoc_Location(), [])
    return parts


def save_parts(parts: list[Part], path: str) -> None:
    """Cache loaded parts: shapes in one BREP file next to a pickle of the rest."""
    import pickle
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)
    for p in parts:
        builder.Add(comp, p.shape)
    BRepTools.Write_s(comp, path + ".brep")
    meta = [{k: v for k, v in p.__dict__.items() if k != "shape"} for p in parts]
    with open(path + ".pkl", "wb") as f:
        pickle.dump(meta, f)


# What save_parts writes: dicts of plain values and numpy arrays. Project folders
# can come from elsewhere, so the loader refuses anything else a pickle could name.
_PICKLE_OK = {("numpy._core.multiarray", "_reconstruct"), ("numpy.core.multiarray", "_reconstruct"),
              ("numpy", "ndarray"), ("numpy", "dtype")}


def _unpickle(f):
    import pickle

    class Restricted(pickle.Unpickler):
        def find_class(self, module, name):
            if (module, name) not in _PICKLE_OK:
                raise pickle.UnpicklingError(f"cached parts refer to {module}.{name}, which a parts cache never holds")
            return super().find_class(module, name)
    meta = Restricted(f).load()
    fields = set(Part.__dataclass_fields__) - {"shape"}
    if not isinstance(meta, list) or not all(isinstance(m, dict) and set(m) <= fields for m in meta):
        raise ValueError("cached parts index is malformed")
    return meta


def load_parts(path: str) -> list[Part]:
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Iterator

    comp = TopoDS_Shape()
    if not BRepTools.Read_s(comp, path + ".brep", BRep_Builder()):
        raise ValueError(f"could not read cached geometry: {path}.brep")
    with open(path + ".pkl", "rb") as f:
        meta = _unpickle(f)
    shapes = []
    it = TopoDS_Iterator(comp)
    while it.More():
        shapes.append(it.Value())
        it.Next()
    if len(shapes) != len(meta):
        raise ValueError("cached geometry does not match its index")
    return [Part(shape=s, **m) for s, m in zip(shapes, meta)]
