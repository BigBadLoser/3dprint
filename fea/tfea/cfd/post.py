"""Numbers to compare two ducts by, from a solved flow field.

A result is the mesh (mm), cell velocity (m/s), cell pressure (Pa) and the
face fluxes phi (m^3/s, positive from owner to neighbour and out of the
domain on the boundary). Cells are told apart (duct, the air past each
outlet, open air) by looking their centres up in the voxel domain, so the
same metrics work on any mesh of that domain.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from scipy import ndimage
from scipy.spatial import cKDTree

from .domain import Domain
from .fans import LPM, RHO_AIR
from .mesh import PolyMesh


@dataclass
class Result:
    mesh: PolyMesh       # mm
    U: np.ndarray        # (n_cells, 3) m/s
    p: np.ndarray        # (n_cells,) Pa (static, gauge)
    phi: np.ndarray      # (n_faces,) m^3/s
    U_b: dict            # patch -> (n_faces, 3) boundary velocity
    p_b: dict            # patch -> (n_faces,) boundary pressure, Pa
    dye: np.ndarray | None = None   # (n_cells,) share of each cell's air that came from the fans


def cell_labels(dom: Domain, centres: np.ndarray) -> np.ndarray:
    """Domain label (1 open air, 2 duct, 3+k past outlet k, 0 solid) at each cell centre."""
    g = dom.grid
    ijk = np.clip(g.index(centres), 0, np.array(g.shape) - 1)
    return dom.label[tuple(ijk.T)]


def _patch(mesh: PolyMesh, name: str) -> slice:
    for n, start, cnt in mesh.patches:
        if n == name:
            return slice(start, start + cnt)
    raise KeyError(name)


def inlet_stats(res: Result) -> list[dict]:
    """Flow and pressure at each fan: what the fan works against."""
    S, _ = res.mesh.face_geometry()
    out = []
    for name, start, cnt in res.mesh.patches:
        if not name.startswith("inlet"):
            continue
        sl = slice(start, start + cnt)
        a = np.linalg.norm(S[sl], axis=1) * 1e-6          # m^2
        q = -float(res.phi[sl].sum())
        ps = float((res.p_b[name] * a).sum() / a.sum())
        u2 = (np.asarray(res.U_b[name]) ** 2).sum(axis=-1) if np.ndim(res.U_b[name]) > 1 else 0.0
        pt = float(((res.p_b[name] + 0.5 * RHO_AIR * u2) * a).sum() / a.sum())
        out.append({"patch": name, "flow_m3s": q, "flow_lpm": q / LPM, "p_static_pa": ps, "p_total_pa": pt,
                    "area_mm2": float(a.sum() * 1e6)})
    return out


def outlet_flows(res: Result, dom: Domain) -> dict:
    """Air leaving the duct through each outlet, and how much of it is backflow.

    Counted on the mesh faces between duct cells and cells past outlet k; a
    face between the duct and other air goes to the nearest outlet.
    """
    mesh = res.mesh
    _, C = mesh.cell_geometry()
    lab = cell_labels(dom, C)
    ni = len(mesh.neighbour)
    lo, ln = lab[mesh.owner[:ni]], lab[mesh.neighbour]
    phi = res.phi[:ni]
    duct_o, duct_n = lo == 2, ln == 2
    cross = duct_o ^ duct_n
    other = np.where(duct_o, ln, lo)[cross]
    out_flux = np.where(duct_o, phi, -phi)[cross]           # positive: leaving the duct
    _, Fc = mesh.face_geometry()
    fc = Fc[:ni][cross]
    k = other - 3
    if dom.outlets:
        near = cKDTree(np.array([o.centre for o in dom.outlets])).query(fc)[1]
        k = np.where((k >= 0) & (k < len(dom.outlets)), k, near)
    # backflow per cell past the outlet, so a face where the stream merely
    # wraps round a voxel corner does not count as air turning back
    cell = np.where(duct_o, mesh.neighbour, mesh.owner[:ni])[cross]
    flows = []
    for i, o in enumerate(dom.outlets):
        sel = k == i
        f = out_flux[sel]
        uc, inv = np.unique(cell[sel], return_inverse=True)
        net = np.zeros(len(uc))
        np.add.at(net, inv, f)
        flows.append({"outlet": i, "side": o.side, "area_mm2": o.area, "flow_m3s": float(f.sum()),
                      "flow_lpm": float(f.sum() / LPM),
                      "backflow": float(-net[net < 0].sum() / max(net[net > 0].sum(), 1e-30)),
                      "mean_speed": float(f.sum() / max(o.area * 1e-6, 1e-30))})
    total = sum(f["flow_m3s"] for f in flows)
    for f in flows:
        f["share"] = f["flow_m3s"] / total if total else 0.0
    sides = {}
    for f in flows:
        sides[f["side"]] = sides.get(f["side"], 0.0) + f["share"]
    lr = (sides.get("left", 0.0), sides.get("right", 0.0))
    return {"outlets": flows, "total_m3s": total, "by_side": sides,
            "left_right_balance": (lr[0] - lr[1]) / (lr[0] + lr[1]) if sum(lr) else None}


def sample_plane(res: Result, z: float, centre, radius: float, step: float = 0.5) -> dict:
    """Velocity on a horizontal disc (frame mm) by nearest cell: a map for the UI and its statistics."""
    _, C = res.mesh.cell_geometry()
    tree = cKDTree(C)
    xs = np.arange(-radius, radius + 1e-9, step)
    X, Y = np.meshgrid(xs, xs, indexing="ij")
    pts = np.column_stack([X.ravel() + centre[0], Y.ravel() + centre[1], np.full(X.size, z)])
    dist, idx = tree.query(pts)
    inside = (X.ravel() ** 2 + Y.ravel() ** 2 <= radius ** 2)
    # a sample far from any cell centre is inside a solid
    h = np.cbrt(np.median(np.abs(res.mesh.cell_geometry()[0])))
    fluid = inside & (dist <= h)
    U = np.where(fluid[:, None], res.U[idx], np.nan)
    speed = np.linalg.norm(U, axis=1)
    return {"x": xs + centre[0], "y": xs + centre[1], "speed": speed.reshape(X.shape),
            "down": (-U[:, 2]).reshape(X.shape), "fluid": fluid.reshape(X.shape)}


def nozzle_zone(res: Result, dom: Domain, heights=(1.0, 3.0), r_in: float = 2.0, r_out: float = 10.0,
                sectors: int = 8) -> list[dict]:
    """Air speed around the nozzle on planes `heights` mm above the bed.

    Mean speed in a ring r_in..r_out around the nozzle axis, and how even it
    is around the nozzle: the weakest of `sectors` directions over the
    strongest (1 = the same from every side, what overhangs in all
    directions want).
    """
    out = []
    for hgt in heights:
        s = sample_plane(res, dom.bed_z + hgt, dom.nozzle, r_out, step=0.25)
        X, Y = np.meshgrid(s["x"] - dom.nozzle[0], s["y"] - dom.nozzle[1], indexing="ij")
        r = np.hypot(X, Y)
        ring = s["fluid"] & (r >= r_in) & (r <= r_out)
        sp = s["speed"]
        ang = (np.arctan2(Y, X) % (2 * np.pi)) / (2 * np.pi) * sectors
        sec = np.array([np.nanmean(sp[ring & (ang.astype(int) == i)]) if (ring & (ang.astype(int) == i)).any()
                        else 0.0 for i in range(sectors)])
        out.append({"height_mm": hgt, "mean_speed": float(np.nanmean(sp[ring])) if ring.any() else 0.0,
                    "max_speed": float(np.nanmax(sp[ring])) if ring.any() else 0.0,
                    "mean_down": float(np.nanmean(s["down"][ring])) if ring.any() else 0.0,
                    "sector_speeds": sec.round(3).tolist(),
                    "evenness": float(sec.min() / sec.max()) if sec.max() > 0 else 0.0})
    return out


def heater_exposure(res: Result, dom: Domain, shell: float = 1.5, height: float = 15.0) -> dict:
    """Air speed in a shell `shell` mm thick around the hotend's lowest `height` mm (heater block, nozzle).

    Air there cools the heater instead of the print. Compared with the speed
    at the print it says how much of the jet is wasted on the hotend.
    """
    g = dom.grid
    if not dom.hot.any():
        return {"mean_speed": None, "p95_speed": None, "cells": 0}
    d = ndimage.distance_transform_edt(~dom.hot, sampling=g.h)
    _, C = res.mesh.cell_geometry()
    ijk = np.clip(g.index(C), 0, np.array(g.shape) - 1)
    near = (d[tuple(ijk.T)] <= shell) & (C[:, 2] <= dom.nozzle[2] + height) & (cell_labels(dom, C) > 0)
    sp = np.linalg.norm(res.U[near], axis=1)
    if not len(sp):
        return {"mean_speed": 0.0, "p95_speed": 0.0, "cells": 0}
    return {"mean_speed": float(sp.mean()), "p95_speed": float(np.percentile(sp, 95)), "cells": int(near.sum())}


def dead_zones(res: Result, dom: Domain, fraction: float = 0.1) -> dict:
    """Duct volume where air barely moves: slower than `fraction` of the mean outlet speed."""
    vol, C = res.mesh.cell_geometry()
    duct = cell_labels(dom, C) == 2
    if not duct.any():
        return {"dead_fraction": None}
    out = outlet_flows(res, dom)
    area = sum(o.area for o in dom.outlets) * 1e-6
    u_ref = out["total_m3s"] / area if area else 1.0
    sp = np.linalg.norm(res.U[duct], axis=1)
    dead = sp < fraction * u_ref
    return {"dead_fraction": float(vol[duct][dead].sum() / vol[duct].sum()), "u_ref": float(u_ref),
            "dead_centre": C[duct][dead].mean(0).round(2).tolist() if dead.any() else None}


def fan_air(res: Result, dom: Domain, radius: float = 10.0, height: float = 4.0) -> dict | None:
    """Where the fans' air goes, from the dye carried with it (no duct or outlet has to be recognised).

    The print zone is the air within `radius` of the nozzle axis, from the
    bed up to `height`. `to_print` is the fans' air entering that zone as a
    share of what the fans deliver; `strength` is how much of the air in
    the zone is fan air (the rest is room air the jets dragged along);
    `to_heater` is the same share in the shell round the heater block.
    """
    if res.dye is None:
        return None
    mesh = res.mesh
    vol, C = mesh.cell_geometry()
    r = np.hypot(C[:, 0] - dom.nozzle[0], C[:, 1] - dom.nozzle[1])
    zone = (r <= radius) & (C[:, 2] <= dom.bed_z + height)
    ni = len(mesh.neighbour)
    o, nb = mesh.owner[:ni], mesh.neighbour
    phi = res.phi[:ni]
    into = np.where(zone[nb] & ~zone[o], phi, 0.0) + np.where(zone[o] & ~zone[nb], -phi, 0.0)
    upwind = np.where(phi >= 0, res.dye[o], res.dye[nb])
    entering = into > 0
    q_dye = float((into[entering] * upwind[entering]).sum())
    q_all = float(into[entering].sum())
    q_fans = -sum(float(res.phi[_patch(mesh, n)].sum()) for n, _, c in mesh.patches if n.startswith("inlet") and c)
    out = {"to_print": q_dye / q_fans if q_fans > 0 else None, "to_print_lpm": q_dye / LPM,
           "entering_lpm": q_all / LPM,
           "strength": float((res.dye[zone] * vol[zone]).sum() / vol[zone].sum()) if zone.any() else None,
           "radius_mm": radius, "height_mm": height, "to_heater": None}
    if dom.hot.any():
        g = dom.grid
        d = ndimage.distance_transform_edt(~dom.hot, sampling=g.h)
        ijk = np.clip(g.index(C), 0, np.array(g.shape) - 1)
        near = (d[tuple(ijk.T)] <= 1.5) & (C[:, 2] <= dom.nozzle[2] + 15.0) & (C[:, 2] > dom.bed_z + height)
        if near.any():
            out["to_heater"] = float((res.dye[near] * vol[near]).sum() / vol[near].sum())
    return out


def streamlines(res: Result, per_fan: int = 60, step: float = 0.3, steps: int = 1500, keep: int = 3) -> list[dict]:
    """Paths the fans' air takes, for drawing: lines from points spread over each fan's outlet.

    Each line follows the velocity (taken between the four nearest cell
    centres) in steps of `step` mm at most, for `steps` steps or until it
    leaves the air or stalls. Returns {"fan", "points" (n,3) mm, "speed" (n,) m/s}
    per line, every `keep`-th step.
    """
    mesh = res.mesh
    vol, C = mesh.cell_geometry()
    size = np.cbrt(np.abs(vol))
    tree = cKDTree(C)
    S, Fc = mesh.face_geometry()
    seeds, fan = [], []
    for name, start, cnt in mesh.patches:
        if not name.startswith("inlet") or not cnt:
            continue
        pick = start + np.unique(np.linspace(0, cnt - 1, min(per_fan, cnt)).round().astype(int))
        n = S[pick] / np.linalg.norm(S[pick], axis=1)[:, None]
        seeds.append(Fc[pick] - n * step)           # the boundary's normals point out of the air
        fan += [int(name[5:])] * len(pick)
    if not seeds:
        return []
    x = np.vstack(seeds)

    def vel(pts):
        d, i = tree.query(pts, k=4)
        w = 1.0 / np.maximum(d, 1e-6) ** 2
        u = (res.U[i] * w[..., None]).sum(1) / w.sum(1)[:, None]
        return u, d[:, 0] <= 0.9 * size[i[:, 0]], i[:, 0]

    u, ok, cell = vel(x)
    u_ref = float(np.linalg.norm(u, axis=1).mean()) or 1.0
    alive = ok.copy()
    slips = np.zeros(len(x), dtype=int)
    path = [[x[j].copy()] for j in range(len(x))]
    sp = [[float(np.linalg.norm(u[j]))] for j in range(len(x))]
    for it in range(steps):
        idx = np.flatnonzero(alive)
        if not len(idx):
            break
        u1 = u[idx]
        s1 = np.linalg.norm(u1, axis=1)
        go = s1 > 0.01 * u_ref
        # no further than half a cell at a time, so thin channels are followed
        ds = np.minimum(step, 0.5 * size[cell[idx]])[:, None]
        mid = x[idx] + 0.5 * ds * u1 / np.maximum(s1, 1e-12)[:, None]
        u2, _, _ = vel(mid)
        s2 = np.linalg.norm(u2, axis=1)
        new = x[idx] + ds * u2 / np.maximum(s2, 1e-12)[:, None]
        u3, ok3, c3 = vel(new)
        # a step that ends in a wall (the line grazes it) goes on from the nearest cell instead
        new[~ok3] = C[c3[~ok3]]
        u3[~ok3] = res.U[c3[~ok3]]
        slips[idx[~ok3]] += 1
        go &= (s2 > 0.01 * u_ref) & (slips[idx] < 40)
        x[idx[go]] = new[go]
        u[idx[go]] = u3[go]
        cell[idx[go]] = c3[go]
        alive[idx[~go]] = False
        if it % keep == keep - 1:
            for j, k in zip(idx[go], np.flatnonzero(go)):
                path[j].append(new[k])
                sp[j].append(float(np.linalg.norm(u3[k])))
    return [{"fan": f, "points": np.array(q), "speed": np.array(v)} for f, q, v in zip(fan, path, sp) if len(q) > 3]


def summary(res: Result, dom: Domain) -> dict:
    inl = inlet_stats(res)
    return {"inlets": inl, "outlets": outlet_flows(res, dom), "nozzle": nozzle_zone(res, dom),
            "heater": heater_exposure(res, dom), "duct": dead_zones(res, dom), "fan_air": fan_air(res, dom)}


def gci(f_fine: float, f_mid: float, f_coarse: float, r: float, fs: float = 1.25) -> dict:
    """Roache's grid convergence index from three meshes refined by ratio r.

    Returns the observed order, the extrapolated value and the fine mesh's
    error band (fraction). An order far from the scheme's (about 2) means
    the meshes are not yet in the asymptotic range.
    """
    e21, e32 = f_mid - f_fine, f_coarse - f_mid
    if e21 == 0 or e32 == 0 or e32 / e21 <= 0:
        return {"order": None, "extrapolated": None, "gci_fine": None, "monotone": False}
    order = float(np.log(e32 / e21) / np.log(r))
    ext = f_fine + (f_fine - f_mid) / (r ** order - 1)
    return {"order": order, "extrapolated": float(ext),
            "gci_fine": float(fs * abs(e21 / f_fine) / (r ** order - 1)), "monotone": True}


def potential_flow(mesh: PolyMesh, inlet_flows: dict[str, float], open_patches=("open",)) -> Result:
    """Inviscid, irrotational flow through the mesh: a seconds-long preview, not a CFD result.

    Solves div(grad phi) = 0 with the fan flow entering at the inlets and
    phi = 0 on the open boundary. It splits the flow between outlets by
    their size and position only (no jets, no losses), which makes it a
    check of the setup and of the post-processing, not of the duct.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import cg
    vol, C = mesh.cell_geometry()
    S, Fc = mesh.face_geometry()
    n, ni = mesh.n_cells, len(mesh.neighbour)
    o, nb = mesh.owner[:ni], mesh.neighbour
    a = np.linalg.norm(S[:ni], axis=1) / np.linalg.norm(C[nb] - C[o], axis=1) * 1e-3   # m
    rows = np.concatenate([o, nb, o, nb])
    cols = np.concatenate([o, nb, nb, o])
    vals = np.concatenate([a, a, -a, -a])
    diag_extra = np.zeros(n)
    b = np.zeros(n)
    flux = np.zeros(len(mesh.owner))
    for name, start, cnt in mesh.patches:
        sl = slice(start, start + cnt)
        if name in inlet_flows:
            A = np.linalg.norm(S[sl], axis=1)
            q = -inlet_flows[name] * A / A.sum()                  # into the domain
            flux[sl] = q
            np.add.at(b, mesh.owner[sl], -q)
        elif name in open_patches:
            d = np.linalg.norm(Fc[sl] - C[mesh.owner[sl]], axis=1)
            ab = np.linalg.norm(S[sl], axis=1) / d * 1e-3
            np.add.at(diag_extra, mesh.owner[sl], ab)
    M = coo_matrix((np.concatenate([vals, diag_extra]), (np.concatenate([rows, np.arange(n)]),
                                                         np.concatenate([cols, np.arange(n)]))), shape=(n, n)).tocsr()
    # symmetric positive definite: conjugate gradients with a diagonal preconditioner
    d = M.diagonal()
    from scipy.sparse import diags
    pot, info = cg(M, b, rtol=1e-10, atol=0.0, maxiter=20000, M=diags(1.0 / d))
    if info:
        raise RuntimeError("potential flow did not converge")
    flux[:ni] = a * (pot[o] - pot[nb])
    for name, start, cnt in mesh.patches:
        if name in open_patches:
            sl = slice(start, start + cnt)
            d = np.linalg.norm(Fc[sl] - C[mesh.owner[sl]], axis=1)
            flux[sl] = np.linalg.norm(S[sl], axis=1) / d * 1e-3 * pot[mesh.owner[sl]]
    # cell velocity from face fluxes: U = sum(phi_f (x_f - x_c)) / V
    U = np.zeros((n, 3))
    np.add.at(U, mesh.owner, flux[:, None] * (Fc - C[mesh.owner]) * 1e-3)
    np.add.at(U, nb, -flux[:ni, None] * (Fc[:ni] - C[nb]) * 1e-3)
    U /= (vol * 1e-9)[:, None]
    U_b, p_b = {}, {}
    for name, start, cnt in mesh.patches:
        sl = slice(start, start + cnt)
        U_b[name] = U[mesh.owner[sl]]
        p_b[name] = np.zeros(cnt)
    return Result(mesh, U, np.zeros(n), flux, U_b, p_b)


def read_result(case: str, mesh: PolyMesh, time: str | None = None) -> Result:
    """The latest (or given) time of a solved OpenFOAM case, pressures in Pa."""
    import os
    from .foam import latest_time, read_field
    t = time or latest_time(case)
    if t is None:
        raise RuntimeError("the case has no solution yet")
    def field(name):
        # the mean over the last iterations where the run got that far, else the last iteration
        mean = os.path.join(case, t, name + "Mean")
        return read_field(mean if os.path.exists(mean) else os.path.join(case, t, name))
    U, p, phi = field("U"), field("p"), field("phi")
    n = mesh.n_cells
    flux = np.zeros(len(mesh.owner))
    flux[:len(mesh.neighbour)] = phi["internal"]
    U_b, p_b = {}, {}
    for name, start, cnt in mesh.patches:
        sl = slice(start, start + cnt)
        v = phi.get(name)
        flux[sl] = v if v is not None and np.size(v) == cnt else (v if v is not None else 0.0)
        ub = U.get(name)
        U_b[name] = np.broadcast_to(np.reshape(ub, (-1, 3)), (cnt, 3)) if ub is not None else U["internal"][mesh.owner[sl]]
        pb = p.get(name)
        p_b[name] = np.broadcast_to(np.ravel(pb), (cnt,)) * RHO_AIR if pb is not None else \
            np.ravel(p["internal"])[mesh.owner[sl]] * RHO_AIR
    Ui = np.broadcast_to(np.reshape(U["internal"], (-1, 3)), (n, 3))
    pi = np.broadcast_to(np.ravel(p["internal"]), (n,)) * RHO_AIR
    dye = None
    if os.path.exists(os.path.join(case, t, "fanAir")):
        dye = np.clip(np.broadcast_to(np.ravel(field("fanAir")["internal"]), (n,)), 0, 1)
    return Result(mesh, np.array(Ui), np.array(pi), flux, U_b, p_b, dye)
