"""End-to-end: STEP file -> automatic setup -> modal results."""
from __future__ import annotations

import json
import os
import re
import time

import numpy as np

from .cad import Part, load_step
from .classify import MESH_MIN_VOLUME, Role, classify, materials_for, part_mass_g
from .detect import Fastener, fastener_axis, find_overlaps, find_nozzle, rail_frame
from .frf import transmissibility
from .params import BASE_EXTRA_MODES, DEFAULT_PARAMS, FAST_PARAMS, PROFILE_PARAMS, base_key, full_key
from .gantry import BEAM_END_TWIST, MOTOR_STIFFNESS, Y_BLOCK_YAW, belt_defaults, gantry_from, gantry_section, pick_rail, rail_block_stiffness
from .reduce import Base, _skew, mass_cloud, rigid_mass, solve as solve_reduced, support_springs
from .shaper import recommend
from .model import G_TO_T, build_model
from .solve import parse_dat, parse_frd_modes, run_ccx, run_static_cases, write_deck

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
    meshed = [p.id for p in parts if roles[p.id].role == "mesh"]
    progress(f"checking {len(meshed)} printed parts for alternate versions left in the file")
    pairs = find_overlaps(parts, meshed, progress=progress)
    progress(f"{len(pairs)} overlapping pairs found; choosing which alternates to use")
    # two of the same weight-only thing in one place are alternates too: a second probe
    kinds: dict[str, list[int]] = {}
    for p in parts:
        if roles[p.id].role == "mass" and p.volume >= MESH_MIN_VOLUME:
            kinds.setdefault(roles[p.id].kind, []).append(p.id)
    for ids in kinds.values():
        pairs += find_overlaps(parts, ids)
    variants = resolve_variants(parts, roles, pairs)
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


def _follows_profile(key: str, value, profile: dict | None) -> bool:
    """A project value that was never set (empty, or still the default) gives way to the profile."""
    if key not in PROFILE_PARAMS or (profile or {}).get(key) is None:
        return False
    return value is None or value == DEFAULT_PARAMS.get(key)


def resolve_params(setup: dict, frame, profile: dict | None = None) -> dict:
    """Defaults filled in, and the values that depend on the assembly worked out.

    A printer profile (values measured on this printer) fills in whatever the
    project itself leaves to be worked out.
    """
    params = dict(DEFAULT_PARAMS)
    params.update({k: v for k, v in (profile or {}).items() if k in PROFILE_PARAMS and v is not None})
    # an empty project value means "work it out": profile first, then the default
    params.update({k: v for k, v in setup.get("params", {}).items()
                   if v is not None and not _follows_profile(k, v, profile)})
    if frame is not None:
        k = rail_block_stiffness(frame.block_length)
        params["k_rail_radial"] = params["k_rail_radial"] or k
        params["k_rail_lateral"] = params["k_rail_lateral"] or params["k_rail_radial"]
        # rolling about the rail: the two ball rows sit a rail width apart
        params["k_rail_roll"] = params["k_rail_roll"] or params["k_rail_radial"] * (frame.rail_width / 2) ** 2
    params["k_beam_end"] = params["k_beam_end"] or BEAM_END_TWIST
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
            "belt_point": find_belt_point(parts, roles, frame),
            "sensor": find_sensor(parts, roles, setup["params"].get("sensor_point"))}


_BOARD = re.compile(r"toolboard|tool ?head ?board|\bebb\b|\bsht-?\d|nitehawk|\bnh-|fly-?sht|\bpcb\b|\bboard\b")
_TOOLBOARD = re.compile(r"toolboard|tool ?head ?board|\bebb\b|\bsht-?\d|nitehawk|\bnh-|fly-?sht")
_CHIP = re.compile(r"adxl|lis2dw|lis3dh|accelerometer")


_BELT_GRIP = re.compile(r"belt[ _-]?(clip|clamp|grip|lock|insert)|carriage[ _-]?clamp")


def find_belt_point(parts: list[Part], roles: dict[int, Role], frame) -> list[float] | None:
    """Where the belts take hold of the toolhead: the middle of its belt clamps, if the CAD names them.

    The belts pull along the rail there, not at the rail block; the offset is
    what lets a pull on the belt tip the toolhead.
    """
    if frame is None:
        return None
    grips = [p for p in parts if roles[p.id].role not in ("ground", "ignore") and _BELT_GRIP.search(p.name.lower())]
    if not grips:
        return None
    lo = np.min([p.bbox[0] for p in grips], axis=0)
    hi = np.max([p.bbox[1] for p in grips], axis=0)
    c = (lo + hi) / 2
    if np.linalg.norm(c - frame.origin) > 80.0:      # something else by that name
        return None
    c -= ((c - frame.origin) @ frame.axis) * frame.axis      # both ends are held: no offset along the rail
    return [float(v) for v in c]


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


def summarize_setup(parts: list[Part], setup: dict, feats: dict, profile: dict | None = None) -> dict:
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
    assumed = resolve_params(setup, feats["frame"], profile)
    span = float(assumed["beam_span"] or 370.0)
    assumed.update({k: round(v, 1) for k, v in belt_defaults(assumed, span).items()})
    assumed["k_motor"] = assumed.get("k_motor") or MOTOR_STIFFNESS
    assumed["k_rack"] = assumed["k_rack"] if assumed.get("k_rack") is not None else round(8 * Y_BLOCK_YAW / span ** 2, 1)
    assumed["printed_E"] = materials_for(assumed)["printed"][0]
    own = setup.get("params", {})
    return {"parts": rows,
            "assumed": {k: assumed[k] for k in ("k_belt", "k_belt_y", "k_rail_radial", "k_rail_lateral",
                                                "k_rail_roll", "k_beam_end", "k_motor", "k_rack", "printed_E", "damping")},
            # which of the values in use come from the printer profile rather than this project
            "from_profile": sorted(k for k in (profile or {}) if _follows_profile(k, own.get(k), profile)),
            "com_offset": offset,
            "sensor": feats["sensor"],
            "fasteners": [f.to_json() for f in feats["fasteners"]],
            "frame": feats["frame"].to_json() if feats["frame"] else None,
            "nozzle": feats["nozzle"].tolist(),
            "warnings": feats["warnings"],
            "materials": {k: {"E": v[0], "nu": v[1], "density": v[2]} for k, v in materials.items()}}


def solve_base(parts: list[Part], setup: dict, workdir: str, cache_dir: str | None = None,
               progress=lambda m: None, feats: dict | None = None, profile: dict | None = None) -> None:
    """The slow part: mesh, and the modes of the toolhead with its rail block clamped.

    Writes base.npz and base.json into workdir.
    """
    os.makedirs(workdir, exist_ok=True)
    t0 = time.time()
    feats = feats or detect_features(parts, setup)
    if feats["frame"] is None:
        raise ValueError(feats["warnings"][-1])
    params = resolve_params(setup, feats["frame"])
    params["printed_E"] = None          # the base is solved at the filament's own stiffness
    materials = materials_for(params)
    model = build_model(parts, feats["roles"], feats["fasteners"], feats["frame"], feats["nozzle"],
                        params, cache_dir, progress)
    # Solve at the joint stiffness in force now: later changes to it are worked out
    # from here, and are most accurate close to where they started.
    joint_base = float(resolve_params(setup, feats["frame"], profile).get("joint_stiffness") or 1.0)
    for j in model.joints:
        j.k_contact, j.k_shear, j.k_bolt = j.k_contact * joint_base, j.k_shear * joint_base, j.k_bolt * joint_base
    n_ask = int(params["n_modes"]) + BASE_EXTRA_MODES
    layout = write_deck(model, os.path.join(workdir, "model.inp"), n_ask, materials)
    t_mesh = time.time() - t0
    run_ccx(workdir, progress=progress)
    progress("reading results")
    live = [bi for bi in range(len(model.bodies)) if bi not in model.dropped]
    freqs, _, probes, energy = parse_dat(os.path.join(workdir, "model.dat"), len(live))
    shapes = parse_frd_modes(os.path.join(workdir, "model.frd"), layout.out_nodes + 1)
    n = min(len(freqs), len(probes), len(shapes))
    freqs, shapes, probes = freqs[:n], shapes[:n], probes[:n]
    lam = (2 * np.pi * freqs) ** 2

    # The clamp is a set of very stiff springs; the force in them is what each
    # mode needs to keep the rail block still, which is its coupling to the block.
    L = np.zeros((n, 6))
    ci = model.carriage
    for k in range(n):
        if freqs[k] < 1.0:        # a loose piece: no coupling to speak of
            continue
        for nid, d, kk in layout.hold:
            L[k, d + (3 if nid == layout.rot[ci] else 0)] = kk * probes[k][nid][d] / lam[k]
    phi_nozzle = np.array([probes[k][layout.nozzle] for k in range(n)])
    ref = np.array([[probes[k][r] for r in layout.ref] for k in range(n)])
    rot = np.array([[probes[k][r] for r in layout.rot] for k in range(n)])
    center = model.clusters[ci].com.copy()
    pts, ms = mass_cloud(model)
    Mrr = rigid_mass(pts, ms, center)

    efrac = np.zeros((n, len(live)))
    for k in range(min(n, len(energy))):
        if lam[k] > 0:       # modes have unit modal mass: their strain energy totals lam / 2
            efrac[k] = np.array([energy[k].get(f"B{bi}", 0.0) for bi in live]) / (0.5 * lam[k])
    # screw joints: how much each spring stretches in each clamped mode
    js = layout.joint_springs
    joint_S = np.zeros((n, len(js)))
    for k in range(n):
        for i, (na, nb, d, kk, _) in enumerate(js):
            joint_S[k, i] = np.sqrt(kk) * float((np.array(probes[k][nb]) - np.array(probes[k][na])) @ d)

    # Softer or stiffer joints change how the toolhead deforms right at the
    # joints, which a handful of modes cannot describe. Add the missing shapes:
    # for each of the lowest modes, the static response to the forces its joints
    # carry, less what the modes already describe (residual flexibility).
    n_static = 0
    pick = [k for k in range(n) if freqs[k] >= 1.0][:int(params.get("joint_patterns") or 0)]
    if js and pick:
        progress(f"solving {len(pick)} joint flexing shapes")
        cases = []
        for k in pick:
            case = []
            for i, (na, nb, d, kk, _) in enumerate(js):
                force = np.sqrt(kk) * joint_S[k, i] * d
                case += [(nb, force), (na, -force)]
            cases.append(case)
        names = run_static_cases(workdir, cases, progress=progress)
        live_modes = freqs >= 1.0
        inv = np.where(live_modes, 1.0 / np.where(live_modes, lam, 1.0), 0.0)
        A = joint_S @ joint_S.T                                   # joint stiffness seen by the modes
        coef = (A[:, pick] * inv[:, None]).T                      # (patterns, n): the part modes describe
        st_pr, st_shapes = [], []
        for name in names:
            _, _, pr, _ = parse_dat(os.path.join(workdir, name + ".dat"), len(live))
            st_pr.append(pr[0])
            st_shapes.append(parse_frd_modes(os.path.join(workdir, name + ".frd"), layout.out_nodes + 1)[0])
            for ext in (".dat", ".frd", ".sta", ".cvg", ".12d", ".log"):
                if os.path.exists(os.path.join(workdir, name + ext)):
                    os.remove(os.path.join(workdir, name + ext))
        W = np.array([[np.sqrt(kk) * float((np.array(pr[nb]) - np.array(pr[na])) @ d) for na, nb, d, kk, _ in js]
                      for pr in st_pr])
        T = W - coef @ joint_S                                    # joint stretch of each residual shape
        Kxx = T @ joint_S[pick].T                                 # their stiffness
        Kxx = (Kxx + Kxx.T) / 2
        w, U = np.linalg.eigh(Kxx)
        good = w > 1e-9 * w.max()
        U, w = U[:, good], w[good]                                # independent shapes only
        n_static = int(good.sum())
        res_of = lambda stat, modal: np.tensordot(U.T, np.array(stat) - np.tensordot(coef, modal, axes=1), axes=1)
        shapes = np.concatenate([shapes, res_of(st_shapes, shapes)])
        phi_nozzle = np.concatenate([phi_nozzle, res_of([pr[layout.nozzle] for pr in st_pr], phi_nozzle)])
        ref = np.concatenate([ref, res_of([[pr[r] for r in layout.ref] for pr in st_pr], ref)])
        rot = np.concatenate([rot, res_of([[pr[r] for r in layout.rot] for pr in st_pr], rot)])
        joint_S = np.concatenate([joint_S, U.T @ T])
        lam = np.concatenate([lam, w])
        L = np.concatenate([L, np.zeros((n_static, 6))])
        efrac = np.concatenate([efrac, np.zeros((n_static, len(live)))])
    printed = np.array([model.bodies[bi].material == "printed" for bi in live])

    # instances of the same part share a name: number them so each keeps its own entry
    label, seen = {}, {}
    for bi in live:
        name = model.bodies[bi].name
        seen[name] = seen.get(name, 0) + 1
        label[bi] = name if seen[name] == 1 else f"{name} ({seen[name]})"

    remap = np.full(len(model.nodes), -1, dtype=np.int64)
    remap[layout.out_nodes] = np.arange(len(layout.out_nodes))
    tris, tri_body = [], []
    for bi in live:
        t = remap[model.bodies[bi].surf_tris]
        tris.append(t)
        tri_body.append(np.full(len(t), bi, dtype=np.int32))
    # parts carried as mass only: remember which surface points each sits on, so
    # the viewer can move them along with the toolhead
    riders, rider_nodes = [], []
    for pid, idx, _ in model.smeared:
        on = remap[idx]
        on = on[on >= 0]
        if len(on):
            riders.append({"part_id": int(pid), "start": sum(len(r) for r in rider_nodes), "count": int(len(on))})
            rider_nodes.append(on)
    np.savez_compressed(
        os.path.join(workdir, "base.npz"),
        rider_nodes=np.concatenate(rider_nodes) if rider_nodes else np.zeros(0, dtype=np.int64), lam=lam, L=L, Mrr=Mrr, center=center,
        phi_nozzle=phi_nozzle, efrac=efrac, printed=printed, ref=ref, rot=rot, n_static=n_static,
        joint_S=joint_S, joint_of=np.array([sp[4] for sp in js], dtype=np.int64),
        nodes=model.nodes[layout.out_nodes].astype(np.float32),
        tris=np.vstack(tris).astype(np.int32), tri_body=np.concatenate(tri_body),
        shapes=shapes.astype(np.float32))
    meta = {
        "key": base_key(setup),
        "E_printed": materials["printed"][0],
        "joint_base": joint_base,
        "mass_g": model.total_mass / G_TO_T,
        "mass_breakdown_g": {
            "meshed parts": sum(model.bodies[bi].mass for bi in live) / G_TO_T,
            "rigid components and screws": sum(c.mass for c in model.clusters) / G_TO_T,
            "other hardware": sum(len(i) * m for _, i, m in model.smeared) / G_TO_T,
        },
        "n_nodes": int(len(model.nodes)),
        "bodies": [{"index": bi, "name": model.bodies[bi].name, "part_id": model.bodies[bi].part_id,
                    "label": label[bi], "mass_g": model.bodies[bi].mass / G_TO_T} for bi in live],
        "joints": [{"name": c.name, "kind": c.kind, "n_nodes": int(len(c.nodes)),
                    "bodies": sorted({model.bodies[b].name for b in
                                      np.unique(np.searchsorted([x.node0 for x in model.bodies],
                                                                c.nodes, side="right") - 1)})}
                   for c in model.clusters],
        "clusters": [{"name": c.name, "kind": c.kind, "part_ids": c.part_ids, "center": c.com.tolist()}
                     for c in model.clusters],
        "screw_joints": [{"name": j.name, "radius": j.radius, "k_contact": j.k_contact, "k_shear": j.k_shear,
                          "k_bolt": j.k_bolt, "point": j.point.tolist()} for j in model.joints],
        "riders": riders,
        "nozzle": model.nozzle.tolist(),
        "clamped_hz": freqs.tolist(),
        "warnings": model.warnings,
        "timing_s": {"mesh_and_assemble": round(t_mesh, 1), "total": round(time.time() - t0, 1)},
    }
    with open(os.path.join(workdir, "base.json"), "w") as fh:
        json.dump(meta, fh)


def load_base(workdir: str):
    """(Base, arrays, meta) written by solve_base, or None if there is none."""
    try:
        z = np.load(os.path.join(workdir, "base.npz"))
        with open(os.path.join(workdir, "base.json")) as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return None
    base = Base(z["lam"], z["L"], z["Mrr"], z["center"], z["phi_nozzle"], z["efrac"], z["printed"],
                z["joint_S"], z["joint_of"], int(z["n_static"]))
    return base, z, meta


class Rig:
    """One toolhead, solved once, ready to be put on any supports.

    Holds what does not change between fast re-solves, so the calibration fit
    can try hundreds of assumptions a second.
    """

    def __init__(self, parts, setup, workdir, cache_dir=None, progress=lambda m: None,
                 profile: dict | None = None, feats: dict | None = None):
        loaded = load_base(workdir)
        if loaded is None:
            raise ValueError("no analysis to build on yet: run the analysis first")
        self.base, self.z, self.meta = loaded
        self.feats = feats or detect_features(parts, setup)
        self.frame = self.feats["frame"]
        self.params = resolve_params(setup, self.frame, profile)
        self.section = gantry_section(parts, self.feats["roles"], self.frame, self.params, cache_dir, progress)
        axis = self.frame.axis
        travel = np.cross(np.asarray(self.params["up"], dtype=float), axis)
        if np.linalg.norm(travel) < 0.5:        # rail runs vertically: no sideways gantry travel to speak of
            travel = self.frame.radial.copy()
        self.dirs = {"x": axis, "y": travel / np.linalg.norm(travel)}
        self.nodes = self.z["nodes"].astype(float)
        self.shapes = self.z["shapes"]
        self.nozzle = np.array(self.meta["nozzle"])
        self.sensor = self.feats["sensor"]
        self.warnings = []
        self.sensor_node = None
        if self.sensor is not None:
            # the accelerometer rides on whatever the board is fixed to: follow the nearest meshed point
            d = np.linalg.norm(self.nodes - np.array(self.sensor["point"]), axis=1)
            self.sensor_node = int(np.argmin(d))
            if d.min() > 15.0:
                self.warnings.append(f"the accelerometer position is {d.min():.0f} mm from the nearest "
                                     f"modelled part; its response is taken there")

    def filled(self, params: dict | None = None) -> dict:
        """Assumptions with every 'work it out' value worked out."""
        p = dict(params or self.params)
        span = float(p.get("beam_span") or self.section["length"])
        p.update(belt_defaults(p, span))
        if p.get("printed_E") is None:
            p["printed_E"] = self.meta["E_printed"]
        if p.get("damping_y") is None:
            p["damping_y"] = p["damping"]
        if p.get("belt_point") is None:
            p["belt_point"] = self.feats.get("belt_point")
        return p

    def solve(self, params: dict, n_modes: int | None = None, detail: bool = True):
        """(Reduced, Gantry) for fully worked-out assumptions."""
        gantry = gantry_from(self.section, params)
        red = solve_reduced(self.base, support_springs(self.frame, params, gantry), gantry,
                            float(params["printed_E"]) / self.meta["E_printed"], n_modes,
                            float(params.get("joint_stiffness") or 1.0) / self.meta.get("joint_base", 1.0), detail)
        return red, gantry

    def response_axis(self, red, f: np.ndarray, damping: float, axis: str, where: str = "sensor") -> np.ndarray:
        """|motion at the nozzle or accelerometer| per unit shake of the ground along "x" or "y"."""
        d = self.dirs[axis]
        if where == "nozzle":
            phi = red.at(self.nozzle, self.base.phi_nozzle)
            return np.abs(transmissibility(f, red.freqs, phi @ d, red.gamma @ d, damping))
        # The comparison is with a measured graph, and Klipper sums the power
        # of all three axes: do the same.
        phi = red.at(self.nodes[self.sensor_node], self.shapes[:, self.sensor_node, :].astype(float))
        comp = [transmissibility(f, red.freqs, phi[:, j], red.gamma @ d, damping) - 1.0 + d[j]
                for j in range(3)]
        return np.sqrt(sum(np.abs(c) ** 2 for c in comp))

    def response(self, red, f: np.ndarray, damping, where: str = "nozzle") -> dict:
        """`damping` is one ratio, or one per direction as axis_damping() gives."""
        each = damping if isinstance(damping, dict) else {axis: damping for axis in self.dirs}
        return {axis: self.response_axis(red, f, each[axis], axis, where) for axis in self.dirs}


def axis_damping(params: dict) -> dict:
    """Damping ratio for a shake along the rail ("x") and in gantry travel ("y")."""
    d = float(params["damping"])
    return {"x": d, "y": float(params.get("damping_y") or d)}


def klipper_power(f, t) -> np.ndarray:
    """A response curve as Klipper's SHAPER_CALIBRATE would weigh it.

    The resonance test shakes harder at higher frequency (acceleration grows in
    proportion), and Klipper then divides the measured power by frequency: what
    it works with is transmissibility squared times frequency.
    """
    return np.square(t) * np.asarray(f)


def resolve(parts: list[Part], setup: dict, workdir: str, cache_dir: str | None = None,
            progress=lambda m: None, profile: dict | None = None, feats: dict | None = None) -> dict:
    """The fast part: put the solved toolhead on its supports. Writes results.json and modes.npz."""
    t0 = time.time()
    rig = Rig(parts, setup, workdir, cache_dir, progress, profile, feats)
    if rig.meta["key"] != base_key(setup):
        raise ValueError("the parts or the mesh settings have changed: run the analysis again")
    progress("solving on the supports")
    base, z, meta = rig.base, rig.z, rig.meta
    params = rig.filled()
    red, gantry = rig.solve(params, int(params["n_modes"]))
    n = len(red.freqs)
    warnings = list(rig.warnings)
    if red.n_free:
        warnings.append(f"{red.n_free} zero-frequency mode(s) were discarded: some piece of the "
                        f"model is not held. Check the parts list for anything that should be fixed.")

    drift = float(params.get("joint_stiffness") or 1.0) / meta.get("joint_base", 1.0)
    if meta["screw_joints"] and not 1 / 3 <= drift <= 3:
        warnings.append(f"Screw joint stiffness is now {drift:.2g} times what it was when this design was last "
                        f"analysed in full. Results this far from there can be a few percent off above 100 Hz: "
                        f"run the analysis again to make them exact.")
    frame = rig.frame
    phi_noz = red.at(rig.nozzle, base.phi_nozzle)
    phi_sen = None
    if rig.sensor_node is not None:
        phi_sen = red.at(rig.nodes[rig.sensor_node], rig.shapes[:, rig.sensor_node, :].astype(float))
    labels = [b["label"] for b in meta["bodies"]]
    omega2 = (2 * np.pi * red.freqs) ** 2
    modes = []
    for k in range(n):
        split = dict(red.energy[k])
        split.update({labels[i]: float(e) for i, e in enumerate(red.body_energy[k])})
        for i, e in enumerate(red.joint_energy[k]):       # several screws can hold the same two parts
            name = "screws: " + meta["screw_joints"][i]["name"]
            split[name] = split.get(name, 0.0) + float(e)
        total = 0.5 * omega2[k]       # unit modal mass
        split = {name: v / total for name, v in sorted(split.items(), key=lambda kv: -kv[1])
                 if v / total >= 0.01}
        noz = phi_noz[k]
        modes.append({
            "index": k + 1,
            "freq_hz": float(red.freqs[k]),
            "nozzle": noz.tolist(),
            "sensor": phi_sen[k].tolist() if phi_sen is not None else None,
            "nozzle_dir": {"along_rail": float(noz @ frame.axis), "across_rail": float(noz @ frame.radial),
                           "third": float(noz @ frame.lateral)},
            "participation": red.gamma[k].tolist(),
            "energy": split,
            "energy_check": float(sum(red.energy[k].values()) + red.body_energy[k].sum()
                                  + red.joint_energy[k].sum()) / total,
        })

    f = np.linspace(1.0, params["f_max"], 600)
    frf = rig.response(red, f, axis_damping(params), "nozzle")
    frf_sensor = rig.response(red, f, axis_damping(params), "sensor") if rig.sensor_node is not None else None

    # full mode shapes: rigid motion with the rail block plus the clamped modes
    r = rig.nodes - base.center
    shapes = (red.q_c[:, None, :3] + np.cross(red.q_c[:, None, 3:], r[None, :, :])
              + np.einsum("jk,kni->jni", red.eta, rig.shapes.astype(float)))
    rigid = []
    for ci, c in enumerate(meta["clusters"]):
        if c["kind"] in ("rigid", "carriage") or c["part_ids"]:      # screws ride on their patch
            rc = np.array(c["center"]) - base.center
            rigid.append({**c,
                          "translation": (red.q_c[:, :3] + np.cross(red.q_c[:, 3:], rc)
                                          + red.eta @ z["ref"][:, ci, :]).tolist(),
                          "rotation": (red.q_c[:, 3:] + red.eta @ z["rot"][:, ci, :]).tolist()})
    # fans, boards and other mass-only parts: the rigid motion that best follows
    # the surface they sit on
    for rd in meta.get("riders", []):
        on = z["rider_nodes"][rd["start"]:rd["start"] + rd["count"]]
        x = rig.nodes[on]
        c = x.mean(axis=0)
        u = shapes[:, on, :]                                   # (modes, k, 3)
        if len(on) >= 3:
            A = np.zeros((len(on), 3, 6))
            A[:, :, :3] = np.eye(3)
            A[:, :, 3:] = -_skew(x - c)                        # u = t + w x r
            sol = u.reshape(len(u), -1) @ np.linalg.pinv(A.reshape(-1, 6)).T
        else:
            sol = np.concatenate([u.mean(axis=1), np.zeros((len(u), 3))], axis=1)
        rigid.append({"name": "", "kind": "mass", "part_ids": [rd["part_id"]], "center": c.tolist(),
                      "translation": sol[:, :3].tolist(), "rotation": sol[:, 3:].tolist()})
    np.savez_compressed(os.path.join(workdir, "modes.npz"), nodes=z["nodes"], tris=z["tris"],
                        tri_body=z["tri_body"], shapes=shapes.astype(np.float32))

    shown = {k: v for k, v in params.items()}
    result = {
        "mass_g": meta["mass_g"],
        "mass_breakdown_g": meta["mass_breakdown_g"],
        "n_nodes": meta["n_nodes"],
        "bodies": meta["bodies"],
        "joints": meta["joints"],
        "modes": modes,
        "frf": {"freq_hz": f.tolist(), **{k: v.tolist() for k, v in frf.items()}},
        # what Klipper's SHAPER_CALIBRATE would suggest if it measured this response
        "shaper": {k: recommend(f, klipper_power(f, v)) for k, v in frf.items()},
        "sensor": rig.sensor,
        "frf_sensor": {k: v.tolist() for k, v in frf_sensor.items()} if frf_sensor else None,
        "shaper_sensor": {k: recommend(f, klipper_power(f, v)) for k, v in frf_sensor.items()}
        if frf_sensor else None,
        "rigid": rigid,
        "frame": {**frame.to_json(), "travel": rig.dirs["y"].tolist()},
        "gantry": gantry.to_json() if gantry else None,
        "nozzle": meta["nozzle"],
        "warnings": rig.feats["warnings"] + meta["warnings"] + warnings,
        "params": shown,
        "key": full_key(setup, profile),
        "base_key": meta["key"],
        "timing_s": {**meta["timing_s"], "resolve": round(time.time() - t0, 2)},
    }
    with open(os.path.join(workdir, "results.json"), "w") as fh:
        json.dump(result, fh)
    return result


def analyze(parts: list[Part], setup: dict, workdir: str, cache_dir: str | None = None,
            progress=lambda m: None, profile: dict | None = None) -> dict:
    """Mesh, solve and post-process. Writes results.json and modes.npz into workdir."""
    feats = detect_features(parts, setup)
    solve_base(parts, setup, workdir, cache_dir, progress, feats, profile)
    return resolve(parts, setup, workdir, cache_dir, progress, profile, feats)
