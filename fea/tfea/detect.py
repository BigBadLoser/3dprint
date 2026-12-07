"""Geometric feature detection: screw axes, rail frame, nozzle, duplicate parts."""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.gp import gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_ON
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from .cad import Part


@dataclass
class Fastener:
    part_id: int
    head: np.ndarray     # axis point at the outer end of the head
    tip: np.ndarray      # axis point at the end of the thread
    diameter: float      # thread diameter
    head_radius: float

    @property
    def axis(self) -> np.ndarray:
        d = self.tip - self.head
        return d / np.linalg.norm(d)

    @property
    def length(self) -> float:
        return float(np.linalg.norm(self.tip - self.head))

    def to_json(self):
        return {"part_id": self.part_id, "head": self.head.tolist(), "tip": self.tip.tolist(),
                "diameter": self.diameter, "head_radius": self.head_radius}


def _cylinders(part: Part):
    out = []
    ex = TopExp_Explorer(part.shape, TopAbs_FACE)
    while ex.More():
        face = TopoDS.Face_s(ex.Current())
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() == GeomAbs_Cylinder:
            cyl = surf.Cylinder()
            ax = cyl.Axis()
            g = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, g)
            loc, d = ax.Location(), ax.Direction()
            out.append((g.Mass(), cyl.Radius(), np.array([loc.X(), loc.Y(), loc.Z()]),
                        np.array([d.X(), d.Y(), d.Z()])))
        ex.Next()
    return out


def fastener_axis(part: Part) -> Fastener | None:
    """Recover a screw's axis, head end and thread diameter from its geometry."""
    cyls = _cylinders(part)
    if not cyls or len(part.verts) == 0:
        return None
    # the screw axis is the axis carrying the most cylindrical area
    best, best_area = None, 0.0
    for _, _, p0, d0 in cyls:
        area = 0.0
        for a, _, p, d in cyls:
            if abs(d @ d0) > 0.999 and np.linalg.norm(np.cross(p - p0, d0)) < 0.05:
                area += a
        if area > best_area:
            best, best_area = (p0, d0), area
    p0, d = best
    v = part.verts.astype(float) - p0
    t = v @ d
    r = np.linalg.norm(v - np.outer(t, d), axis=1)
    t0, t1 = t.min(), t.max()
    length = t1 - t0
    if length < 1e-3:
        return None
    # the head is the end with the larger radius
    r_lo = r[t < t0 + 0.25 * length].max()
    r_hi = r[t > t1 - 0.25 * length].max()
    if r_lo >= r_hi:
        head, tip, tip_mask = p0 + t0 * d, p0 + t1 * d, t > t1 - 0.25 * length
    else:
        head, tip, tip_mask = p0 + t1 * d, p0 + t0 * d, t < t0 + 0.25 * length
    dia = 2.0 * float(r[tip_mask].max())
    return Fastener(part.id, head, tip, round(dia, 2), float(r.max()))


def shape_distance(a: Part, b: Part) -> float:
    """Minimum distance between two parts (0 if touching or intersecting)."""
    if np.any(a.bbox[0] > b.bbox[1] + 1.0) or np.any(b.bbox[0] > a.bbox[1] + 1.0):
        return float("inf")
    dist = BRepExtrema_DistShapeShape(a.shape, b.shape)
    return dist.Value() if dist.IsDone() else float("inf")


def overlap_fraction(a: Part, b: Part, n: int = 40, seed: int = 0) -> float:
    """Fraction of a's surface points lying inside b.

    Parts that merely touch score ~0; alternate versions of the same part
    occupying the same space score high. Near-identical copies have their
    surfaces coincident rather than inside, so "on" counts once it dominates.
    """
    lo = np.maximum(a.bbox[0], b.bbox[0])
    hi = np.minimum(a.bbox[1], b.bbox[1])
    if np.any(hi - lo <= 0) or len(a.verts) == 0:
        return 0.0
    rng = np.random.default_rng(seed)
    pts = a.verts[rng.choice(len(a.verts), size=min(n, len(a.verts)), replace=False)]
    clf = BRepClass3d_SolidClassifier(b.shape)
    inside = on = 0
    for p in pts:
        clf.Perform(gp_Pnt(float(p[0]), float(p[1]), float(p[2])), 0.05)
        state = clf.State()
        inside += state == TopAbs_IN
        on += state == TopAbs_ON
    frac_in, frac_on = inside / len(pts), on / len(pts)
    return frac_in + frac_on if frac_in + frac_on > 0.6 else frac_in


def find_overlaps(parts: list[Part], candidates: list[int], threshold: float = 0.2,
                  progress=lambda m, **k: None) -> list[tuple[int, int]]:
    """Pairs of parts that occupy the same space: alternate versions left in the CAD."""
    pairs = []
    for i, a_id in enumerate(candidates):
        a = parts[a_id]
        try:
            progress(f"overlaps: part {i + 1} of {len(candidates)} ({a.name})", tick=True)
        except TypeError:           # a plain one-argument progress function
            pass
        for b_id in candidates[i + 1:]:
            b = parts[b_id]
            lo = np.maximum(a.bbox[0], b.bbox[0])
            hi = np.minimum(a.bbox[1], b.bbox[1])
            if np.any(hi - lo <= 0):
                continue
            inter = np.prod(hi - lo)
            if inter < 0.3 * min(np.prod(a.bbox[1] - a.bbox[0]), np.prod(b.bbox[1] - b.bbox[0])):
                continue
            if max(overlap_fraction(b, a), overlap_fraction(a, b)) > threshold:
                pairs.append((a_id, b_id))
    return pairs


@dataclass
class RailFrame:
    """Coordinate frame of the linear guide the toolhead rides on."""
    origin: np.ndarray    # centre of the carriage block
    axis: np.ndarray      # direction of travel
    radial: np.ndarray    # normal to the rail mounting face
    lateral: np.ndarray   # across the rail
    block_length: float   # block extent along the axis
    rail_width: float     # rail extent in the lateral direction

    def to_json(self):
        return {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in asdict(self).items()}


def rail_frame(block_parts: list[Part], rail: Part | None) -> RailFrame:
    lo = np.min([p.bbox[0] for p in block_parts], axis=0)
    hi = np.max([p.bbox[1] for p in block_parts], axis=0)
    origin, ext = (lo + hi) / 2, hi - lo
    eye = np.eye(3)
    if rail is not None:
        rext = rail.bbox[1] - rail.bbox[0]
        ia = int(np.argmax(rext))
        others = [i for i in range(3) if i != ia]
        # MGN rails are wider than tall: the short side is the mounting normal
        ir = min(others, key=lambda i: rext[i])
        il = max(others, key=lambda i: rext[i])
        width = float(rext[il])
        # put the origin on the rail centreline, at the block's position along it
        rc = (rail.bbox[0] + rail.bbox[1]) / 2
        origin = origin.copy()
        origin[ir], origin[il] = rc[ir], rc[il]
    else:
        # no rail in the CAD: a block is longest along travel and shortest in height
        order = np.argsort(ext)
        ir, il, ia = int(order[0]), int(order[1]), int(order[2])
        width = float(ext[il]) * 0.45
    return RailFrame(origin, eye[ia], eye[ir], eye[il], float(ext[ia]), width)


def find_nozzle(parts: list[Part], up: np.ndarray) -> np.ndarray | None:
    """Lowest point of the given parts along `up` (centre of the lowest ring of vertices)."""
    verts = [p.verts for p in parts if len(p.verts)]
    if not verts:
        return None
    v = np.vstack(verts).astype(float)
    h = v @ up
    return v[h < h.min() + 0.05].mean(axis=0)
