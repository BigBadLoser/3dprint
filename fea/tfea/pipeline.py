"""End-to-end: STEP file -> automatic setup -> modal results."""
from __future__ import annotations

import json
import os
import re
import time

import numpy as np

from .cad import Part, load_step
from .classify import Role, classify, materials_for, part_mass_g
from .detect import Fastener, fastener_axis, find_overlaps, find_nozzle, rail_frame
from .frf import transmissibility
from .gantry import belt_stiffness, make_gantry, pick_rail, rail_block_stiffness
from .shaper import recommend
from .model import G_TO_T, build_model
from .solve import parse_dat, parse_frd_modes, run_ccx, write_deck

DEFAULT_PARAMS = {
    "mesh_size": 4.0,          # mm target element edge
    "n_modes": 20,
    "up": [0.0, 0.0, 1.0],     # direction away from the bed
    # joints
    "clamp_margin": 0.6,       # mm beyond the screw head radius that a screw clamps
    # How far a screw's preload holds the mating faces together around it, as the
    # half-angle of a pressure cone. 0: only under the head (soft, the default,
    # closer to printed parts on heat-set inserts). 30: ideal machined joint.
    "clamp_cone_deg": 0.0,
    "contact_tol": 0.5,        # mm: how close a rigid part must be to count as seated
    "bond_tol": 1.0,           # mm: fallback bonding of parts no screw holds
    "mass_tol": 1.0,           # mm: non-structural mass sticks to nodes this close
    # printed parts: filament and how much of the CAD volume is plastic
    "printed_material": "ASA",
    "printed_fill": 0.8,
    # supports. None means: work it out from published data (see gantry.py).
    "k_rail_radial": None,     # N/mm rail block, normal to the rail mounting face (HIWIN catalogue)
    "k_rail_lateral": None,    # N/mm rail block, across the rail
    "bearing_span": 0.6,       # fraction of the block length the ball rows act over
    "belt_width": 6.0,         # mm, GT2
    "k_belt": None,            # N/mm the toolhead feels along the rail (from belt width and span)
    "k_belt_y": None,          # N/mm the gantry feels in its travel direction (default: same)
    "belt_point": None,        # where the belt holds the toolhead; default: rail block
    # gantry: "auto" = X beam from the CAD or a standard 2020 + MGN12; "fixed" = rail held rigidly
    "gantry": "auto",
    "beam_span": None,         # mm between the beam's supports; default: the beam's length
    "beam_position": 0.5,      # where along the span the toolhead sits (0.5 = middle, the softest)
    "gantry_extra_mass_g": 300.0,   # XY joints, idlers and Y carriages that move with the beam
    # where the accelerometer used for resonance tests sits; None: on the toolhead board
    "sensor_point": None,
    # response
    "damping": 0.03,           # modal damping ratio
    "f_max": 300.0,            # Hz
}


DETACHED_GAP = 2.0   # mm


def resolve_variants(parts: list[Part], roles: dict[int, Role], pairs: list[tuple[int, int]]) -> list[dict]:
    """Pick one of each set of overlapping alternates and ignore the others.

    Design files often carry several options at once (two hotend mounts, a
    probe carriage laid over the standard one). When two structural parts
    occupy the same space, the alternates are the two sub-assemblies they sit
    in, taken at the level where their paths part ways. The smaller one is
    ignored as a whole, with its screws and hardware. Marks `roles` in place.
    """
    keys = {p.id: p.path + [f"#{p.id}"] for p in parts}

    def split(a: int, b: int) -> int:
        ka, kb = keys[a], keys[b]
        return next(d for d in range(min(len(ka), len(kb))) if ka[d] != kb[d])

    def unit(pid: int, d: int) -> tuple[str, list[int]]:
        prefix = keys[pid][: d + 1]
        label = parts[pid].name if prefix[-1].startswith("#") else prefix[-1]
        return label, [q.id for q in parts if keys[q.id][: d + 1] == prefix]

    dropped: set[int] = set()
    variants = []
    # outermost alternates first: dropping a whole option settles the pairs inside it
    for a, b in sorted(pairs, key=lambda ab: (split(*ab), ab)):
        if a in dropped or b in dropped:
            continue
        d = split(a, b)
        (name_a, ids_a), (name_b, ids_b) = unit(a, d), unit(b, d)
        live_a = [i for i in ids_a if i not in dropped]
        live_b = [i for i in ids_b if i not in dropped]
        # the option that carries the rail block is the one in use; otherwise the bigger one
        rank_a = (any(roles[i].role == "carriage" for i in live_a), len(live_a))
        rank_b = (any(roles[i].role == "carriage" for i in live_b), len(live_b))
        if rank_b > rank_a:
            name_a, live_a, name_b, live_b = name_b, live_b, name_a, live_a
        for i in live_b:
            roles[i] = Role("ignore", kind="alternate", reason=f"alternate to {name_a}, which is used instead")
        dropped.update(live_b)
        variants.append({"kept": name_a, "kept_ids": live_a, "dropped": name_b, "dropped_ids": live_b})
    return variants


def auto_setup(parts: list[Part], progress=lambda m: None) -> dict:
    """Everything the tool decides on its own. The result is editable JSON."""
    auto = {p.id: classify(p) for p in parts}
    roles = dict(auto)
    progress("checking for alternate versions of parts")
    meshed = [p.id for p in parts if roles[p.id].role == "mesh"]
    variants = resolve_variants(parts, roles, find_overlaps(parts, meshed))
    # Hardware that touches nothing on the toolhead (rail screws, a probe dock)
    # stays behind when the toolhead moves.
    body = [p for p in parts if roles[p.id].role in ("mesh", "rigid", "carriage")]
    if body:
        lo = np.array([p.bbox[0] for p in body]) - DETACHED_GAP
        hi = np.array([p.bbox[1] for p in body]) + DETACHED_GAP
        for p in parts:
            if roles[p.id].role in ("fastener", "mass") and not np.any(
                    np.all((p.bbox[1] >= lo) & (p.bbox[0] <= hi), axis=1)):
                roles[p.id] = auto[p.id] = Role("ground", kind="frame",
                                                reason="not touching the toolhead: assumed part of the frame")
    return {"roles": {str(pid): r.to_json() for pid, r in roles.items()},
            # the unedited classification, so a choice can be undone in the UI
            "auto_roles": {str(pid): r.to_json() for pid, r in auto.items()},
            "variants": variants,
            "params": dict(DEFAULT_PARAMS)}


def resolve_params(setup: dict, frame) -> dict:
    """Defaults filled in, and the values that depend on the assembly worked out."""
    params = {**DEFAULT_PARAMS, **{k: v for k, v in setup.get("params", {}).items()}}
    if frame is not None:
        k = rail_block_stiffness(frame.block_length)
        params["k_rail_radial"] = params["k_rail_radial"] or k
        params["k_rail_lateral"] = params["k_rail_lateral"] or params["k_rail_radial"]
    return params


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
    frame = rail_frame(block, pick_rail(rails)) if block else None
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
            "nozzle": np.array(nozzle, dtype=float), "warnings": warnings,
            "sensor": find_sensor(parts, roles, setup["params"].get("sensor_point"))}


_BOARD = re.compile(r"toolboard|tool ?head ?board|\bebb ?\d|\bsht-?\d|nitehawk|\bnh-|fly-?sht|\bpcb\b|\bboard\b")
_TOOLBOARD = re.compile(r"toolboard|tool ?head ?board|\bebb ?\d|\bsht-?\d|nitehawk|\bnh-|fly-?sht")
_CHIP = re.compile(r"adxl|lis2dw|lis3dh|accelerometer")


def find_sensor(parts: list[Part], roles: dict[int, Role], override=None) -> dict | None:
    """Where the accelerometer used for resonance tests sits.

    Most toolheads are measured with the accelerometer on the toolhead board,
    not at the nozzle, so that is what a measured graph has to be compared with.
    """
    if override is not None:
        return {"point": [float(v) for v in override], "source": "set by you"}
    live = [p for p in parts if roles[p.id].role not in ("ground", "ignore")]
    boards = [p for p in live if roles[p.id].kind == "electronics"
              and any(_BOARD.search(n.lower()) for n in [p.name, *p.path[1:]])]
    if not boards:
        return None
    # a board named as a toolhead board beats any other PCB (a probe, an LED strip)
    named = [p for p in boards if any(_TOOLBOARD.search(n.lower()) for n in [p.name, *p.path[1:]])]
    boards = named or boards
    # the board itself is the biggest flat piece; its components share its sub-assembly
    board = max(boards, key=lambda p: p.volume)
    root = next((d for d in range(1, len(board.path)) if _BOARD.search(board.path[d].lower())), None)
    label = board.path[root] if root is not None else board.name
    chips = [p for p in live if _CHIP.search(p.name.lower()) and root is not None
             and p.path[: root + 1] == board.path[: root + 1]]
    if chips:
        return {"point": chips[0].com.tolist(), "source": f"{chips[0].name} on the toolhead board ({label})"}
    return {"point": ((board.bbox[0] + board.bbox[1]) / 2).tolist(), "source": f"centre of the toolhead board ({label})"}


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
    # where the moving mass sits relative to the rail block: the lever the rail has to hold
    offset = None
    live = [(row["mass_g"], p.com) for row, p in zip(rows, parts) if row["mass_g"] > 0]
    if feats["frame"] is not None and live:
        fr = feats["frame"]
        m = np.array([w for w, _ in live])
        d = (m @ np.array([c for _, c in live])) / m.sum() - fr.origin
        up = np.array(setup["params"].get("up", DEFAULT_PARAMS["up"]), dtype=float)
        out = d - (d @ fr.axis) * fr.axis - (d @ up) * up
        offset = {"along_rail": float(d @ fr.axis), "out": float(np.linalg.norm(out)), "up": float(d @ up),
                  "distance": float(np.linalg.norm(d - (d @ fr.axis) * fr.axis))}
    assumed = resolve_params(setup, feats["frame"])
    if assumed["k_belt"] is None:
        assumed["k_belt"] = round(belt_stiffness(float(assumed["belt_width"]), float(assumed["beam_span"] or 370.0)), 1)
    return {"parts": rows,
            "assumed": {k: assumed[k] for k in ("k_belt", "k_rail_radial", "k_rail_lateral")},
            "com_offset": offset,
            "sensor": feats["sensor"],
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
    feats = detect_features(parts, setup)
    if feats["frame"] is None:
        raise ValueError(feats["warnings"][-1])
    params = resolve_params(setup, feats["frame"])
    gantry = make_gantry(parts, feats["roles"], feats["frame"], params, cache_dir, progress)
    if params["k_belt"] is None:
        params["k_belt"] = belt_stiffness(float(params["belt_width"]),
                                          gantry.span if gantry else float(params.get("beam_span") or 370.0))
    model = build_model(parts, feats["roles"], feats["fasteners"], feats["frame"], feats["nozzle"],
                        params, cache_dir, progress)
    if gantry is not None:
        model.gantry = gantry
        for s in model.supports:
            if s["kind"] != "belt":
                s["to"] = "gantry"
    # the accelerometer rides on whatever the board is fixed to: follow the nearest meshed node
    sensor = feats["sensor"]
    if sensor is not None:
        held = np.concatenate([np.arange(b.node0, b.node0 + b.n_nodes)
                               for bi, b in enumerate(model.bodies) if bi not in model.dropped])
        d = np.linalg.norm(model.nodes[held] - np.array(sensor["point"]), axis=1)
        model.sensor_node = int(held[int(np.argmin(d))])
        if d.min() > 15.0:
            model.warnings.append(f"the accelerometer position is {d.min():.0f} mm from the nearest modelled part; "
                                  f"its response is taken there")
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
    # the two directions the printer shakes the toolhead in: along the rail, and
    # the gantry's own travel (horizontal, square to the rail)
    travel = np.cross(np.asarray(params["up"], dtype=float), axis)
    if np.linalg.norm(travel) < 0.5:        # rail runs vertically: no sideways gantry travel to speak of
        travel = feats["frame"].radial.copy()
    travel /= np.linalg.norm(travel)
    omega2 = (2 * np.pi * freqs) ** 2
    # instances of the same part share a name: number them so each keeps its own entry
    label, seen = {}, {}
    for bi in live:
        name = model.bodies[bi].name
        seen[name] = seen.get(name, 0) + 1
        label[bi] = name if seen[name] == 1 else f"{name} ({seen[name]})"
    modes, bad_energy = [], []
    gamma = np.zeros((n, 3))
    for k in range(n):
        pr = probes[k]
        noz = np.array(pr[layout.nozzle])
        # strain energy split: solids from CalculiX, springs from their stretch
        e_body = {label[bi]: energy[k].get(f"B{bi}", 0.0) for bi in live} if k < len(energy) else {}
        e_spring = {"rail bearing": 0.0, "belt": 0.0}
        # Net force the supports put on the ground gives the participation factor
        # exactly: gamma = r'M phi = r'K phi / w^2. (CalculiX's own factors count
        # the rotation of rigid bodies as if it were translation.)
        force = np.zeros(3)
        for s, nid, far in zip(model.supports, layout.support, layout.support_far):
            grounded = s.get("to") != "gantry"
            stretch = float((np.array(pr[nid]) - (0.0 if grounded else np.array(pr[far]))) @ s["dir"])
            e_spring["belt" if s["kind"] == "belt" else "rail bearing"] += 0.5 * s["k"] * stretch ** 2
            if grounded:
                force += s["k"] * stretch * s["dir"]
        if layout.gantry:
            for nid, d, kk, name in layout.gantry["springs"]:
                u = float(pr[nid][d])
                if name != "hold":
                    e_spring[name] = e_spring.get(name, 0.0) + 0.5 * kk * u * u
                if nid == layout.gantry["ref"]:
                    force[d] += kk * u
        gamma[k] = force / omega2[k]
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
            "sensor": list(pr[layout.sensor]) if layout.sensor else None,
            "nozzle_dir": {"along_rail": float(noz @ axis), "across_rail": float(noz @ radial),
                           "third": float(noz @ lateral)},
            "participation": gamma[k].tolist(),
            "energy": split,
            # all strain energy accounted for should equal 1/2 w^2 for unit modal mass
            "energy_check": float(check),
        })
    if bad_energy:
        extra_warnings.append("the breakdown of where each mode flexes is unavailable for mode(s) "
                              + ", ".join(map(str, bad_energy)) + " (the numbers did not add up)")

    f = np.linspace(1.0, params["f_max"], 600)
    phi_noz = np.array([m["nozzle"] for m in modes])
    frf = {}
    for label, d in (("x", axis), ("y", travel)):
        frf[label] = np.abs(transmissibility(f, freqs, phi_noz @ d, gamma @ d, params["damping"])).tolist()

    # At the accelerometer the comparison is with a measured graph, and Klipper
    # sums the power of all three axes: do the same.
    frf_sensor = None
    if layout.sensor:
        phi_s = np.array([m["sensor"] for m in modes])
        frf_sensor = {}
        for label, d in (("x", axis), ("y", travel)):
            comp = [transmissibility(f, freqs, phi_s[:, j], gamma @ d, params["damping"]) - 1.0 + d[j]
                    for j in range(3)]
            frf_sensor[label] = np.sqrt(sum(np.abs(c) ** 2 for c in comp)).tolist()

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
        # what Klipper's SHAPER_CALIBRATE would suggest if it measured this response
        "shaper": {label: recommend(f, np.square(frf[label])) for label in frf},
        "sensor": sensor,
        "frf_sensor": frf_sensor,
        "shaper_sensor": {k: recommend(f, np.square(v)) for k, v in frf_sensor.items()} if frf_sensor else None,
        "rigid": rigid,
        "frame": {**feats["frame"].to_json(), "travel": travel.tolist()},
        "gantry": gantry.to_json() if gantry else None,
        "nozzle": model.nozzle.tolist(),
        "warnings": feats["warnings"] + model.warnings + extra_warnings,
        "params": params,
        "timing_s": {"mesh_and_assemble": round(t_mesh, 1), "total": round(time.time() - t0, 1)},
    }
    with open(os.path.join(workdir, "results.json"), "w") as fh:
        json.dump(result, fh)
    return result
