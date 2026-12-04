"""End-to-end: STEP file -> automatic setup -> modal results."""
from __future__ import annotations

import json
import os
import time

import numpy as np

from .cad import Part, load_step
from .classify import Role, classify, materials_for, part_mass_g
from .detect import Fastener, fastener_axis, find_duplicates, find_nozzle, rail_frame
from .frf import transmissibility
from .model import G_TO_T, build_model
from .solve import parse_dat, parse_frd_modes, run_ccx, write_deck

DEFAULT_PARAMS = {
    "mesh_size": 4.0,          # mm target element edge
    "n_modes": 20,
    "up": [0.0, 0.0, 1.0],     # direction away from the bed
    # joints
    "clamp_margin": 0.6,       # mm beyond the screw head radius that a screw clamps
    "contact_tol": 0.5,        # mm: how close a rigid part must be to count as seated
    "bond_tol": 1.0,           # mm: fallback bonding of parts no screw holds
    "mass_tol": 1.0,           # mm: non-structural mass sticks to nodes this close
    # supports (N/mm). These are estimates until calibrated against a measurement.
    "k_rail_radial": 20000.0,  # rail block, normal to the rail mounting face
    "k_rail_lateral": 15000.0, # rail block, across the rail
    "bearing_span": 0.6,       # fraction of the block length the ball rows act over
    "k_belt": 60.0,            # belt, along the rail
    "belt_point": None,        # where the belt holds the toolhead; default: rail block
    # response
    "damping": 0.03,           # modal damping ratio
    "f_max": 300.0,            # Hz
}


def auto_setup(parts: list[Part], progress=lambda m: None) -> dict:
    """Everything the tool decides on its own. The result is editable JSON."""
    roles = {p.id: classify(p) for p in parts}
    progress("checking for duplicated parts")
    meshed = [p.id for p in parts if roles[p.id].role == "mesh"]
    for dup, orig in find_duplicates(parts, meshed).items():
        roles[dup] = Role("ignore", kind="duplicate",
                          reason=f"occupies the same space as {parts[orig].name}")
    return {"roles": {str(pid): r.to_json() for pid, r in roles.items()},
            "params": dict(DEFAULT_PARAMS)}


def _roles(setup: dict) -> dict[int, Role]:
    return {int(pid): Role(**r) for pid, r in setup["roles"].items()}


def detect_features(parts: list[Part], setup: dict) -> dict:
    """Features that follow from the roles: screws, rail frame, nozzle."""
    roles = _roles(setup)
    up = np.array(setup["params"]["up"], dtype=float)
    fasteners, warnings = [], []
    for p in parts:
        if roles[p.id].role == "fastener":
            f = fastener_axis(p)
            if f is None:
                warnings.append(f"{p.name}: could not find a screw axis, carried as mass only")
                roles[p.id].role = "mass"
            else:
                fasteners.append(f)
    block = [p for p in parts if roles[p.id].role == "carriage"]
    rails = [p for p in parts if roles[p.id].role == "ground" and roles[p.id].kind == "linear rail"]
    frame = rail_frame(block, rails[0] if rails else None) if block else None
    if frame is None:
        warnings.append("no linear rail block found: mark the part that rides on the rail as 'carriage'")
    hot = [p for p in parts if roles[p.id].kind == "hotend" and roles[p.id].role != "ignore"]
    live = [p for p in parts if roles[p.id].role not in ("ground", "ignore")]
    nozzle = setup["params"].get("nozzle")
    if nozzle is None:
        nozzle = find_nozzle(hot or live, up)
        if not hot:
            warnings.append("no hotend recognised: using the lowest point of the assembly as the nozzle")
    return {"roles": roles, "fasteners": fasteners, "frame": frame,
            "nozzle": np.array(nozzle, dtype=float), "warnings": warnings}


def summarize_setup(parts: list[Part], setup: dict, feats: dict) -> dict:
    roles = feats["roles"]
    materials = materials_for(setup.get("params", {}))
    gv: dict[str, float] = {}
    for p in parts:
        if roles[p.id].group:
            gv[roles[p.id].group] = gv.get(roles[p.id].group, 0.0) + p.volume
    rows = []
    for p in parts:
        r = roles[p.id]
        rows.append({"id": p.id, "name": p.name, "path": p.path, "role": r.role, "kind": r.kind,
                     "material": r.material, "reason": r.reason,
                     "mass_g": round(part_mass_g(p, r, gv.get(r.group), materials), 2),
                     "volume_cm3": round(p.volume / 1000, 3),
                     "bbox": p.bbox.round(2).tolist()})
    return {"parts": rows,
            "fasteners": [f.to_json() for f in feats["fasteners"]],
            "frame": feats["frame"].to_json() if feats["frame"] else None,
            "nozzle": feats["nozzle"].tolist(),
            "warnings": feats["warnings"],
            "materials": {k: {"E": v[0], "nu": v[1], "density": v[2]} for k, v in materials.items()}}


def analyze(parts: list[Part], setup: dict, workdir: str, cache_dir: str | None = None,
            progress=lambda m: None) -> dict:
    """Mesh, solve and post-process. Writes results.json and modes.npz into workdir."""
    os.makedirs(workdir, exist_ok=True)
    t0 = time.time()
    params = {**DEFAULT_PARAMS, **setup.get("params", {})}
    feats = detect_features(parts, setup)
    if feats["frame"] is None:
        raise ValueError(feats["warnings"][-1])
    model = build_model(parts, feats["roles"], feats["fasteners"], feats["frame"], feats["nozzle"],
                        params, cache_dir, progress)
    layout = write_deck(model, os.path.join(workdir, "model.inp"), int(params["n_modes"]),
                        materials_for(params))
    t_mesh = time.time() - t0
    run_ccx(workdir, progress=progress)
    progress("reading results")
    live = [bi for bi in range(len(model.bodies)) if bi not in model.dropped]
    freqs, part, probes, energy = parse_dat(os.path.join(workdir, "model.dat"), len(live))
    shapes = parse_frd_modes(os.path.join(workdir, "model.frd"), layout.out_nodes + 1)
    n = min(len(freqs), len(probes), len(shapes))
    freqs, part, shapes = freqs[:n], part[:n], shapes[:n]
    # A mode at (numerically) zero frequency means something can move freely. It is
    # never a real resonance; report it and leave it out of the results.
    keep = np.nonzero(freqs > 1.0)[0]
    extra_warnings = []
    if len(keep) < n:
        extra_warnings.append(f"{n - len(keep)} zero-frequency mode(s) were discarded: some piece of the "
                              f"model is not held. Check the parts list for anything that should be fixed.")
        freqs, part, shapes = freqs[keep], part[keep], shapes[keep]
        probes = [probes[k] for k in keep]
        energy = [energy[k] for k in keep if k < len(energy)]
        n = len(keep)

    axis, radial, lateral = feats["frame"].axis, feats["frame"].radial, feats["frame"].lateral
    omega2 = (2 * np.pi * freqs) ** 2
    modes, bad_energy = [], []
    for k in range(n):
        pr = probes[k]
        noz = np.array(pr[layout.nozzle])
        # strain energy split: solids from CalculiX, springs from their stretch
        e_body = {model.bodies[bi].name: energy[k].get(f"B{bi}", 0.0) for bi in live} if k < len(energy) else {}
        e_spring = {"rail bearing": 0.0, "belt": 0.0}
        for s, nid in zip(model.supports, layout.support):
            stretch = float(np.array(pr[nid]) @ s["dir"])
            e_spring["belt" if s["kind"] == "belt" else "rail bearing"] += 0.5 * s["k"] * stretch ** 2
        total = sum(e_body.values()) + sum(e_spring.values())
        split = {**e_spring, **e_body}
        split = {name: v / total for name, v in sorted(split.items(), key=lambda kv: -kv[1])
                 if total > 0 and v / total >= 0.01}
        # with unit modal mass the strain energy must total w^2/2; if it does not,
        # the split is numerically unreliable and is better not shown
        check = total / (0.5 * omega2[k])
        if abs(check - 1.0) > 0.05:
            split = {}
            bad_energy.append(k + 1)
        modes.append({
            "index": k + 1,
            "freq_hz": float(freqs[k]),
            "nozzle": noz.tolist(),
            "nozzle_dir": {"along_rail": float(noz @ axis), "across_rail": float(noz @ radial),
                           "third": float(noz @ lateral)},
            "participation": part[k, :3].tolist() if len(part) > k else None,
            "energy": split,
            # all strain energy accounted for should equal 1/2 w^2 for unit modal mass
            "energy_check": float(check),
        })
    if bad_energy:
        extra_warnings.append("the breakdown of where each mode flexes is unavailable for mode(s) "
                              + ", ".join(map(str, bad_energy)) + " (poor mesh quality somewhere)")

    f = np.linspace(1.0, params["f_max"], 600)
    phi_noz = np.array([m["nozzle"] for m in modes])
    frf = {}
    for label, d in (("x", axis), ("y", radial)):
        gamma = part[:, :3] @ d
        frf[label] = np.abs(transmissibility(f, freqs, phi_noz @ d, gamma, params["damping"])).tolist()

    rigid = []
    for ci, c in enumerate(model.clusters):
        if c.kind in ("rigid", "carriage"):
            rigid.append({"name": c.name, "kind": c.kind, "part_ids": c.part_ids, "center": c.com.tolist(),
                          "translation": [probes[k][layout.ref[ci]] for k in range(n)],
                          "rotation": [probes[k][layout.rot[ci]] for k in range(n)]})

    # compact surface mesh for the viewer
    remap = np.full(len(model.nodes), -1, dtype=np.int64)
    remap[layout.out_nodes] = np.arange(len(layout.out_nodes))
    tris, tri_body = [], []
    for bi in live:
        t = remap[model.bodies[bi].surf_tris]
        tris.append(t)
        tri_body.append(np.full(len(t), bi, dtype=np.int32))
    np.savez_compressed(os.path.join(workdir, "modes.npz"),
                        nodes=model.nodes[layout.out_nodes].astype(np.float32),
                        tris=np.vstack(tris).astype(np.int32), tri_body=np.concatenate(tri_body),
                        shapes=shapes.astype(np.float32))

    result = {
        "mass_g": model.total_mass / G_TO_T,
        "mass_breakdown_g": {
            "meshed parts": sum(model.bodies[bi].mass for bi in live) / G_TO_T,
            "rigid components and screws": sum(c.mass for c in model.clusters) / G_TO_T,
            "other hardware": sum(len(i) * m for _, i, m in model.smeared) / G_TO_T,
        },
        "n_nodes": int(len(model.nodes)),
        "bodies": [{"index": bi, "name": model.bodies[bi].name, "part_id": model.bodies[bi].part_id,
                    "mass_g": model.bodies[bi].mass / G_TO_T} for bi in live],
        "joints": [{"name": c.name, "kind": c.kind, "n_nodes": int(len(c.nodes)),
                    "bodies": sorted({model.bodies[b].name for b in
                                      np.unique(np.searchsorted([x.node0 for x in model.bodies],
                                                                c.nodes, side="right") - 1)})}
                   for c in model.clusters],
        "modes": modes,
        "frf": {"freq_hz": f.tolist(), **frf},
        "rigid": rigid,
        "frame": feats["frame"].to_json(),
        "nozzle": model.nozzle.tolist(),
        "warnings": feats["warnings"] + model.warnings + extra_warnings,
        "params": params,
        "timing_s": {"mesh_and_assemble": round(t_mesh, 1), "total": round(time.time() - t0, 1)},
    }
    with open(os.path.join(workdir, "results.json"), "w") as fh:
        json.dump(result, fh)
    return result
