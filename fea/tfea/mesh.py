"""Meshing of single solids: tetrahedra with gmsh, bricks as a fallback."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

import gmsh
import numpy as np
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape


@dataclass
class Mesh:
    nodes: np.ndarray      # (n,3) mm
    elems: np.ndarray      # (m,10) gmsh-ordered tet10, or (m,8) hexahedra; zero-based
    surf_tris: np.ndarray  # (k,3) corner nodes of boundary triangles (for display)
    etype: str = "C3D10"   # CalculiX element type

    @property
    def volume(self) -> float:
        if self.etype == "C3D10":
            return float(_tet_volumes(self.nodes, self.elems).sum())
        p = self.nodes[self.elems]
        return float(np.prod(p[:, 6] - p[:, 0], axis=1).sum())   # axis-aligned bricks


def _tet_volumes(nodes: np.ndarray, tets: np.ndarray) -> np.ndarray:
    p = nodes[tets[:, :4]]
    return np.abs(np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]),
                            p[:, 3] - p[:, 0])) / 6.0


def _drop_slivers(nodes: np.ndarray, tets: np.ndarray, min_quality: float = 0.02) -> np.ndarray:
    """Remove near-flat tets.

    They carry almost no volume, but the solution at their nodes is so poorly
    conditioned that strain energies computed from it come out wildly wrong.
    """
    p = nodes[tets[:, :4]]
    edges = np.linalg.norm(p[:, [0, 0, 0, 1, 1, 2]] - p[:, [1, 2, 3, 2, 3, 3]], axis=2)
    quality = _tet_volumes(nodes, tets) * 6 * np.sqrt(2) / edges.max(axis=1) ** 3   # 1 = regular
    return tets[quality >= min_quality]


def _compact(nodes: np.ndarray, elems: np.ndarray, tris: np.ndarray):
    """Keep the largest piece joined through element faces and drop unreferenced nodes.

    Elements touching only along an edge or at a corner would act as hinges and
    show up as zero-frequency modes, so those connections do not count.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    m = len(elems)
    if elems.shape[1] == 10:
        local = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    else:
        local = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    faces = np.sort(np.concatenate([elems[:, f] for f in local]), axis=1)
    owner = np.tile(np.arange(m), len(local))
    order = np.lexsort(faces.T[::-1])
    faces, owner = faces[order], owner[order]
    same = (faces[1:] == faces[:-1]).all(axis=1)
    r, c = owner[:-1][same], owner[1:][same]
    _, label = connected_components(coo_matrix((np.ones(len(r), dtype=np.int8), (r, c)), shape=(m, m)),
                                    directed=False)
    elems = elems[label == np.bincount(label).argmax()]
    used = np.unique(elems)
    remap = np.full(len(nodes), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    tris = tris[(remap[tris] >= 0).all(axis=1)] if len(tris) else tris
    return nodes[used], remap[elems], remap[tris]


def voxel_mesh(verts: np.ndarray, tris: np.ndarray, h: float) -> Mesh:
    """Brick mesh of the space enclosed by a triangle soup.

    Fallback for solids whose surfaces overlap or self-intersect, where every
    surface-conforming mesher gives up. Inside/outside comes from the winding
    number along vertical rays, which tolerates small defects in the surface.
    """
    v = verts.astype(float)
    lo = v.min(axis=0) - h * 0.5137      # off-grid so rays do not run along triangle edges
    dims = np.ceil((v.max(axis=0) - lo) / h).astype(int) + 1
    nx, ny, nz = dims
    diff = np.zeros((nx, ny, nz + 1), dtype=np.int32)
    a, b, c = v[tris[:, 0]], v[tris[:, 1]], v[tris[:, 2]]
    area2 = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    tmin = np.minimum(np.minimum(a, b), c)
    tmax = np.maximum(np.maximum(a, b), c)
    i0 = np.ceil((tmin[:, 0] - lo[0]) / h - 0.5).astype(int)
    i1 = np.floor((tmax[:, 0] - lo[0]) / h - 0.5).astype(int)
    j0 = np.ceil((tmin[:, 1] - lo[1]) / h - 0.5).astype(int)
    j1 = np.floor((tmax[:, 1] - lo[1]) / h - 0.5).astype(int)
    for t in np.nonzero((np.abs(area2) > 1e-12) & (i1 >= i0) & (j1 >= j0))[0]:
        ii, jj = np.meshgrid(np.arange(i0[t], i1[t] + 1), np.arange(j0[t], j1[t] + 1), indexing="ij")
        x = lo[0] + (ii + 0.5) * h
        y = lo[1] + (jj + 0.5) * h
        w0 = ((b[t, 0] - x) * (c[t, 1] - y) - (c[t, 0] - x) * (b[t, 1] - y)) / area2[t]
        w1 = ((c[t, 0] - x) * (a[t, 1] - y) - (a[t, 0] - x) * (c[t, 1] - y)) / area2[t]
        w2 = 1.0 - w0 - w1
        hit = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not hit.any():
            continue
        z = w0[hit] * a[t, 2] + w1[hit] * b[t, 2] + w2[hit] * c[t, 2]
        k = np.clip(np.ceil((z - lo[2]) / h - 0.5).astype(int), 0, nz)   # first cell centre above
        # a face whose normal points down is where an upward ray enters the solid
        np.add.at(diff, (ii[hit], jj[hit], k), -1 if area2[t] > 0 else 1)
    inside = np.cumsum(diff, axis=2)[:, :, :nz] > 0
    if not inside.any():
        raise RuntimeError("voxel meshing found no interior")
    ci, cj, ck = np.nonzero(inside)
    nid = lambda i, j, k: (i * (ny + 1) + j) * (nz + 1) + k
    corners = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    hexes = np.stack([nid(ci + di, cj + dj, ck + dk) for di, dj, dk in corners], axis=1)
    # exposed faces, as two triangles each, for display
    pad = np.pad(inside, 1)
    faces = [((-1, 0, 0), (0, 4, 7, 3)), ((1, 0, 0), (1, 2, 6, 5)), ((0, -1, 0), (0, 1, 5, 4)),
             ((0, 1, 0), (3, 7, 6, 2)), ((0, 0, -1), (0, 3, 2, 1)), ((0, 0, 1), (4, 5, 6, 7))]
    surf = []
    for (di, dj, dk), q in faces:
        open_face = ~pad[ci + 1 + di, cj + 1 + dj, ck + 1 + dk]
        quad = hexes[open_face][:, q]
        surf += [quad[:, [0, 1, 2]], quad[:, [0, 2, 3]]]
    gi, gj, gk = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1), np.arange(nz + 1), indexing="ij")
    nodes = lo + h * np.stack([gi, gj, gk], axis=-1).reshape(-1, 3)
    nodes, hexes, surf_tris = _compact(nodes, hexes, np.vstack(surf))
    return Mesh(nodes, hexes, surf_tris, "C3D8I")


def _generate(brep: str, size: float, min_size: float, algo3d: int, curvature: float):
    gmsh.model.add("part")
    try:
        gmsh.model.occ.importShapes(brep)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min_size)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curvature)
        gmsh.option.setNumber("Mesh.Algorithm", 6)      # frontal-delaunay surfaces
        gmsh.option.setNumber("Mesh.Algorithm3D", algo3d)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        gmsh.option.setNumber("Mesh.ElementOrder", 2)
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)  # straight edges: no inverted tets
        gmsh.model.mesh.generate(3)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        if len(tags) == 0:
            raise RuntimeError("gmsh produced no mesh")
        coords = coords.reshape(-1, 3)
        idx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        idx[tags.astype(np.int64)] = np.arange(len(tags))
        _, tet_nodes = gmsh.model.mesh.getElementsByType(11)   # 10-node tet
        tets = idx[tet_nodes.astype(np.int64)].reshape(-1, 10)
        _, tri_nodes = gmsh.model.mesh.getElementsByType(9)    # 6-node triangle
        tris = idx[tri_nodes.astype(np.int64)].reshape(-1, 6)[:, :3]
    finally:
        gmsh.model.remove()
    if len(tets) == 0:
        raise RuntimeError("gmsh produced no volume elements")
    return coords, tets, tris


def _surface_mesh(brep: str, size: float, min_size: float, curvature: float):
    """Triangles on the solid's faces only."""
    gmsh.model.add("skin")
    try:
        gmsh.model.occ.importShapes(brep)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min_size)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curvature)
        gmsh.option.setNumber("Mesh.Algorithm", 6)
        gmsh.option.setNumber("Mesh.ElementOrder", 1)
        gmsh.model.mesh.generate(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        idx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        idx[tags.astype(np.int64)] = np.arange(len(tags))
        _, tri_nodes = gmsh.model.mesh.getElementsByType(2)
        return coords.reshape(-1, 3), idx[tri_nodes.astype(np.int64)].reshape(-1, 3)
    finally:
        gmsh.model.remove()


def clean_surface(xyz: np.ndarray, tris: np.ndarray, weld: float = 1e-3):
    """Remove what CAD slivers leave in a surface mesh: triangles folded onto each other.

    Faces a fraction of a micron wide mesh into pairs of triangles on the same
    three points. Such a fold encloses nothing; taking both away leaves the
    surface closed. Returns the triangles, or None if the surface is still not
    a closed skin (every edge shared by exactly two triangles).
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    n = len(xyz)
    pairs = cKDTree(xyz).query_pairs(weld, output_type="ndarray")
    if len(pairs):
        _, lab = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)),
                                      directed=False)
        first = np.full(lab.max() + 1, n, dtype=np.int64)
        np.minimum.at(first, lab, np.arange(n))
        tris = first[lab][tris]
    tris = tris[(tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])]
    while True:
        _, inv, cnt = np.unique(np.sort(tris, axis=1), axis=0, return_inverse=True, return_counts=True)
        dup = cnt[inv.ravel()] > 1
        if not dup.any():
            break
        tris = tris[~dup]
    edges = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    _, count = np.unique(edges, axis=0, return_counts=True)
    return tris if len(tris) and (count == 2).all() else None


def _fill(xyz: np.ndarray, tris: np.ndarray, size: float, min_size: float, algo3d: int):
    """Tetrahedra inside a closed triangle skin (outer skin plus any cavities)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    used = np.unique(tris)
    remap = np.full(len(xyz), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    xyz, tris = xyz[used], remap[tris]
    n = len(xyz)
    r, c = np.r_[tris[:, 0], tris[:, 1]], np.r_[tris[:, 1], tris[:, 2]]
    _, lab = connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)), directed=False)
    skin_of = lab[tris[:, 0]]
    gmsh.model.add("fill")
    try:
        loops, extent = [], []
        for comp in np.unique(skin_of):
            surf = gmsh.model.addDiscreteEntity(2)
            mine = tris[skin_of == comp]
            nodes = np.unique(mine)
            gmsh.model.mesh.addNodes(2, surf, (nodes + 1).tolist(), xyz[nodes].ravel().tolist())
            gmsh.model.mesh.addElementsByType(surf, 2, [], (mine + 1).ravel().tolist())
            loops.append(gmsh.model.geo.addSurfaceLoop([surf]))
            extent.append(float(np.ptp(xyz[nodes], axis=0).sum()))
        order = np.argsort(extent)[::-1]              # the biggest skin is the outside
        gmsh.model.geo.addVolume([loops[i] for i in order])
        gmsh.model.geo.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeMin", min_size)
        gmsh.option.setNumber("Mesh.Algorithm3D", algo3d)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        coords = coords.reshape(-1, 3)
        idx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
        idx[tags.astype(np.int64)] = np.arange(len(tags))
        _, tet_nodes = gmsh.model.mesh.getElementsByType(11)
        tets = idx[tet_nodes.astype(np.int64)].reshape(-1, 10)
        _, tri_nodes = gmsh.model.mesh.getElementsByType(9)
        skin = idx[tri_nodes.astype(np.int64)].reshape(-1, 6)[:, :3]
    finally:
        gmsh.model.remove()
    if len(tets) == 0:
        raise RuntimeError("gmsh produced no volume elements")
    return coords, tets, skin


def _meshfix(xyz: np.ndarray, tris: np.ndarray):
    """The skin made watertight by MeshFix (removes self-intersections, fills the gaps)."""
    try:
        import pymeshfix
    except ImportError:
        return xyz, None
    try:
        fix = pymeshfix.MeshFix(xyz, tris.astype(np.int32))
        fix.repair(joincomp=False, remove_smallest_components=False)
        pts = np.asarray(fix.points if hasattr(fix, "points") else fix.v, dtype=float)
        skin = np.asarray(fix.faces if hasattr(fix, "faces") else fix.f, dtype=np.int64)
    except Exception:
        return xyz, None
    return pts, clean_surface(pts, skin)


def _start_gmsh(threads: int) -> None:
    # gmsh keeps broken state after a failed attempt, so restart it every time
    if gmsh.isInitialized():
        gmsh.finalize()
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", threads or os.cpu_count() or 1)


def mesh_repaired(brep: str, size: float, threads: int = 0, go=lambda: True):
    """Mesh a solid whose CAD faces overlap: skin first, clean it, then fill.

    Tried at finer and finer settings, because a coarse skin over thin
    features can cut through itself. The first two are as coarse as an
    ordinary part's mesh: a fine skin makes a part several times bigger than
    its neighbours for no gain. `go` says whether to make each attempt: true
    to make it, None if it crashed the mesher before, false if it was made
    before and did not.
    """
    err = None
    for sz, mn, curv in ((size, size / 3, 4), (size, size / 2, 3), (size, size / 5, 6), (size, size / 5, 12),
                         (size * 0.75, size / 8, 8), (size * 0.75, size / 10, 16)):
        if go() is None:              # the skin itself crashed the mesher last time
            continue
        # a skin made before is made again: one of its fills crashed, the rest are still untried
        _start_gmsh(threads)
        try:
            xyz, tris = _surface_mesh(brep, sz, mn, curv)
        except Exception as e:
            err = e
            continue
        finally:
            gmsh.finalize()
        # first the gentle repair (folds only), then a full one that also cuts
        # out places where the skin passes through itself and patches the holes
        skins = [(xyz, clean_surface(xyz, tris)), _meshfix(xyz, tris)]
        for pts, skin in skins:
            if skin is None:
                err = err or RuntimeError("the surface does not close")
                continue
            for algo3d in (10, 1):
                if not go():
                    continue
                _start_gmsh(threads)
                try:
                    return _fill(pts, skin, sz, mn, algo3d)
                except Exception as e:
                    err = e
                finally:
                    gmsh.finalize()
    raise RuntimeError(f"meshing failed: {err}")


def _mesh_file(brep: str, size: float, min_size: float, threads: int, go=lambda: True):
    # HXT is fast but gives up when the surface mesh self-intersects, which
    # happens when thin features are meshed coarsely: retry finer.
    for algo3d, sz, mn, curv in ((10, size, min_size, 4), (10, size, size / 5, 6),
                                 (1, size, size / 5, 6), (1, size * 0.75, size / 8, 8)):
        if not go():
            continue
        _start_gmsh(threads)
        try:
            return _generate(brep, sz, mn, algo3d, curv)
        except Exception:   # gmsh raises bare Exception
            pass
        finally:
            gmsh.finalize()
    # usually sliver faces in the CAD: repair the skin instead of the solid
    return mesh_repaired(brep, size, threads, go)


def mesh_shape(shape: TopoDS_Shape, size: float = 4.0, min_size: float | None = None,
               threads: int = 0) -> Mesh:
    """Mesh one solid with second-order tets. `size` is the target edge length in mm.

    The mesher runs in a process of its own: on bad geometry gmsh can crash
    outright, and that must cost one attempt, not the whole analysis.
    """
    min_size = min_size if min_size is not None else size / 3.0
    tmp = tempfile.mkdtemp()
    brep, out, mark = (os.path.join(tmp, n) for n in ("in.brep", "out.npz", "attempt"))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                      env.get("PYTHONPATH")]))
    try:
        BRepTools.Write_s(shape, brep)
        done = 0                      # attempts already made, the last of which crashed
        for _ in range(30):
            code = subprocess.run([sys.executable, "-m", "tfea.mesh", brep, out, mark, repr(size), repr(min_size),
                                   str(threads), str(done)], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode
            if code == 0:
                d = np.load(out)
                coords, tets, tris = d["coords"], d["tets"], d["tris"]
                break
            if code == 3:
                raise RuntimeError("meshing failed")
            with open(mark) as f:     # crashed: carry on after the attempt that did it
                done = int(f.read())
        else:
            raise RuntimeError("meshing failed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    tets = _drop_slivers(coords, tets)
    return Mesh(*_compact(coords, tets, tris))


if __name__ == "__main__":
    _brep, _out, _mark, _size, _min, _threads, _done = sys.argv[1:8]
    _n = 0

    def _go() -> bool:
        global _n
        _n += 1
        if _n <= int(_done):
            return None if _n == int(_done) else False
        with open(_mark, "w") as _f:
            _f.write(str(_n))
        return True

    try:
        _c, _t, _s = _mesh_file(_brep, float(_size), float(_min), int(_threads), _go)
    except RuntimeError:
        sys.exit(3)
    np.savez(_out, coords=_c, tets=_t, tris=_s)
