"""Solver meshes for the fluid, as OpenFOAM-style face lists.

Two ways in:

- `voxel_polymesh`: the voxel domain itself, one hexahedron per fluid cell.
  Always works (the domain already exists), walls are staircases. Good for a
  first look and for comparing two ducts meshed the same way; the walls'
  steps add some loss, so absolute pressure drops read high.
- `gmsh_polymesh`: tetrahedra from gmsh for geometry clean enough for an
  OpenCascade boolean (a box minus the solids). Smooth walls and graded
  cells, but toolhead CAD often breaks the boolean (see the README notes).

For production runs `foam.write_snappy_case` hands the same domain to
snappyHexMesh, which snaps the cells to the parts' surfaces.
Coordinates here are mm; `foam` scales to metres when it writes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .domain import Domain, fan_block


@dataclass
class PolyMesh:
    points: np.ndarray            # (n,3) mm
    faces: list                   # list of vertex index arrays, or an (m,k) array
    owner: np.ndarray             # (m,)
    neighbour: np.ndarray         # (n_internal,)
    patches: list = field(default_factory=list)   # [(name, start, count)] in face order

    @property
    def n_cells(self) -> int:
        return int(max(self.owner.max(), self.neighbour.max() if len(self.neighbour) else -1)) + 1

    def face_geometry(self):
        """Area vectors (normal from owner to neighbour, length = area) and centres of all faces."""
        got = self.__dict__.get("_face_geometry")
        if got is not None:
            return got
        if isinstance(self.faces, np.ndarray):
            groups = [(np.arange(len(self.faces)), self.faces)]
        else:
            # faces of one vertex count together, so no loop over single faces
            size = np.fromiter((len(f) for f in self.faces), dtype=np.int64, count=len(self.faces))
            groups = []
            for k in np.unique(size):
                idx = np.flatnonzero(size == k)
                groups.append((idx, np.array([self.faces[i] for i in idx], dtype=np.int64).reshape(len(idx), k)))
        s, c = np.zeros((len(self.faces), 3)), np.zeros((len(self.faces), 3))
        for idx, fa in groups:
            p = self.points[fa]
            m = p.mean(axis=1)
            k = fa.shape[1]
            s[idx] = sum(np.cross(p[:, i] - m, p[:, (i + 1) % k] - m) for i in range(k)) / 2
            c[idx] = m
        self.__dict__["_face_geometry"] = (s, c)
        return s, c

    def cell_geometry(self):
        """Cell volumes and centres (from the faces, as OpenFOAM does to first order)."""
        got = self.__dict__.get("_cell_geometry")
        if got is not None:
            return got
        s, c = self.face_geometry()
        n = self.n_cells
        ni = len(self.neighbour)
        # divergence theorem: V = 1/3 sum(x_f . S_f), outward per cell
        fv = (c * s).sum(1) / 3
        vol = np.bincount(self.owner, fv, n) - np.bincount(self.neighbour, fv[:ni], n)
        a = np.linalg.norm(s, axis=1)
        w = np.bincount(self.owner, a, n) + np.bincount(self.neighbour, a[:ni], n)
        cen = np.column_stack([np.bincount(self.owner, c[:, j] * a, n)
                               + np.bincount(self.neighbour, c[:ni, j] * a[:ni], n) for j in range(3)])
        self.__dict__["_cell_geometry"] = (vol, cen / w[:, None])
        return self.__dict__["_cell_geometry"]

    def check(self) -> dict:
        """What checkMesh would complain about first: open cells, inside-out faces, bad ordering."""
        s, _ = self.face_geometry()
        n = self.n_cells
        ni = len(self.neighbour)
        closure = np.zeros((n, 3))
        np.add.at(closure, self.owner, s)
        np.add.at(closure, self.neighbour, -s[:ni])
        size = np.zeros(n)
        a = np.linalg.norm(s, axis=1)
        np.add.at(size, self.owner, a)
        np.add.at(size, self.neighbour, a[:ni])
        vol, _ = self.cell_geometry()
        own, nei = self.owner[:ni], self.neighbour
        ordered = bool(np.all(own < nei)) and bool(np.all(np.diff(own) >= 0))
        return {"cells": n, "faces": len(self.owner), "internal_faces": ni,
                "max_open": float((np.linalg.norm(closure, axis=1) / np.maximum(size, 1e-30)).max()),
                "min_volume": float(vol.min()), "upper_triangular": ordered,
                "patches": {name: cnt for name, _, cnt in self.patches}}


def _quad(a: int, sign: int, base: np.ndarray, nid) -> np.ndarray:
    """Corners of the voxel faces normal to axis a at node positions `base`, wound so the normal is sign * e_a."""
    b, c = (a + 1) % 3, (a + 2) % 3
    corners = []
    for db, dc in ((0, 0), (1, 0), (1, 1), (0, 1)):
        off = np.zeros(3, int)
        off[b], off[c] = db, dc
        corners.append(nid(base + off))
    q = np.stack(corners, axis=1)
    return q if sign > 0 else q[:, ::-1]


def voxel_polymesh(dom: Domain) -> PolyMesh:
    """One hexahedron per fluid voxel, with patches:

    inlet<k> (fan k's outlet face), bed, open (the box's other faces),
    hotend (hotend surfaces) and walls (everything else solid).
    """
    g = dom.grid
    fluid = dom.fluid
    shape = np.array(g.shape)
    cid = np.full(g.shape, -1, dtype=np.int64)
    cid[fluid] = np.arange(int(fluid.sum()))
    # what lies beyond each boundary face: 0 wall, 1 hotend, 2 fan block, 3 bed, 4 open
    kind = np.zeros(g.shape, dtype=np.int8)
    kind[dom.hot] = 1
    blocks = [fan_block(p, g) for p in dom.ports]
    for b in blocks:
        kind[b & ~fluid] = 2
    inlet_of = np.full(g.shape, -1, dtype=np.int16)
    for k, m in enumerate(dom.inlets):
        inlet_of[m] = k
    ny, nz = g.shape[1] + 1, g.shape[2] + 1
    nid = lambda ijk: (ijk[:, 0] * ny + ijk[:, 1]) * nz + ijk[:, 2]
    int_f, int_o, int_n = [], [], []
    bnd = {}                                    # patch name -> (faces, owners)
    for a in range(3):
        e = np.zeros(3, int)
        e[a] = 1
        idx = np.argwhere(fluid)
        nb = idx + e
        inside = nb[:, a] < shape[a]
        nbf = np.zeros(len(idx), bool)
        nbf[inside] = fluid[tuple(nb[inside].T)]
        # internal faces between x and x + e_a
        x = idx[nbf]
        int_f.append(_quad(a, 1, x + e, nid))
        int_o.append(cid[tuple(x.T)])
        int_n.append(cid[tuple((x + e).T)])
        for sign in (1, -1):
            nb = idx + sign * e
            inside = (nb[:, a] >= 0) & (nb[:, a] < shape[a])
            nbf = np.zeros(len(idx), bool)
            nbf[inside] = fluid[tuple(nb[inside].T)]
            x = idx[~nbf]
            ins = inside[~nbf]
            base = x + e if sign > 0 else x
            quads = _quad(a, sign, base, nid)
            names = np.empty(len(x), dtype=object)
            outside = ~ins
            names[outside] = "bed" if (a == 2 and sign < 0) else "open"
            nbx = (x + sign * e)[ins]
            kk = kind[tuple(nbx.T)]
            nm = np.where(kk == 1, "hotend", "walls").astype(object)
            fan = kk == 2
            ik = inlet_of[tuple(x[ins].T)]
            nm[fan & (ik >= 0)] = [f"inlet{k}" for k in ik[fan & (ik >= 0)]]
            names[ins] = nm
            for name in set(names):
                sel = names == name
                f, o = bnd.setdefault(name, ([], []))
                f.append(quads[sel])
                o.append(cid[tuple(x[sel].T)])
    faces = np.vstack(int_f)
    own = np.concatenate(int_o)
    nei = np.concatenate(int_n)
    order = np.lexsort((nei, own))
    faces, own, nei = faces[order], own[order], nei[order]
    patches, all_f, all_o = [], [faces], [own]
    start = len(faces)
    order_names = sorted(n for n in bnd if n.startswith("inlet")) + [n for n in ("bed", "open", "hotend", "walls")
                                                                    if n in bnd]
    for name in order_names:
        f = np.vstack(bnd[name][0])
        o = np.concatenate(bnd[name][1])
        patches.append((name, start, len(f)))
        start += len(f)
        all_f.append(f)
        all_o.append(o)
    faces = np.vstack(all_f)
    owner = np.concatenate(all_o)
    used, inv = np.unique(faces, return_inverse=True)
    gi = used // (ny * nz)
    gj = (used // nz) % ny
    gk = used % nz
    points = g.lo + g.h * np.column_stack([gi, gj, gk]).astype(float)
    return PolyMesh(points, inv.reshape(faces.shape), owner, nei, patches)


def tet_polymesh(nodes: np.ndarray, tets: np.ndarray, tris: np.ndarray, tri_patch: np.ndarray,
                 names: list[str]) -> PolyMesh:
    """Face lists for a linear tet mesh; boundary triangles carry patch numbers into `names`."""
    p = nodes[tets]
    neg = np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0]) < 0
    tets = tets.copy()
    tets[neg] = tets[neg][:, [0, 2, 1, 3]]     # positive volume
    # faces wound outwards for a positive tet: (0,2,1), (0,1,3), (0,3,2), (1,2,3)
    local = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    f = tets[:, local].reshape(-1, 3)
    cell = np.repeat(np.arange(len(tets)), 4)
    key = np.sort(f, axis=1)
    order = np.lexsort(key.T[::-1])
    key, f, cell = key[order], f[order], cell[order]
    same = np.all(key[1:] == key[:-1], axis=1)
    first = np.nonzero(same)[0]
    paired = np.zeros(len(f), bool)
    paired[first] = paired[first + 1] = True
    a, b = first, first + 1
    lo = np.where(cell[a] < cell[b], a, b)
    hi = np.where(cell[a] < cell[b], b, a)
    int_faces, own, nei = f[lo], cell[lo], cell[hi]
    o = np.lexsort((nei, own))
    int_faces, own, nei = int_faces[o], own[o], nei[o]
    bf, bc = f[~paired], cell[~paired]
    # patch of each boundary face from the tagged triangles
    tkey = np.sort(tris, axis=1)
    lookup = {tuple(k): int(pp) for k, pp in zip(tkey, tri_patch)}
    bp = np.array([lookup.get(tuple(k), -1) for k in np.sort(bf, axis=1)])
    if (bp < 0).any():
        raise ValueError(f"{int((bp < 0).sum())} boundary faces carry no patch")
    faces, owner, patches, start = [int_faces], [own], [], len(int_faces)
    for k, name in enumerate(names):
        sel = bp == k
        if sel.any():
            faces.append(bf[sel])
            owner.append(bc[sel])
            patches.append((name, start, int(sel.sum())))
            start += int(sel.sum())
    return PolyMesh(nodes.astype(float), np.vstack(faces), np.concatenate(owner), nei, patches)


def gmsh_polymesh(box_lo, box_hi, solids: list, inlets: list, h_wall: float, h_far: float,
                  bed: bool = True, hot: list | None = None) -> PolyMesh:
    """Tetrahedra in a box minus `solids`, from gmsh with OpenCascade.

    `solids`: BREP file paths (mm). `inlets`: [(centre, normal, half_u, half_v)]
    rectangles lying on solid faces; a boundary surface whose centre lies in
    one becomes inlet<k>. `hot`: indices into `solids` whose surfaces are the
    hotend patch. Cells are `h_wall` at the walls, growing to `h_far`.

    For previews only: on tetrahedra the solver overstates wall friction (a
    laminar pipe reads 27 % too much pressure drop at any cell size), where
    hexes are within 2 %.
    """
    import gmsh
    from ..mesh import _start_gmsh
    _start_gmsh(0)
    try:
        gmsh.model.add("fluid")
        occ = gmsh.model.occ
        lo, hi = np.asarray(box_lo, float), np.asarray(box_hi, float)
        box = occ.addBox(*lo, *(hi - lo))
        tools, owner_of = [], {}
        for i, path in enumerate(solids):
            for d, t in occ.importShapes(path):
                if d == 3:
                    tools.append((3, t))
                    owner_of[t] = i
        occ.synchronize()
        if tools:
            out, out_map = occ.cut([(3, box)], tools, removeTool=False)
        else:
            out = [(3, box)]
        occ.synchronize()
        vols = [t for d, t in out if d == 3]
        if not vols:
            raise RuntimeError("the boolean left no fluid")
        keep = max(vols, key=lambda t: occ.getMass(3, t))
        for d, t in gmsh.model.getEntities(3):
            if t != keep:
                gmsh.model.removeEntities([(3, t)], recursive=False)
        occ.remove([d for d in tools], recursive=True)
        occ.synchronize()
        surfs = [t for _, t in gmsh.model.getBoundary([(3, keep)], oriented=False)]
        names = [f"inlet{k}" for k in range(len(inlets))] + ["bed", "open", "hotend", "walls"]
        groups: dict[int, list[int]] = {}
        hot_boxes = []
        for i in hot or []:
            g2 = gmsh.model.occ.importShapes(solids[i])
            occ.synchronize()
            bb = np.array([gmsh.model.getBoundingBox(d, t) for d, t in g2])
            hot_boxes.append((bb[:, :3].min(0) - 0.05, bb[:, 3:].max(0) + 0.05))
            occ.remove(g2, recursive=True)
            occ.synchronize()
        for s in surfs:
            c = np.array(occ.getCenterOfMass(2, s))
            n = names.index("walls")
            for k, (cen, nrm, hu, hv) in enumerate(inlets):
                cen, nrm = np.asarray(cen, float), np.asarray(nrm, float)
                u = np.cross(nrm, [1, 0, 0] if abs(nrm[0]) < 0.9 else [0, 1, 0])
                u /= np.linalg.norm(u)
                v = np.cross(nrm, u)
                r = c - cen
                if abs(r @ nrm) < 1e-3 and abs(r @ u) <= max(hu, hv) and abs(r @ v) <= max(hu, hv):
                    n = k
                    break
            else:
                if bed and abs(c[2] - lo[2]) < 1e-6:
                    n = names.index("bed")
                elif np.any(np.abs(c - lo) < 1e-6) or np.any(np.abs(c - hi) < 1e-6):
                    n = names.index("open")
                elif any(np.all((c >= a) & (c <= b)) for a, b in hot_boxes):
                    n = names.index("hotend")
            groups.setdefault(n, []).append(s)
        for n, ss in groups.items():
            gmsh.model.addPhysicalGroup(2, ss, n + 1, names[n])
        gmsh.model.addPhysicalGroup(3, [keep], 1, "fluid")
        wall_s = [s for n, ss in groups.items() if names[n] not in ("open", "bed") for s in ss]
        f = gmsh.model.mesh.field
        dist = f.add("Distance")
        f.setNumbers(dist, "SurfacesList", wall_s)
        th = f.add("Threshold")
        f.setNumber(th, "InField", dist)
        f.setNumber(th, "SizeMin", h_wall)
        f.setNumber(th, "SizeMax", h_far)
        f.setNumber(th, "DistMin", 2 * h_wall)
        f.setNumber(th, "DistMax", 10 * h_far)
        f.setAsBackgroundMesh(th)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        gmsh.model.mesh.generate(3)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        idx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        idx[tags.astype(np.int64)] = np.arange(len(tags))
        nodes = coords.reshape(-1, 3)
        _, tn = gmsh.model.mesh.getElementsByType(4)
        tets = idx[tn.astype(np.int64)].reshape(-1, 4)
        tris, tp = [], []
        for n, ss in groups.items():
            for s in ss:
                _, _, en = gmsh.model.mesh.getElements(2, s)
                t = idx[np.asarray(en[0], dtype=np.int64)].reshape(-1, 3)
                tris.append(t)
                tp.append(np.full(len(t), n))
    finally:
        gmsh.finalize()
    return tet_polymesh(nodes, tets, np.vstack(tris), np.concatenate(tp), names)
