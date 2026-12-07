"""The airflow job for one project: setup report, solves at fixed flows, operating point.

The duct is solved at a few fixed fan flows rather than with the fan curve as
a boundary condition. The pressure each flow needs gives the duct's curve, and
where it meets the fan curve is the operating point. The numbers shown there
are interpolated between the two nearest solved flows, so changing the fan type
or speed afterwards needs no new solve.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import time

import numpy as np

from ..params import cfd_key, cfd_params
from .domain import build_domain, up_frame
from .fans import FANS, LPM, fit_system, operating_point, scale_fan
from .setup import _no_nan, bodies_from_parts, fan_type, write_report

# Flows solved first, as fractions of each fan's free delivery; a third solve follows at the
# operating point these two predict.
FRACTIONS = (0.2, 0.5)
CELL_ITER_S = 5e-6              # core-seconds per cell and iteration (simpleFoam, k-omega SST, v2512: 3 to 6e-6 measured)
CELL_BYTES = 3000               # memory per cell, solver and post-processing together (measured 1.6 kB in the solver)
MAX_GRID = 40e6                 # voxels in the box the duct is looked for in
PLANE_HEIGHTS = (1.0, 3.0)      # mm above the bed: where the first layers are cooled
PLANE_R, PLANE_STEP = 20.0, 0.5


class Refused(ValueError):
    pass


def _to_frame_box(box, frame) -> tuple[np.ndarray, np.ndarray]:
    """An axis-aligned CAD box as the axis-aligned box around it in the frame."""
    lo, hi = np.asarray(box[0], float), np.asarray(box[1], float)
    c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) @ frame.T
    return c.min(0), c.max(0)


def _corners(dom) -> list:
    """The solved box's corners in CAD coordinates, for drawing it."""
    g = dom.grid
    lo, hi = g.lo, g.lo + np.array(g.shape) * g.h
    c = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    return (c @ dom.frame).round(2).tolist()


def _mem_available() -> float:
    try:
        with open("/proc/meminfo") as f:
            for ln in f:
                if ln.startswith("MemAvailable:"):
                    return float(ln.split()[1]) * 1024
    except OSError:
        pass
    return 8e9


def cores_for(cells: int) -> int:
    """Cores to solve on: the idle ones, and one per 40 000 cells at most (small meshes run best on one)."""
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    # this job itself (meshing, on one core) is part of the load
    busy = max(0, int(os.getloadavg()[0] + 0.5) - 1) if hasattr(os, "getloadavg") else 0
    return max(1, min(n - busy, cells // 40000))


def prepare(parts, roles, setup: dict, nozzle_cad, progress=lambda m: None):
    """The domain to solve and the setup report (CAD coordinates), in seconds.

    The duct is found in a generous box around the fans and the nozzle; unless
    a box is given, the solve then keeps only the duct, the nozzle and a margin
    of open air around them, which is most of what costs solver time saved.
    """
    p = cfd_params(setup)
    h = float(p["cfd_cell_mm"])
    frame = up_frame(setup.get("params", {}).get("up") or (0, 0, 1))
    bodies = bodies_from_parts(parts, roles, frame)
    if not bodies:
        raise Refused("no parts on the toolhead to blow air through")
    nozzle = frame @ np.asarray(nozzle_cad, float)
    seals = [_to_frame_box(s, frame) for s in p["cfd_seals"] or []]
    kw = dict(h=h, bed_gap=float(p["cfd_bed_gap"]), frame=frame, leak_r=float(p["cfd_leak_r"]), seals=seals)
    notes = []
    if p["cfd_box"]:
        box = _to_frame_box(p["cfd_box"], frame)
        size = box[1] - box[0]
    else:
        box = None
        v = np.vstack([b.verts for b in bodies])
        size = np.minimum(v.max(0), nozzle + 150) - np.maximum(v.min(0), nozzle - 150) + 30
    if np.prod(np.maximum(size, h) / h) > MAX_GRID:
        raise Refused(f"cells of {h:g} mm in a box of {' x '.join(f'{x:.0f}' for x in size)} mm are too many to "
                      "look for the duct in: use larger cells or a smaller box")
    progress("finding the duct and its outlets")
    found = build_domain(bodies, nozzle, box=box, **kw)
    dom = found
    if box is None and found.duct.any():
        # crop to the duct, the fans' outlets and the air under the nozzle
        g = found.grid
        m = found.duct.copy()
        for inl in found.inlets:
            m |= inl
        ij = np.argwhere(m)
        lo, hi = g.lo + ij.min(0) * g.h, g.lo + (ij.max(0) + 1) * g.h
        lo = np.minimum(lo, nozzle - [12, 12, 0]) - p["cfd_margin"]
        hi = np.maximum(hi, nozzle + [12, 12, 0]) + p["cfd_margin"]
        progress("cropping the air around the duct")
        dom = build_domain(bodies, nozzle, box=(lo, hi), **kw)
    # keep the solve to a size this machine does in about an hour
    cap = int(min(float(p["cfd_max_cells"]), _mem_available() * 0.6 / CELL_BYTES))
    cells = int(dom.fluid.sum())
    refused = None
    fitted = p["cfd_mesh"] != "blocks"
    if fitted:
        # the fitted mesh is fine only where the air runs: about a quarter of the 0.5 mm voxel count on the
        # toolheads tried (Xol: 407 000 against 1.6 million). The voxels here only find the duct.
        cells = int(0.25 * cells * (h / 0.5) ** 3)
    elif cells > cap and dom.duct.any():
        h2 = h * (cells / cap) ** (1 / 3)
        h2 = round(float(np.ceil(h2 / 0.05 - 1e-9) * 0.05), 3)
        if h2 > min(2 * h, 1.0):
            refused = (f"the airflow mesh would have {cells:,} cells of {h:g} mm, over the limit of {cap:,} "
                       f"(cfd_max_cells, or memory); to fit, the cells would have to be {h2:g} mm, too coarse for the "
                       "outlets. Narrow the box or the margin, or raise the limit if a longer run is acceptable.")
        else:
            progress(f"{cells:,} cells is over the limit of {cap:,}: coarsening to {h2:g} mm")
            g = dom.grid
            box2 = (g.lo, g.lo + np.array(g.shape) * g.h)
            dom2 = build_domain(bodies, nozzle, box=box2, **{**kw, "h": h2})
            notes.append(f"the mesh would have had {cells:,} cells of {h:g} mm (limit {cap:,}): solved with "
                         f"{h2:g} mm cells instead")
            if len(dom2.outlets) != len(dom.outlets):
                notes.append(f"at {h2:g} mm the duct has {len(dom2.outlets)} outlets, at {h:g} mm "
                             f"{len(dom.outlets)}: the coarser cells change the duct; check the outlets")
            dom = dom2
            cells = int(dom.fluid.sum())
    if dom is not found and len(dom.outlets) != len(found.outlets):
        notes.append(f"the cropped box has {len(dom.outlets)} outlets where the full search found "
                     f"{len(found.outlets)}: set the box by hand if the outlets look wrong")
    if not dom.duct.any():
        refused = refused or "no duct found: nothing to solve (see the notes)"
    types = fan_types_from_report({"fans": [{"type_auto": fan_type(q)} for q in dom.ports]}, p)
    iters = int(p["cfd_iterations"])
    cores = cores_for(cells)
    est = cells * iters * (len(FRACTIONS) + 1) * CELL_ITER_S / cores + (cells * 6e-4 if fitted else 0)   # + meshing
    from .foam import find_openfoam
    rc = find_openfoam()
    extra = {"key": cfd_key(setup), "solve_cells": cells, "solve_cell_mm": 0.25 if fitted else dom.grid.h,
             "mesh": "fitted" if fitted else "blocks", "box_corners": _corners(dom),
             "cell_limit": cap, "cores": cores, "estimate_s": round(est), "iterations": iters,
             "flows_fraction": list(FRACTIONS), "openfoam": rc is not None, "refused": refused,
             "found": {"duct_cm3": found.report()["duct_cm3"], "outlets": len(found.outlets)},
             "fan_types": {k: v["source"] for k, v in FANS.items()},
             "seals": p["cfd_seals"] or [],
             # the fitted mesh takes the whole blower outlet as inlet, whatever the duct found by shape covers
             "notes": [x for x in dom.notes if not (fitted and "not used as inlet" in x)] + notes, "created": time.time()}
    return dom, extra, types


def write_setup(d: str, parts, roles, setup: dict, nozzle_cad, progress=lambda m: None):
    """cfd/cfd.json for the project in `d`; returns the domain and the report."""
    dom, extra, types = prepare(parts, roles, setup, nozzle_cad, progress)
    rep = write_report(dom, os.path.join(d, "cfd", "cfd.json"), types, extra)
    return dom, rep


# ---------------------------------------------------------------- solving

def _decompose_dict(case: str, n: int) -> None:
    from .foam import _write
    _write(f"{case}/system/decomposeParDict", "dictionary", "decomposeParDict",
           f"numberOfSubdomains {n};\nmethod scotch;\n")


def _last_iteration(log: str) -> int | None:
    try:
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 8192))
            tail = f.read()
    except OSError:
        return None
    hits = re.findall(rb"^Time = (\d+)", tail, re.M)
    return int(hits[-1]) if hits else None


_WATCH = [None]        # the running job's Status.watch, so the UI can show the end of the OpenFOAM log


def _foam(case: str, cmd: str, log: str, tick=None) -> None:
    """Run one OpenFOAM command in the case, reporting its iteration now and then."""
    from .foam import find_openfoam
    rc = find_openfoam()
    if rc is None:
        raise RuntimeError("OpenFOAM is not installed")
    src = f"source {shlex.quote(rc)} >/dev/null 2>&1; " if rc else ""
    path = os.path.join(case, log)
    if _WATCH[0]:
        _WATCH[0](path)
    with open(path, "w") as f:
        pr = subprocess.Popen(["bash", "-c", f"{src}cd {shlex.quote(case)} && exec {cmd}"],
                              stdout=f, stderr=subprocess.STDOUT)
    try:
        while pr.poll() is None:
            time.sleep(1.0)
            if tick:
                tick(_last_iteration(path))
    finally:
        if pr.poll() is None:
            pr.terminate()
    if pr.returncode != 0:
        raise RuntimeError(f"{cmd.split()[0]} failed (see {path})")


def _converged(log: str) -> tuple[bool, dict]:
    """Whether SIMPLE met its residual targets, and the last initial residuals."""
    try:
        with open(log, "rb") as f:
            text = f.read()
    except OSError:
        return False, {}
    res = {}
    for field, val in re.findall(rb"Solving for (\w+), Initial residual = ([-+0-9.eE]+)", text[-200000:]):
        res[field.decode()] = float(val)
    return b"SIMPLE solution converged" in text, res


def _relax_targets(case: str) -> None:
    """Stop at residuals that leave the flow rates and pressures settled to well under 1 %.

    The case writer's targets are for validation runs; on a stair-stepped
    voxel duct the velocity residual stalls above them while the numbers
    no longer move.
    """
    path = f"{case}/system/fvSolution"
    with open(path) as f:
        text = f.read()
    text = re.sub(r"residualControl \{[^}]*\}", 'residualControl { p 1e-3; U 1e-4; "(k|omega)" 1e-4; }', text)
    with open(path, "w") as f:
        f.write(text)


def _settled(case: str, tol: float = 0.01) -> bool:
    """Whether the fan's pressure stopped moving over the last fifth of the iterations."""
    for name in sorted(glob.glob(f"{case}/postProcessing/pressure_inlet*/0/surfaceFieldValue.dat")):
        try:
            v = np.loadtxt(name, comments="#", ndmin=2)[:, 1]
        except (OSError, ValueError, IndexError):
            return False
        if len(v) < 5:
            return False
        ref = v[int(len(v) * 0.8)]
        if abs(v[-1] - ref) > tol * max(abs(v[-1]), 1e-9):
            return False
    return True


def _plane_json(s: dict, nozzle) -> dict:
    sp = np.where(s["fluid"], s["speed"], np.nan)
    return {"x0": round(float(s["x"][0] - nozzle[0]), 3), "y0": round(float(s["y"][0] - nozzle[1]), 3),
            "step": PLANE_STEP, "nx": len(s["x"]), "ny": len(s["y"]),
            # row i is x = x0 + i step, column j is y = y0 + j step; null: solid or outside the disc
            "speed": [[None if v != v else round(float(v), 2) for v in row] for row in sp]}


def _fitted_mesh(case: str, dom, parts, roles, progress):
    """Cells fitted to the parts' surfaces by snappyHexMesh, fine only where the cooling air runs."""
    from .foam import read_polymesh, write_case, write_snappy_case
    from .setup import bodies_from_parts
    progress("meshing: cells fitted to the surfaces")
    names = write_snappy_case(case, dom, bodies_from_parts(parts, roles, dom.frame))
    # the meshers want a controlDict and schemes; any flow will do
    write_case(case, names, {n: {"flow": 0.0} for n in names if n.startswith("inlet")}, iterations=1)
    _foam(case, "blockMesh", "log.blockMesh")
    progress("meshing: snappyHexMesh refining and snapping (a few minutes; its output is under Console output)")
    _foam(case, "snappyHexMesh -overwrite", "log.snappyHexMesh")
    shutil.rmtree(case + "/0", ignore_errors=True)
    progress("meshing: reading the mesh back")
    mesh = read_polymesh(case)
    progress(f"meshed {mesh.n_cells:,} cells")
    return mesh


def solve(d: str, parts, roles, setup: dict, nozzle_cad, progress=lambda m: None) -> dict:
    """The whole run: setup report, a solve per fixed flow, the metrics of each saved in cfd/solved.json."""
    from . import post
    from .foam import find_openfoam, write_case, write_polymesh
    from .mesh import voxel_polymesh
    t0 = time.time()
    out = os.path.join(d, "cfd")
    _WATCH[0] = getattr(progress, "watch", None)
    dom, rep = write_setup(d, parts, roles, setup, nozzle_cad, progress)
    if find_openfoam() is None:
        raise RuntimeError("OpenFOAM is not installed, so the flow cannot be solved. The setup report (fans, "
                           "outlets, warnings) is ready; install OpenFOAM (openfoam.com, v2312 or later) to solve.")
    if rep["refused"]:
        raise Refused(rep["refused"])
    p = cfd_params(setup)
    shutil.rmtree(out + "/mesh", ignore_errors=True)
    if p["cfd_mesh"] == "blocks":
        progress(f"meshing {rep['solve_cells']:,} cells")
        mesh = voxel_polymesh(dom)
        write_polymesh(mesh, out + "/mesh")
    else:
        mesh = _fitted_mesh(out + "/mesh", dom, parts, roles, progress)
    names = [n for n, _, c in mesh.patches if c]
    inlets = sorted((n for n in names if n.startswith("inlet")), key=lambda n: int(n[5:]))
    if not inlets:
        raise Refused("no fan blows into the solved air: nothing to solve")
    types = [f["type"] for f in rep["fans"]]
    free = {n: float(FANS[types[int(n[5:])]]["curve"][:, 0].max()) for n in inlets}
    ports = [dom.ports[int(n[5:])] for n in inlets]
    d_h = float(np.mean([2 * q.width * q.height / (q.width + q.height) for q in ports])) * 1e-3
    cores = cores_for(mesh.n_cells)
    iters = int(p["cfd_iterations"])
    points, streams = [], [None]

    def solve_at(frac: float) -> None:
        j = len(points)
        case = f"{out}/case{j}"
        shutil.rmtree(case, ignore_errors=True)
        os.makedirs(case + "/constant")
        os.symlink("../../mesh/constant/polyMesh", case + "/constant/polyMesh")
        flows = {n: frac * free[n] for n in inlets}
        write_case(case, names, {n: {"flow": q} for n, q in flows.items()}, turbulent=bool(p["cfd_turbulent"]),
                   iterations=iters, d_h=d_h)
        _relax_targets(case)
        label = f"flow {j + 1} of {len(FRACTIONS) + 1} ({sum(flows.values()) / LPM:.1f} L/min)"
        shown = [-iters]

        def tick(it):
            # every 5 % of the way, so the status log stays readable
            if (it or 0) - shown[0] >= max(1, iters // 20):
                shown[0] = it or 0
                progress(f"solving {label}: iteration {it or 0} of {iters}{f' on {cores} cores' if cores > 1 else ''}")
        tick(0)
        if cores > 1:
            _decompose_dict(case, cores)
            _foam(case, "decomposePar -force", "log.decomposePar")
            _foam(case, f"mpirun --allow-run-as-root --oversubscribe -np {cores} simpleFoam -parallel",
                  "log.simpleFoam", tick)
            _foam(case, "reconstructPar -latestTime", "log.reconstructPar")
            for pdir in os.listdir(case):
                if pdir.startswith("processor"):
                    shutil.rmtree(os.path.join(case, pdir), ignore_errors=True)
        else:
            _foam(case, "simpleFoam", "log.simpleFoam", tick)
        progress(f"reading {label}")
        res = post.read_result(case, mesh)
        summ = post.summary(res, dom)
        converged, resid = _converged(case + "/log.simpleFoam")
        planes = [_plane_json(post.sample_plane(res, dom.bed_z + hgt, dom.nozzle, PLANE_R, PLANE_STEP), dom.nozzle)
                  for hgt in PLANE_HEIGHTS]
        if summ["duct"].get("dead_centre") is not None:
            summ["duct"]["dead_centre"] = (np.array(summ["duct"]["dead_centre"]) @ dom.frame).round(2).tolist()
        q_in = sum(flows.values())
        # the air's paths at this flow, in CAD coordinates; the last solve (the operating point) is the one kept
        lines = post.streamlines(res)
        streams[0] = {"fraction": frac, "flow_lpm": q_in / LPM,
                      "max_speed": max((float(ln["speed"].max()) for ln in lines), default=0.0),
                      "lines": [{"fan": ln["fan"], "points": (ln["points"] @ dom.frame).round(2).tolist(),
                                 "speed": ln["speed"].round(2).tolist()} for ln in lines]}
        points.append({"fraction": frac, "flows": flows, "summary": summ, "planes": planes,
                       "converged": converged or _settled(case), "residuals": resid,
                       "iterations": _last_iteration(case + "/log.simpleFoam"),
                       "through_outlets": summ["outlets"]["total_m3s"] / q_in if q_in else None, "case": f"case{j}"})

    for frac in FRACTIONS:
        solve_at(frac)
    # the last solve at the operating point the first ones predict, so its numbers need no interpolation
    s = _fraction(points, inlets, free, [rep["fans"][int(n[5:])]["type"] for n in inlets], float(p["cfd_fan_speed"]))
    s = float(np.clip(s, 0.05, 0.95))
    if min(abs(s - f) for f in FRACTIONS) < 0.03:
        s = 0.8 if s > 0.35 else 0.08          # already solved there: widen the curve instead
    solve_at(round(s, 4))
    points.sort(key=lambda q: q["fraction"])
    solved = {"key": cfd_key(setup, solve=True), "setup_key": rep["key"], "inlets": inlets, "free_m3s": free,
              "points": points, "cells": mesh.n_cells, "cell_mm": dom.grid.h, "cores": cores,
              "turbulent": bool(p["cfd_turbulent"]), "plane_heights": list(PLANE_HEIGHTS),
              "elapsed_s": round(time.time() - t0, 1), "created": time.time()}
    solved = _no_nan(solved)
    with open(out + "/streams.json.tmp", "w") as f:
        json.dump(_no_nan(streams[0]), f)
    os.replace(out + "/streams.json.tmp", out + "/streams.json")
    with open(out + "/solved.json.tmp", "w") as f:
        json.dump(solved, f)
    os.replace(out + "/solved.json.tmp", out + "/solved.json")
    return solved


# ---------------------------------------------------------------- operating point

def _blend(a, b, t: float):
    """a + t (b - a) through nested dicts and lists of numbers; anything else is taken from the nearer one."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a if t < 0.5 else b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a if a == b else a + t * (b - a)
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _blend(a[k], b.get(k), t) if k in b else a[k] for k in a}
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [_blend(x, y, t) for x, y in zip(a, b)]
    if a is None or b is None:
        return None
    return a if t < 0.5 else b


def _duct_fit(points: list, name: str):
    stats = [next(s for s in q["summary"]["inlets"] if s["patch"] == name) for q in points]
    q = np.array([s["flow_m3s"] for s in stats])
    dp = np.array([s["p_static_pa"] for s in stats])
    return q, dp, fit_system(q, dp)


def _fraction(points: list, inlets: list, free: dict, types: list, speed: float) -> float:
    """Where the fans settle, as the mean fraction of free delivery (weighted by it) the solves were scaled by."""
    fr, w = [], []
    for name, kind in zip(inlets, types):
        _, _, (a, b) = _duct_fit(points, name)
        q_op, _ = operating_point(scale_fan(FANS[kind]["curve"], speed), a, b)
        fr.append(q_op / free[name])
        w.append(free[name])
    return float(np.average(fr, weights=w))


def operating(solved: dict, report: dict, setup: dict) -> dict:
    """Operating point of each fan on its duct curve, and the solved numbers interpolated to it.

    Each inlet's duct curve is fitted to the static pressure it needed at the
    solved flows. All flows were solved in proportion (each fan at the same
    fraction of its free delivery), so the numbers are interpolated at the
    mean of the fans' fractions; when the fans settle at different fractions
    that is an approximation, and the notes say so.
    """
    p = cfd_params(setup)
    speed = float(p["cfd_fan_speed"])
    pts = solved["points"]
    fr = np.array([q["fraction"] for q in pts])
    types = fan_types_from_report(report, p)
    fans, fracs, weights, notes = [], [], [], []
    for k, name in enumerate(solved["inlets"]):
        i = int(name[5:])
        q, dp, (a, b) = _duct_fit(pts, name)
        fit_err = float(np.max(np.abs(a * q + b * q * q - dp)) / max(np.abs(dp).max(), 1e-9))
        kind = types[i] if i < len(types) else report["fans"][i]["type"]
        curve = scale_fan(FANS[kind]["curve"], speed)
        q_op, p_op = operating_point(curve, a, b)
        ref = solved["free_m3s"][name]
        fracs.append(q_op / ref)
        weights.append(ref)
        qmax = max(curve[:, 0].max(), q.max()) * 1.05
        qs = np.linspace(0, qmax, 25)
        fans.append({"inlet": name, "name": report["fans"][i]["name"] if i < len(report["fans"]) else name,
                     "type": kind, "speed": speed,
                     "fan_curve": [[round(x / LPM, 3), round(y, 2)] for x, y in curve],
                     "duct_curve": [[round(x / LPM, 3), round(a * x + b * x * x, 2)] for x in qs],
                     "solved": [[round(x / LPM, 3), round(y, 2)] for x, y in zip(q, dp)],
                     "flow_lpm": q_op / LPM, "pressure_pa": p_op, "duct_a": a, "duct_b": b, "fit_error": fit_err,
                     "free_lpm": float(curve[:, 0].max()) / LPM})
        if fit_err > 0.1:
            notes.append(f"{name}: the duct curve misses a solved point by {fit_err:.0%}: the solves may not have "
                         "converged")
    s = float(np.average(fracs, weights=weights)) if fracs else 0.0
    if len(fracs) > 1 and max(fracs) - min(fracs) > 0.1 * s:
        notes.append("the fans settle at different fractions of their free delivery "
                     f"({', '.join(f'{x:.2f}' for x in fracs)}); the numbers are interpolated at their mean")
    j = int(np.clip(np.searchsorted(fr, s) - 1, 0, len(fr) - 2)) if len(fr) > 1 else 0
    if len(fr) > 1:
        t = (s - fr[j]) / (fr[j + 1] - fr[j])
        metrics = _blend(pts[j]["summary"], pts[j + 1]["summary"], t)
        planes = _blend(pts[j]["planes"], pts[j + 1]["planes"], t)
    else:
        metrics, planes = pts[0]["summary"], pts[0]["planes"]
    near = float(np.min(np.abs(fr - s)))
    extrapolated = bool(s < fr[0] - 0.02 or s > fr[-1] + 0.02)
    if extrapolated:
        notes.append(f"the operating point ({s:.2f} of free delivery) is outside the solved flows "
                     f"({fr[0]:.2f} to {fr[-1]:.2f}): its numbers are extrapolated")
    for q in pts:
        if not q["converged"]:
            notes.append(f"the solve at {q['fraction']:.2f} of free delivery stopped at its iteration limit before "
                         "its residuals met the targets: raise the iterations if the numbers matter")
            break
    leak = [q["through_outlets"] for q in pts if q.get("through_outlets") is not None]
    # with the dye solved, where the air goes is measured, not inferred from the outlets found
    if leak and min(leak) < 0.9 and not (pts[0]["summary"].get("fan_air") or {}).get("to_print"):
        notes.append(f"only {min(leak):.0%} of the fans' air leaves through the duct's outlets; the rest escapes "
                     "through openings counted as leaks or around the fan")
    return {"fans": fans, "fraction": s, "extrapolated": extrapolated, "metrics": metrics, "planes": planes,
            "plane_heights": solved["plane_heights"], "total_flow_lpm": sum(f["flow_lpm"] for f in fans),
            "solved": {k: solved[k] for k in ("cells", "cell_mm", "cores", "turbulent", "elapsed_s", "created")},
            "points": [{"fraction": q["fraction"], "flow_lpm": sum(q["flows"].values()) / LPM,
                        "converged": q["converged"], "iterations": q["iterations"],
                        "through_outlets": q.get("through_outlets")} for q in pts],
            "method": "solved at the operating point" if near < 0.01 else
            "interpolated between the two nearest solved flows",
            "notes": notes}


def fan_types_from_report(report: dict, params: dict) -> list[str]:
    """Fan type per blower: the setting where it names a known fan, else the one found by size."""
    chosen = params.get("cfd_fans") or []
    out = []
    for k, f in enumerate(report.get("fans", [])):
        t = chosen[k] if k < len(chosen) else None
        out.append(t if t in FANS else f.get("type_auto") or f.get("type"))
    return out
