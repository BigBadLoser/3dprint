"""The air a part-cooling fan blows through, found on a voxel grid.

CAD toolheads are a pile of separately modelled solids that overlap, leave
small gaps and often have surfaces that do not quite close, so a boolean of
the parts fails more often than it works. Voxels do not care: a cell is solid
if any part claims its centre. On that grid:

- each blower's outlet is the flat side of its hull that the housing leaves
  open; the fan itself becomes a solid block and that face the inlet;
- the duct is the air the inlet reaches that stays enclosed when every gap
  narrower than 2 r is plugged (a morphological closing of the solids);
- the duct outlets are the plugs between that enclosed air and the open air.

Everything is worked out in a frame with z up, from the bed; `Domain.frame`
takes CAD coordinates there and back.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull


def up_frame(up) -> np.ndarray:
    """Rotation whose rows are the frame's x, y, z in CAD coordinates (z = up, x as close to CAD x as possible)."""
    z = np.asarray(up, dtype=float)
    z = z / np.linalg.norm(z)
    ref = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
    x = ref - z * (ref @ z)
    x /= np.linalg.norm(x)
    return np.array([x, np.cross(z, x), z])


@dataclass
class Grid:
    lo: np.ndarray        # corner of cell (0, 0, 0), frame coordinates, mm
    h: float              # cell size, mm
    shape: tuple

    def centres(self, idx) -> np.ndarray:
        return self.lo + (np.asarray(idx, dtype=float) + 0.5) * self.h

    def axis(self, a: int) -> np.ndarray:
        return self.lo[a] + (np.arange(self.shape[a]) + 0.5) * self.h

    def index(self, pts) -> np.ndarray:
        return np.floor((np.asarray(pts, dtype=float) - self.lo) / self.h).astype(int)


def _ray_fill(v: np.ndarray, tris: np.ndarray, lo: np.ndarray, h: float, shape, axis: int) -> np.ndarray:
    """Cells whose centre is inside the triangle soup, by winding number along rays parallel to `axis`.

    Same idea as `tfea.mesh.voxel_mesh`, vectorised over triangles: every
    triangle adds +-1 at the first cell centre past it on each ray it covers,
    and a running sum along the ray says inside or out.
    """
    perm = [(axis + 1) % 3, (axis + 2) % 3, axis]
    v = v[:, perm]
    lo = lo[perm]
    nx, ny, nz = (shape[i] for i in perm)
    a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
    area2 = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    tmin, tmax = np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c)
    i0 = np.maximum(np.ceil((tmin[:, 0] - lo[0]) / h - 0.5).astype(int), 0)
    i1 = np.minimum(np.floor((tmax[:, 0] - lo[0]) / h - 0.5).astype(int), nx - 1)
    j0 = np.maximum(np.ceil((tmin[:, 1] - lo[1]) / h - 0.5).astype(int), 0)
    j1 = np.minimum(np.floor((tmax[:, 1] - lo[1]) / h - 0.5).astype(int), ny - 1)
    ok = (np.abs(area2) > 1e-12) & (i1 >= i0) & (j1 >= j0)
    t = np.nonzero(ok)[0]
    ni, nj = i1[t] - i0[t] + 1, j1[t] - j0[t] + 1
    n = ni * nj
    diff = np.zeros((nx, ny, nz + 1), dtype=np.int16)
    # expand (triangle, ray) pairs in chunks to bound memory
    for s in range(0, len(t), 200000):
        tt, nn, nii = t[s:s + 200000], n[s:s + 200000], ni[s:s + 200000]
        rep = np.repeat(np.arange(len(tt)), nn)
        k = np.arange(len(rep)) - np.repeat(np.cumsum(nn) - nn, nn)
        T = tt[rep]
        ii = i0[T] + k % nii[rep]
        jj = j0[T] + k // nii[rep]
        x, y = lo[0] + (ii + 0.5) * h, lo[1] + (jj + 0.5) * h
        A, B, C, ar = a[T], b[T], c[T], area2[T]
        w0 = ((B[:, 0] - x) * (C[:, 1] - y) - (C[:, 0] - x) * (B[:, 1] - y)) / ar
        w1 = ((C[:, 0] - x) * (A[:, 1] - y) - (A[:, 0] - x) * (C[:, 1] - y)) / ar
        w2 = 1.0 - w0 - w1
        hit = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        z = w0[hit] * A[hit, 2] + w1[hit] * B[hit, 2] + w2[hit] * C[hit, 2]
        kk = np.clip(np.ceil((z - lo[2]) / h - 0.5).astype(int), 0, nz)
        # a face whose normal points against the ray is where the ray enters the solid
        np.add.at(diff, (ii[hit], jj[hit], kk), np.where(ar[hit] > 0, -1, 1).astype(np.int16))
    inside = np.cumsum(diff, axis=2, dtype=np.int16)[:, :, :nz] > 0
    return np.transpose(inside, np.argsort(perm))


def voxelize(verts: np.ndarray, tris: np.ndarray, grid: Grid) -> np.ndarray:
    """Cells of `grid` inside a closed-ish triangle surface (frame coordinates).

    Rays along all three axes vote: a hole in the surface streaks one ray
    direction only, so two out of three outvote it.
    """
    out = np.zeros(grid.shape, dtype=bool)
    if len(tris) == 0:
        return out
    v = np.asarray(verts, dtype=float)
    lo_i = np.maximum(grid.index(v.min(0)) - 1, 0)
    hi_i = np.minimum(grid.index(v.max(0)) + 2, grid.shape)
    if np.any(hi_i <= lo_i):
        return out
    sub = tuple(int(x) for x in hi_i - lo_i)
    lo = grid.lo + lo_i * grid.h
    votes = sum(_ray_fill(v, tris, lo, grid.h, sub, ax).astype(np.int8) for ax in range(3))
    out[lo_i[0]:hi_i[0], lo_i[1]:hi_i[1], lo_i[2]:hi_i[2]] = votes >= 2
    return out


# ---------------------------------------------------------------- fans

@dataclass
class FanPort:
    """A blower's outlet: a rectangle on one face of the fan's oriented box."""
    name: str
    centre: np.ndarray    # frame coordinates, mm
    normal: np.ndarray    # out of the fan, into the duct
    axis: np.ndarray      # fan's rotation axis
    width: float          # along cross(axis, normal), mm
    height: float         # along axis, mm
    box_lo: np.ndarray    # fan block in (normal, cross, axis) coordinates
    box_hi: np.ndarray
    open_fraction: float  # how much of the outlet face the housing leaves open
    rim: bool = True      # the opening was found inside a closed rim (else: the whole face)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def basis(self) -> np.ndarray:
        return np.array([self.normal, np.cross(self.axis, self.normal), self.axis])

    def to_json(self) -> dict:
        return {"name": self.name, "centre": self.centre.round(3).tolist(), "normal": self.normal.round(4).tolist(),
                "axis": self.axis.round(4).tolist(), "width_mm": round(self.width, 2),
                "height_mm": round(self.height, 2), "open_fraction": round(self.open_fraction, 2),
                "rim": self.rim}


def _planes(hull: ConvexHull, tol: float = 0.05):
    """Hull facets grouped into flat faces: (unit normal, offset, facet indices)."""
    eq = hull.equations
    p = hull.points[hull.simplices]
    order = np.argsort(-np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1))
    faces = []
    for i in order:
        n, d = eq[i, :3], eq[i, 3]
        for f in faces:
            if f[0] @ n > 1 - 1e-4 and abs(f[1] - d) < tol:
                f[2].append(i)
                break
        else:
            faces.append((n, d, [i]))
    return faces


def fan_outlet(name: str, verts: np.ndarray, tris: np.ndarray, min_open: float = 0.4) -> FanPort | None:
    """The outlet of a blower fan, or None for an axial fan (no open side).

    The fan's axis is the direction it is thinnest in (across its flat
    faces, which every fan has on both sides). A blower's outlet is a
    flat face of its convex hull, parallel to the axis, that the housing does
    not cover: only the rim of the outlet lies in that plane, where every
    other flat side is a wall.
    """
    v = np.asarray(verts, dtype=float)
    a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
    cr = np.cross(b - a, c - a)
    tri_area = np.linalg.norm(cr, axis=1) / 2
    tri_n = cr / np.maximum(2 * tri_area, 1e-12)[:, None]
    cen = (a + b + c) / 3
    hull = ConvexHull(v)
    p = v[hull.simplices]
    f_area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
    planes = _planes(hull)
    flat = [n for n, d, idx in planes if f_area[idx].sum() >= 100.0] or [n for n, _, _ in planes]
    axis = min(flat, key=lambda n: np.ptp(v @ n))
    best = None
    for n, d, idx in planes:
        if abs(n @ axis) > 0.1:
            continue
        area = f_area[idx].sum()
        if area < 20.0:                   # mm^2: an edge or a chamfer, not a face
            continue
        on = (np.abs(cen @ n + d) < 0.15) & (np.abs(tri_n @ n) > 0.95)
        # housing triangles in the face's plane, clipped to the face's extent
        pts = p[idx].reshape(-1, 3)
        u = np.cross(axis, n)
        lo_u, hi_u = (pts @ u).min(), (pts @ u).max()
        lo_a, hi_a = (pts @ axis).min(), (pts @ axis).max()
        inside = on & (cen @ u >= lo_u) & (cen @ u <= hi_u) & (cen @ axis >= lo_a) & (cen @ axis <= hi_a)
        covered = min(tri_area[inside].sum() / area, 1.0)
        opn = 1.0 - covered
        if opn >= min_open and (best is None or opn > best[0]):
            best = (opn, n, d, pts)
    if best is None:
        return None
    opn, n, d, pts = best
    n = n / np.linalg.norm(n)
    axis = axis - n * (axis @ n)
    axis /= np.linalg.norm(axis)
    basis = np.array([n, np.cross(axis, n), axis])
    q = v @ basis.T
    box_lo, box_hi = q.min(0), q.max(0)
    box_hi[0] = -d                        # the outlet face itself
    # the inlet is the whole face: the housing's wall thickness is not known,
    # and the duct mouth around the outlet is usually the same size or larger
    f = pts @ basis.T
    lo, hi = f.min(0), f.max(0)
    rim = _outlet_rim(v @ basis.T, tris, -d, lo, hi)
    if rim is not None:
        lo[1:], hi[1:] = rim
    else:
        # no closed rim (a fan model without its cover): the whole thickness
        lo[2], hi[2] = box_lo[2], box_hi[2]
    centre = np.array([-d, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2]) @ basis
    return FanPort(name, centre, n, axis, hi[1] - lo[1], hi[2] - lo[2], box_lo, box_hi, opn, rim is not None)


def _outlet_rim(q: np.ndarray, tris: np.ndarray, face: float, lo: np.ndarray, hi: np.ndarray, h: float = 0.25):
    """The opening inside the outlet's rim, as ((u0, a0), (u1, a1)) in fan coordinates, or None.

    The hull face of a blower's outlet side is often wider than the outlet
    (the volute curves away from it). Just inside the face the housing's
    walls form a closed ring around the real opening: fill it in 2-D.
    """
    g = Grid(np.array([face - 2.5, lo[1] - 1, lo[2] - 1]), h,
             (10, int(np.ceil((hi[1] - lo[1] + 2) / h)), int(np.ceil((hi[2] - lo[2] + 2) / h))))
    solid = voxelize(q, tris, g)
    best = None
    for k in (8, 6, 4):                    # 0.5, 1.0, 1.5 mm inside the face
        sl = solid[k]
        hole = ndimage.binary_fill_holes(sl) & ~sl
        lab, n = ndimage.label(hole)
        if n == 0:
            continue
        sizes = np.bincount(lab.ravel())[1:]
        i = int(np.argmax(sizes)) + 1
        if sizes[i - 1] * h * h < 30.0:      # mm^2: a screw hole, not an outlet
            continue
        ij = np.argwhere(lab == i)
        rect = (g.lo[1:] + ij.min(0) * h, g.lo[1:] + (ij.max(0) + 1) * h)
        if best is None or sizes[i - 1] > best[0]:
            best = (sizes[i - 1], rect)
    return None if best is None else best[1]


def fan_block(port: FanPort, grid: Grid) -> np.ndarray:
    """Cells inside the fan's oriented box: the fan is solid, it only feeds the inlet.

    The box rather than the hull: a fan sits in a pocket of the duct part,
    and the clearance around it is not a path for air.
    """
    B = port.basis
    corners = np.array([[x, y, z] for x in (port.box_lo[0], port.box_hi[0])
                        for y in (port.box_lo[1], port.box_hi[1]) for z in (port.box_lo[2], port.box_hi[2])]) @ B
    lo_i = np.maximum(grid.index(corners.min(0)), 0)
    hi_i = np.minimum(grid.index(corners.max(0)) + 1, grid.shape)
    out = np.zeros(grid.shape, dtype=bool)
    if np.any(hi_i <= lo_i):
        return out
    ii = np.meshgrid(*[np.arange(lo_i[k], hi_i[k]) for k in range(3)], indexing="ij")
    q = grid.centres(np.stack(ii, axis=-1)) @ B.T
    out[lo_i[0]:hi_i[0], lo_i[1]:hi_i[1], lo_i[2]:hi_i[2]] = np.all((q >= port.box_lo) & (q <= port.box_hi), axis=-1)
    return out


def inlet_cells(port: FanPort, grid: Grid, fluid: np.ndarray) -> np.ndarray:
    """Fluid cells just past the fan's outlet rectangle: where the air enters."""
    B = port.basis
    half = np.array([0, port.width / 2, port.height / 2])
    c = B @ port.centre
    corners = np.array([[x, y, z] for x in (c[0], c[0] + 1.5 * grid.h) for y in (c[1] - half[1], c[1] + half[1])
                        for z in (c[2] - half[2], c[2] + half[2])]) @ B
    lo_i = np.maximum(grid.index(corners.min(0)) - 1, 0)
    hi_i = np.minimum(grid.index(corners.max(0)) + 2, grid.shape)
    out = np.zeros(grid.shape, dtype=bool)
    if np.any(hi_i <= lo_i):
        return out
    ii = np.meshgrid(*[np.arange(lo_i[k], hi_i[k]) for k in range(3)], indexing="ij")
    q = grid.centres(np.stack(ii, axis=-1)) @ B.T - c
    sel = (q[..., 0] > 0) & (q[..., 0] <= 1.5 * grid.h) & (np.abs(q[..., 1]) <= half[1]) & (np.abs(q[..., 2]) <= half[2])
    out[lo_i[0]:hi_i[0], lo_i[1]:hi_i[1], lo_i[2]:hi_i[2]] = sel
    return out & fluid


# ---------------------------------------------------------------- the domain

@dataclass
class Body:
    """A solid in the toolhead, already in frame coordinates."""
    name: str
    kind: str              # "fan" (a part-cooling candidate), "hotend", or anything else (a plain solid)
    verts: np.ndarray
    tris: np.ndarray
    group: str = ""        # fan pieces with the same group are one fan


@dataclass
class Outlet:
    centre: np.ndarray     # frame coordinates, mm
    normal: np.ndarray     # direction the air leaves the duct
    area: float            # mm^2, the cut's voxel faces projected on `normal`
    aim: np.ndarray        # where `normal` from `centre` meets the bed (frame), or nan
    miss: float            # closest distance of that line to the nozzle tip, mm
    side: str              # "left", "right" or "centre" of the nozzle (frame x)

    def to_json(self) -> dict:
        return {"centre": self.centre.round(2).tolist(), "normal": self.normal.round(3).tolist(),
                "area_mm2": round(self.area, 1), "aim": np.round(self.aim, 2).tolist(),
                "miss_mm": round(self.miss, 2), "side": self.side}


@dataclass
class Domain:
    grid: Grid
    frame: np.ndarray                  # rows: frame axes in CAD coordinates
    nozzle: np.ndarray                 # frame coordinates
    bed_z: float
    label: np.ndarray                  # 0 solid, 1 open air, 2 duct, 3+k open air just past outlet k
    inlets: list[np.ndarray]           # bool masks, one per fan port: the first air past its outlet
    ports: list[FanPort]
    outlets: list[Outlet]
    hot: np.ndarray                    # hotend solid cells
    notes: list[str] = field(default_factory=list)
    inlet_area: list = field(default_factory=list)   # mm^2 of voxel faces each fan blows through

    @property
    def fluid(self) -> np.ndarray:
        return self.label > 0

    @property
    def duct(self) -> np.ndarray:
        return self.label == 2

    def report(self) -> dict:
        cell = self.grid.h ** 3 / 1000.0
        return {"cell_mm": self.grid.h, "shape": list(self.grid.shape),
                "box_lo": self.grid.lo.round(2).tolist(),
                "box_hi": (self.grid.lo + np.array(self.grid.shape) * self.grid.h).round(2).tolist(),
                "fluid_cm3": round(float(self.fluid.sum()) * cell, 2),
                "duct_cm3": round(float(self.duct.sum()) * cell, 2),
                "fans": [p.to_json() for p in self.ports],
                "inlet_area_mm2": [round(a, 1) for a in self.inlet_area],
                "outlets": [o.to_json() for o in self.outlets], "notes": self.notes}


def _fan_groups(bodies: list[Body]) -> list[list[Body]]:
    """Fan pieces that overlap (housing and rotor) or share a group are one fan."""
    fans = [b for b in bodies if b.kind == "fan"]
    box = np.array([[b.verts.min(0), b.verts.max(0)] for b in fans]).reshape(-1, 2, 3)
    parent = list(range(len(fans)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i in range(len(fans)):
        for j in range(i):
            touch = np.all((box[i, 0] <= box[j, 1] + 0.5) & (box[j, 0] <= box[i, 1] + 0.5))
            if touch or (fans[i].group and fans[i].group == fans[j].group):
                parent[root(i)] = root(j)
    groups: dict[int, list[Body]] = {}
    for i, b in enumerate(fans):
        groups.setdefault(root(i), []).append(b)
    return list(groups.values())


def _ports(bodies: list[Body]) -> tuple[list[FanPort], list[Body]]:
    """Blower outlets among the fans; axial fans (no open side) become plain solids."""
    ports, axial = [], []
    for bs in _fan_groups(bodies):
        v = np.vstack([b.verts for b in bs])
        off = np.cumsum([0] + [len(b.verts) for b in bs[:-1]])
        t = np.vstack([b.tris + o for b, o in zip(bs, off)])
        name = max(bs, key=lambda b: len(b.verts)).group or bs[0].name
        port = fan_outlet(name, v, t)
        if port is None:
            axial += bs
        else:
            ports.append(port)
    return ports, axial


DIRECTIONS = [np.array(d) for d in np.ndindex(3, 3, 3) if d != (1, 1, 1)]
DIRECTIONS = [d - 1 for d in DIRECTIONS]


def _escape(blocked: np.ndarray, d: np.ndarray) -> np.ndarray:
    """Cells from which a straight line along lattice direction `d` leaves the box without touching `blocked`.

    A diagonal step also needs the face neighbours it passes between to be
    clear, so a line cannot slip between two solid cells that share an edge.
    """
    stop = blocked.copy()
    if np.abs(d).sum() > 1:
        for a in np.nonzero(d)[0]:
            e = np.zeros(3, int)
            e[a] = d[a]
            stop |= _shifted(blocked, e, False)
    a = int(np.nonzero(d)[0][0])
    s = np.moveaxis(stop, a, 0)
    dd = np.delete(d, a)
    out = np.zeros_like(s)
    order = range(len(s) - 1, -1, -1) if d[a] > 0 else range(len(s))
    nxt = None
    for i in order:
        if nxt is None:
            ahead = np.ones(s.shape[1:], dtype=bool)
        else:
            p = np.pad(nxt, 1, constant_values=True)
            ahead = p[1 + dd[0]:1 + dd[0] + s.shape[1], 1 + dd[1]:1 + dd[1] + s.shape[2]]
        out[i] = ~s[i] & ahead
        nxt = out[i]
    return np.moveaxis(out, 0, a)


def _shifted(m: np.ndarray, e: np.ndarray, fill: bool) -> np.ndarray:
    """out[x] = m[x + e], `fill` outside."""
    p = np.pad(m, 1, constant_values=fill)
    return p[tuple(slice(1 + k, 1 + k + n) for k, n in zip(e, m.shape))]


def openness(blocked: np.ndarray) -> np.ndarray:
    """How many of the 26 lattice directions see out of the box from each cell (0 to 26)."""
    n = np.zeros(blocked.shape, dtype=np.int8)
    for d in DIRECTIONS:
        n += _escape(blocked, d)
    return n


def _outlets(label: np.ndarray, grid: Grid, nozzle: np.ndarray, bed_z: float) -> list[Outlet]:
    """Area, direction and aim of each outlet, from the voxel faces between the duct and the air past it."""
    out = []
    duct = label == 2
    for k in range(3, int(label.max()) + 1):
        mask = label == k
        vec, cen, nf = np.zeros(3), np.zeros(3), 0
        for ax in range(3):
            for s in (1, -1):
                e = np.zeros(3, int)
                e[ax] = -s
                f = mask & _shifted(duct, e, False)          # duct cell on side -s
                cnt = int(f.sum())
                if cnt:
                    vec[ax] += s * cnt * grid.h ** 2
                    c = grid.centres(np.argwhere(f))
                    c[:, ax] -= s * grid.h / 2
                    cen += c.sum(0)
                    nf += cnt
        if nf == 0:
            continue
        cen /= nf
        area = float(np.linalg.norm(vec))
        n = vec / area if area > 0 else np.zeros(3)
        aim = cen + (bed_z - cen[2]) / n[2] * n if n[2] < -1e-6 else np.full(3, np.nan)
        d = nozzle - cen
        miss = float(np.linalg.norm(d - n * max(d @ n, 0.0)))
        dx = cen[0] - nozzle[0]
        side = "centre" if abs(dx) < 2.0 else ("right" if dx > 0 else "left")
        out.append(Outlet(cen, n, area, aim, miss, side))
    return out


def build_domain(bodies: list[Body], nozzle, h: float = 0.5, margin: float = 15.0, bed_gap: float = 0.2,
                 frame: np.ndarray | None = None, max_view: int = 3, leak_r: float = 1.0, min_outlet: float = 2.0,
                 box: tuple | None = None, seals: list | None = None,
                 reach: float = 40.0) -> Domain:
    """Fluid domain, fan inlets and duct outlets for one toolhead.

    `bodies` and `nozzle` are in frame coordinates (z up). The box spans the
    blowers, the nozzle and the parts touching them (to `reach` mm beyond),
    plus `margin`, from the bed (`bed_gap` below the nozzle tip) to just
    above the highest fan; `box` = (lo, hi) overrides it.

    The duct is the air the fan feeds that cannot see out: from at most
    `max_view` of 26 directions does a straight line reach the box's sides,
    top or bottom (the bed does not hide anything here, so the air under the
    shroud counts as open), and that the fan reaches without passing a gap
    narrower than 2 `leak_r` (so a cavity that joins the duct through a
    crack between two parts is not duct). Where the duct meets the open air
    are its outlets; openings under `min_outlet` mm^2 are reported as leaks.

    `seals` is the manual override: boxes (lo, hi) in frame coordinates that
    count as solid while the duct is found (not in the solver's domain), to
    cut a path the automatic rule got wrong.
    """
    frame = np.eye(3) if frame is None else frame
    nozzle = np.asarray(nozzle, dtype=float)
    notes = []
    ports, axial = _ports(bodies)
    if not ports:
        notes.append("no blower fan found: no fan has an open flat side")
    bed_z = nozzle[2] - bed_gap
    if box is None:
        pts = [nozzle[None]]
        for p in ports:
            q = np.array([[x, y, z] for x in (p.box_lo[0], p.box_hi[0]) for y in (p.box_lo[1], p.box_hi[1])
                          for z in (p.box_lo[2], p.box_hi[2])]) @ p.basis
            pts.append(q)
        pts = np.vstack(pts)
        # parts that touch the fans' and nozzle's box carry the duct: take
        # them in, up to `reach` mm further
        core_lo, core_hi = pts.min(0), pts.max(0)
        for b in bodies:
            blo, bhi = b.verts.min(0), b.verts.max(0)
            if b.kind != "fan" and np.all((blo <= core_hi) & (bhi >= core_lo)):
                pts = np.vstack([pts, np.clip([blo, bhi], core_lo - reach, core_hi + reach)])
        lo = pts.min(0) - margin
        hi = pts.max(0) + margin
        lo[2], hi[2] = bed_z, pts[:, 2].max() + 2.0
    else:
        lo, hi = (np.asarray(x, dtype=float).copy() for x in box)
        lo[2] = bed_z
    shape = tuple(int(x) for x in np.ceil((hi - lo) / h))
    grid = Grid(lo, h, shape)
    solid = np.zeros(shape, dtype=bool)
    hot = np.zeros(shape, dtype=bool)
    axial_ids = {id(b) for b in axial}
    if axial:
        notes.append(f"{len(axial)} piece(s) of axial fans left out: the air passes through them freely")
    for b in bodies:
        if b.kind == "fan":
            continue                     # blowers become their block, axial fans are left open
        m = voxelize(b.verts, b.tris, grid)
        solid |= m
        if b.kind == "hotend":
            hot |= m
    for p in ports:
        solid |= fan_block(p, grid)
    air = ~solid
    inlets = [inlet_cells(p, grid, air) for p in ports]
    for p, m in zip(ports, inlets):
        if not m.any():
            notes.append(f"fan {p.name}: its outlet opens onto no air inside the box")
    # the solver's domain: air connected to an inlet
    lab, _ = ndimage.label(air, _FACE6)
    keep = np.unique(np.concatenate([lab[m] for m in inlets])) if inlets else np.array([], int)
    keep = keep[keep > 0]
    fluid = np.isin(lab, keep) if len(keep) else air
    label = np.where(fluid, 1, 0).astype(np.int16)
    # the duct: air the fans feed that sees out in few directions, reached
    # from the fan without squeezing through a gap narrower than 2 `leak_r`
    sealed = solid.copy()
    for s_lo, s_hi in seals or []:
        i0 = np.clip(grid.index(s_lo), 0, shape)
        i1 = np.clip(grid.index(s_hi) + 1, 0, shape)
        sealed[i0[0]:i1[0], i0[1]:i1[1], i0[2]:i1[2]] = True
    blind = fluid & ~sealed & (openness(sealed) <= max_view)
    core = blind & (ndimage.distance_transform_edt(~sealed, sampling=h) > leak_r)
    cl, _ = ndimage.label(core, _FACE6)
    fed = []
    for p, m in zip(ports, inlets):
        near = ndimage.binary_dilation(m, _FACE6, iterations=int(np.ceil(2 * leak_r / h)) + 1)
        ids, cnt = np.unique(cl[near], return_counts=True)
        cnt, ids = cnt[ids > 0], ids[ids > 0]
        if len(ids) == 0:
            notes.append(f"fan {p.name}: the air just past its outlet already sees out: no duct found")
            continue
        fed.append(int(ids[np.argmax(cnt)]))
    duct = np.zeros(shape, dtype=bool)
    if fed:
        grown = ndimage.distance_transform_edt(~np.isin(cl, fed), sampling=h) <= leak_r + h
        bl, _ = ndimage.label(blind & grown, _FACE6)
        ids = np.unique(bl[np.isin(cl, fed)])
        duct = np.isin(bl, ids[ids > 0])
    label[duct] = 2
    dropped = sum(int((m & ~duct).sum()) for m in inlets)
    if dropped and fed:
        notes.append(f"{dropped * h * h / 1.5:.0f} mm^2 of the fan outlets open outside the duct: not used as inlet")
        inlets = [m & duct for m in inlets]
    # outlets: pieces of open air touching the duct
    fringe = fluid & ~duct & ndimage.binary_dilation(duct, _FACE6)
    fl, n = ndimage.label(fringe, np.ones((3, 3, 3), bool))
    k = 3
    for i in range(1, n + 1):
        label[fl == i] = k
        k += 1
    outlets = _outlets(label, grid, nozzle, bed_z)
    # order by size; tiny openings are leaks, not outlets
    order = sorted(range(len(outlets)), key=lambda i: -outlets[i].area)
    relabel = np.zeros(int(label.max()) + 1, dtype=np.int16)
    relabel[:3] = [0, 1, 2]
    kept, leak = [], 0.0
    for i in order:
        if outlets[i].area >= min_outlet:
            kept.append(outlets[i])
            relabel[3 + i] = 2 + len(kept)
        else:
            leak += outlets[i].area
            relabel[3 + i] = 1
    label = relabel[label]
    if leak:
        notes.append(f"{leak:.1f} mm^2 of small openings in the duct (each under {min_outlet:g} mm^2) counted as leaks")
    area = []
    for p, m in zip(ports, inlets):
        blk = fan_block(p, grid)
        area.append(sum(float((m & _shifted(blk, e * s, False)).sum()) for e in np.eye(3, dtype=int)
                        for s in (1, -1)) * h * h)
    dom = Domain(grid, frame, nozzle, bed_z, label, inlets, ports, kept, hot, notes, area)
    d = dom.duct
    if d.any() and (d[0].any() or d[-1].any() or d[:, 0].any() or d[:, -1].any() or d[:, :, -1].any()):
        notes.append("the duct reaches the box's side: widen the box (margin) or the duct is misread")
    return dom


_FACE6 = ndimage.generate_binary_structure(3, 1)


def _hull_tris(verts: np.ndarray) -> np.ndarray:
    """Convex hull triangles, wound so their normals point outwards."""
    hull = ConvexHull(verts)
    s = hull.simplices.copy()
    p = hull.points[s]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    flip = np.einsum("ij,ij->i", n, hull.equations[:, :3]) < 0
    s[flip] = s[flip][:, ::-1]
    return s
