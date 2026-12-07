"""Assemble the finite element model: meshed bodies, rigid clusters, masses, supports."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field

import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from scipy.spatial import cKDTree

from .cad import Part
from .classify import Role, materials_for, part_mass_g
from .detect import Fastener, RailFrame, shape_distance
from .cad import tessellate
from .mesh import Mesh, mesh_shape, voxel_mesh

G_TO_T = 1e-6   # grams -> tonnes (mm, tonne, s, N, MPa unit system)


@dataclass
class Body:
    part_id: int
    name: str
    material: str
    density: float           # tonne/mm^3, already scaled for un-meshed solids
    node0: int               # offset of this body's nodes in the global array
    n_nodes: int
    elems: np.ndarray        # global zero-based node indices
    etype: str               # CalculiX element type
    surf_tris: np.ndarray    # global zero-based corner node indices
    mass: float              # tonne


@dataclass
class Cluster:
    """A set of nodes constrained to move as one rigid body."""
    name: str
    kind: str                           # carriage | rigid | bolt | bond | patch
    nodes: np.ndarray                   # global mesh node indices
    part_ids: list[int]
    point_masses: list[tuple[np.ndarray, float]] = field(default_factory=list)  # (xyz, tonne)
    com: np.ndarray | None = None
    mass: float = 0.0


@dataclass
class Joint:
    """One interface a screw presses together: springs between two rigid clusters."""
    a: int                     # cluster indices
    b: int
    point: np.ndarray          # on the screw axis, at the interface
    axis: np.ndarray
    radius: float              # mm: how far out the faces are pressed together
    k_contact: float           # N/mm: the clamped plastic, squeezed along the screw
    k_shear: float             # N/mm: the same plastic, sheared
    k_bolt: float              # N/mm: the screw stretching
    name: str


STEEL_E = 193000.0     # MPa, A2 stainless


@dataclass
class Model:
    nodes: np.ndarray
    bodies: list[Body]
    clusters: list[Cluster]
    smeared: list[tuple[int, np.ndarray, float]]     # (part_id, node indices, tonne per node)
    nozzle: np.ndarray
    nozzle_cluster: int | None
    nozzle_node: int | None                          # mesh node if the nozzle is on a meshed body
    warnings: list[str]
    total_mass: float                                # tonne
    dropped: set[int] = field(default_factory=set)   # bodies left out (not connected)
    carriage: int = 0                                # cluster index of the rail block
    joints: list[Joint] = field(default_factory=list)


def _pm_items(members: list[int], n_g: int) -> list[int]:
    """Which member each of a cluster's point masses came from (6 per rigid group, 1 per screw)."""
    out = []
    for i in members:
        out += [i] * (6 if i < n_g else 1)
    return out


def _joint(f, a: int, b: int, t: float, params: dict, reach: list[float], halves, name: str) -> Joint:
    """Springs for one interface of a screw joint.

    The joint is as stiff as the two parts glued together over the area the
    screw presses on, plus the screw itself in tension. That area starts as the
    footprint of the head and widens at 30 degrees with depth (the pressure cone
    of bolted-joint design, VDI 2230), but no further than the faces really
    touch. `halves` are (modulus, length) of the plastic either side.
    """
    r0 = f.head_radius + params["clamp_margin"]
    depth = max(0.0, min(t - f.diameter, f.length - t))
    cone = r0 + np.tan(np.radians(params["clamp_cone_deg"])) * depth
    r = min(cone, max(r0, float(np.percentile(reach, 90)))) if reach else r0
    area = np.pi * (r * r - (f.diameter / 2) ** 2)
    flex = sum(max(length, 0.5) / (E * area) for E, length in halves)
    k_contact = 1.0 / flex
    grip = max(f.length - f.diameter, f.diameter)                   # between head and thread
    k_bolt = STEEL_E * np.pi / 4 * (0.84 * f.diameter) ** 2 / grip    # tensile stress area
    return Joint(a, b, f.head + t * f.axis, f.axis, r, k_contact, k_contact / 2.7, k_bolt, name)


def _solids(shape):
    out = []
    ex = TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        g = GProp_GProps()
        BRepGProp.VolumeProperties_s(ex.Current(), g)
        out.append((g.Mass(), ex.Current()))
        ex.Next()
    return sorted(out, key=lambda s: -s[0])


MESH_VERSION = "4"   # bump to invalidate cached meshes when meshing changes


def _shape_key(shape, size: float) -> str:
    """Fingerprint of a solid's geometry in place.

    An unchanged part gets the same key in every upload, so design variants
    reuse its mesh: faster, and the comparison is not blurred by mesh noise.
    """
    g, s = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    BRepGProp.SurfaceProperties_s(shape, s)
    c, m = g.CentreOfMass(), g.MatrixOfInertia()
    n_faces = 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        n_faces += 1
        ex.Next()
    sig = [f"{g.Mass():.2f}", f"{s.Mass():.2f}", f"{c.X():.3f}", f"{c.Y():.3f}", f"{c.Z():.3f}", str(n_faces),
           f"{size}", MESH_VERSION] + [f"{m.Value(i, j):.4g}" for i in (1, 2, 3) for j in (1, 2, 3)]
    return hashlib.sha1("|".join(sig).encode()).hexdigest()[:20]


def _cached_mesh(shape, size: float, cache_dir: str | None) -> tuple[Mesh, bool]:
    """Mesh a solid. Returns the mesh and whether the brick fallback was needed."""
    path = None
    if cache_dir is not None:
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, _shape_key(shape, size) + "-m3.npz")
        if os.path.exists(path):
            d = np.load(path)
            m = Mesh(d["nodes"], d["elems"], d["surf_tris"], str(d["etype"]))
            return m, m.etype != "C3D10"
    try:
        m = mesh_shape(shape, size)
    except RuntimeError:
        verts, tris = tessellate(shape)
        m = voxel_mesh(verts, tris, min(1.25, size / 3))
    if path is not None:
        np.savez_compressed(path, nodes=m.nodes, elems=m.elems, surf_tris=m.surf_tris, etype=m.etype)
    return m, m.etype != "C3D10"


def sample_surface(part: Part, spacing: float = 0.8, seed: int = 0) -> np.ndarray:
    """Points spread over a part's surface (tessellation vertices plus area-weighted fill)."""
    v, t = part.verts.astype(float), part.tris
    if len(t) == 0:
        return v
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    n = int(min(area.sum() / spacing ** 2, 40000))
    if n <= 0 or area.sum() <= 0:
        return v
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(t), size=n, p=area / area.sum())
    r1, r2 = np.sqrt(rng.random(n)), rng.random(n)
    pts = ((1 - r1)[:, None] * a[idx] + (r1 * (1 - r2))[:, None] * b[idx] + (r1 * r2)[:, None] * c[idx])
    return np.vstack([v, pts])


class _UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a, b):
        self.p[self.find(b)] = self.find(a)


def _inertia_points(mass: float, com: np.ndarray, inertia: np.ndarray):
    """Six point masses reproducing a rigid body's mass, COM and inertia tensor."""
    w, v = np.linalg.eigh(inertia)
    pts = []
    for i in range(3):
        j, k = (i + 1) % 3, (i + 2) % 3
        a2 = max(1.5 * (w[j] + w[k] - w[i]) / mass, 0.0)
        a = np.sqrt(a2)
        pts += [(com + a * v[:, i], mass / 6), (com - a * v[:, i], mass / 6)]
    return pts


def build_model(parts: list[Part], roles: dict[int, Role], fasteners: list[Fastener],
                frame: RailFrame, nozzle: np.ndarray, params: dict,
                cache_dir: str | None = None, progress=lambda msg: None) -> Model:
    warnings: list[str] = []
    by_id = {p.id: p for p in parts}
    materials = materials_for(params)

    # group volumes, for groups with a known total mass
    group_vol: dict[str, float] = {}
    for p in parts:
        r = roles[p.id]
        if r.group:
            group_vol[r.group] = group_vol.get(r.group, 0.0) + p.volume

    def mass_t(pid: int) -> float:
        r = roles[pid]
        return part_mass_g(by_id[pid], r, group_vol.get(r.group), materials) * G_TO_T

    # ---- meshed bodies -------------------------------------------------
    bodies: list[Body] = []
    node_chunks, n_total = [], 0
    to_smear: list[int] = []
    n_mesh, i_mesh = sum(roles[p.id].role == "mesh" for p in parts), 0
    for p in parts:
        r = roles[p.id]
        if r.role != "mesh":
            continue
        i_mesh += 1
        progress(f"meshing part {i_mesh} of {n_mesh}: {p.name}")
        solids = _solids(p.shape)
        keep = [s for v, s in solids if v >= 0.15 * solids[0][0]]
        meshed_vol = 0.0
        first = len(bodies)
        for si, solid in enumerate(keep):
            try:
                m, fallback = _cached_mesh(solid, params["mesh_size"], cache_dir)
            except RuntimeError as e:
                warnings.append(f"{p.name}: could not mesh solid {si + 1} ({e})")
                continue
            if fallback:
                warnings.append(f"{p.name}: the CAD surfaces overlap or self-intersect, so it was "
                                f"meshed with bricks instead of following the surface exactly")
            meshed_vol += m.volume
            E, nu, rho = materials[r.material]
            name = p.name if len(keep) == 1 else f"{p.name} [{si + 1}]"
            bodies.append(Body(p.id, name, r.material, rho * 1e-9, n_total, len(m.nodes),
                               m.elems + n_total, m.etype, m.surf_tris + n_total, m.volume))
            node_chunks.append(m.nodes)
            n_total += len(m.nodes)
        if meshed_vol == 0.0:
            warnings.append(f"{p.name}: meshing failed, carried as mass only")
            to_smear.append(p.id)
            continue
        # mass of solids we did not mesh is folded into the density
        scale = p.volume / meshed_vol
        for b in bodies[first:]:
            b.density *= scale
            b.mass = b.density * b.mass   # mass held the meshed volume until now
    if not bodies:
        raise ValueError("no parts to mesh: nothing is classified as a structural part")
    nodes = np.vstack(node_chunks)
    body_of = np.empty(len(nodes), dtype=np.int32)
    for bi, b in enumerate(bodies):
        body_of[b.node0:b.node0 + b.n_nodes] = bi
    tree = cKDTree(nodes)

    # ---- rigid groups and fasteners -> clusters --------------------------
    groups: dict[str, list[int]] = {}
    for p in parts:
        r = roles[p.id]
        if r.role in ("rigid", "carriage"):
            groups.setdefault(r.group or f"{p.full_name}#{p.id}", []).append(p.id)
    group_names = list(groups)
    n_g = len(group_names)
    items = n_g + len(fasteners)
    uf = _UnionFind(items)
    item_group = {i: i for i in range(n_g)}     # root item -> rigid group index it contains

    def group_of(i):
        return item_group.get(uf.find(i))

    def try_union(a, b) -> bool:
        ga, gb = group_of(a), group_of(b)
        if ga is not None and gb is not None and ga != gb:
            return False
        uf.union(a, b)
        g = ga if ga is not None else gb
        if g is not None:
            item_group[uf.find(a)] = g
        return True

    progress("finding what each screw clamps")
    face_tol = 0.4 * params["mesh_size"]   # nodes on two touching faces are this close
    clamp_nodes: list[np.ndarray] = []
    soft = params.get("joints", "soft") != "rigid"
    face_reach: dict[tuple[int, int, int], list[float]] = {}
    for fi, f in enumerate(fasteners):
        radius = f.head_radius + params["clamp_margin"]
        mid = (f.head + f.tip) / 2
        cand = np.array(tree.query_ball_point(mid, f.length / 2 + radius + 1.0), dtype=np.int64)
        if len(cand):
            v = nodes[cand] - f.head
            t = v @ f.axis
            rad = np.linalg.norm(v - np.outer(t, f.axis), axis=1)
            # start just under the top of the head so a part resting on the head is not caught
            inside = (t > 0.3) & (t < f.length + 0.3)
            core = inside & (rad <= radius)
            # Preload also presses the clamped parts' mating faces together over a
            # zone that widens away from the head and the thread (the pressure cone
            # of bolted-joint design). Tie the faces there, not the material between.
            cone = radius + np.tan(np.radians(params["clamp_cone_deg"])) * np.clip(
                np.minimum(t - f.diameter, f.length - t), 0.0, None)   # head is about one diameter tall
            stack = np.unique(body_of[cand[core]])
            ring = np.nonzero(inside & ~core & (rad <= cone) & np.isin(body_of[cand], stack))[0]
            facing = np.zeros(len(cand), dtype=bool)
            for j, near in zip(ring, tree.query_ball_point(nodes[cand[ring]], face_tol)):
                other = body_of[near]
                facing[j] = bool(np.any((other != body_of[cand[j]]) & np.isin(other, stack)))
            # how far out each pair of clamped parts really faces each other
            for j in np.nonzero(facing)[0]:
                near = tree.query_ball_point(nodes[cand[j]], face_tol)
                for ob in set(body_of[near].tolist()) - {int(body_of[cand[j]])}:
                    key = (fi, min(int(body_of[cand[j]]), ob), max(int(body_of[cand[j]]), ob))
                    face_reach.setdefault(key, []).append(float(rad[j]))
            cand = cand[core] if soft else cand[core | facing]
        clamp_nodes.append(cand)
        fp = by_id[f.part_id]
        touching = []
        for gi, gname in enumerate(group_names):
            d = min(shape_distance(fp, by_id[pid]) for pid in groups[gname])
            if d <= 0.3:
                gverts = np.vstack([by_id[pid].verts for pid in groups[gname]])
                touching.append((np.linalg.norm(gverts - f.tip, axis=1).min(), gi))
        if touching:
            touching.sort()
            if len(touching) > 1:
                warnings.append(f"{fp.name} touches {len(touching)} rigid components; "
                                f"attached to {group_names[touching[0][1]].split('/')[-1]} only")
            try_union(touching[0][1], n_g + fi)

    owner = np.full(len(nodes), -1, dtype=np.int64)   # item claiming each node
    for fi, cand in enumerate(clamp_nodes):
        item = n_g + fi
        for other in np.unique(owner[cand][owner[cand] >= 0]):
            try_union(int(other), item)
        free = cand[owner[cand] < 0]
        owner[free] = item

    # rigid groups no screw reaches: hold them by the faces they sit on
    surf_cache: dict[int, np.ndarray] = {}

    def contact_nodes(pids, tol):
        found = []
        for pid in pids:
            if pid not in surf_cache:
                surf_cache[pid] = sample_surface(by_id[pid])
            pts = surf_cache[pid]
            if len(pts) == 0:
                continue
            d, _ = cKDTree(pts).query(nodes, distance_upper_bound=tol)
            found.append(np.nonzero(np.isfinite(d))[0])
        return np.unique(np.concatenate(found)) if found else np.zeros(0, dtype=np.int64)

    roots_with_nodes = {uf.find(int(o)) for o in np.unique(owner[owner >= 0])}
    for gi, gname in enumerate(group_names):
        if uf.find(gi) in roots_with_nodes:
            continue
        cn = contact_nodes(groups[gname], params["contact_tol"])
        cn = cn[owner[cn] < 0]
        if len(cn) >= 3:
            owner[cn] = gi
            roots_with_nodes.add(uf.find(gi))
            warnings.append(f"{gname.split('/')[-1]}: no screws found, bonded where it touches other parts")

    root_items: dict[int, list[int]] = {}
    for i in range(items):
        root_items.setdefault(uf.find(i), []).append(i)
    owner_root = np.array([uf.find(int(o)) if o >= 0 else -1 for o in owner])

    clusters: list[Cluster] = []
    members_of: list[list[int]] = []
    for root, members in root_items.items():
        cl_nodes = np.nonzero(owner_root == root)[0]
        pids, pms, kind, name = [], [], "bolt", ""
        for i in members:
            if i < n_g:
                gname = group_names[i]
                gp = groups[gname]
                pids += gp
                m = sum(mass_t(pid) for pid in gp)
                com = sum(mass_t(pid) * by_id[pid].com for pid in gp) / m
                inertia = np.zeros((3, 3))
                for pid in gp:
                    part = by_id[pid]
                    rho = mass_t(pid) / part.volume
                    d = part.com - com
                    inertia += rho * part.inertia + mass_t(pid) * ((d @ d) * np.eye(3) - np.outer(d, d))
                pms += _inertia_points(m, com, inertia)
                kind = roles[gp[0]].role
                name = gname.split("/")[-1].split("#")[0]
            else:
                f = fasteners[i - n_g]
                pids.append(f.part_id)
                pms.append((by_id[f.part_id].com, mass_t(f.part_id)))
        # A rigid cluster needs three nodes that are not in a line, or it can spin freely.
        # A lone screw inside a single part joins nothing, so it is only mass.
        usable = len(cl_nodes) >= 3
        if usable:
            sv = np.linalg.svd(nodes[cl_nodes] - nodes[cl_nodes].mean(axis=0), compute_uv=False)
            usable = sv[1] > 0.3
        if usable and kind == "bolt" and len(np.unique(body_of[cl_nodes])) < 2:
            usable = False
        if not usable:
            to_smear += pids
            owner_root[cl_nodes] = -1
            if kind != "bolt":
                warnings.append(f"{name}: not attached to any meshed part, carried as mass only")
            continue
        if not name:
            name = by_id[pids[0]].name
        clusters.append(Cluster(name, kind, cl_nodes, pids, pms))
        members_of.append(members)

    # ---- make sure every body is held -----------------------------------
    carriage = [i for i, c in enumerate(clusters) if c.kind == "carriage"]
    if not carriage:
        raise ValueError("no rail carriage block is attached to the meshed parts: "
                         "mark the part that rides on the rail as 'carriage'")
    cluster_of = np.full(len(nodes), -1, dtype=np.int64)
    for ci, c in enumerate(clusters):
        cluster_of[c.nodes] = ci

    def anchored_bodies():
        adj: dict[int, set[int]] = {i: set() for i in range(len(bodies))}
        cadj: dict[int, set[int]] = {i: set() for i in range(len(clusters))}
        for ci, c in enumerate(clusters):
            for bi in np.unique(body_of[c.nodes]):
                cadj[ci].add(int(bi))
                adj[int(bi)].add(ci)
        seen_b, seen_c, stack = set(), set(carriage), list(carriage)
        while stack:
            ci = stack.pop()
            for bi in cadj[ci]:
                if bi not in seen_b:
                    seen_b.add(bi)
                    for cj in adj[bi]:
                        if cj not in seen_c:
                            seen_c.add(cj)
                            stack.append(cj)
        return seen_b

    dropped: set[int] = set()
    while True:
        held = anchored_bodies()
        loose = [bi for bi in range(len(bodies)) if bi not in held and bi not in dropped]
        if not loose:
            break
        held_mask = np.isin(body_of, list(held))
        held_idx = np.nonzero(held_mask)[0]
        held_tree = cKDTree(nodes[held_idx])
        progressed = False
        for bi in loose:
            b = bodies[bi]
            own = np.arange(b.node0, b.node0 + b.n_nodes)
            d, j = held_tree.query(nodes[own], distance_upper_bound=params["bond_tol"])
            hit = np.isfinite(d)
            mine, theirs = own[hit], held_idx[j[hit]]
            mine, theirs = mine[cluster_of[mine] < 0], theirs[cluster_of[theirs] < 0]
            if len(mine) >= 3 and len(theirs) >= 3:
                bond = np.unique(np.concatenate([mine, theirs]))
                cluster_of[bond] = len(clusters)
                clusters.append(Cluster(f"bond {b.name}", "bond", bond, []))
                warnings.append(f"{b.name}: no screw holds it; bonded to "
                                f"{bodies[body_of[theirs[0]]].name} where they touch")
                progressed = True
                break   # recompute what is held
        if not progressed:
            for bi in loose:
                dropped.add(bi)
                warnings.append(f"{bodies[bi].name}: not connected to anything, left out "
                                f"({bodies[bi].mass / G_TO_T:.1f} g)")
            break
    # ---- screws as springs ---------------------------------------------------
    # Up to here every screw welds what it passes through into one rigid lump.
    # A real joint gives a little: split each lump into one rigid patch per part
    # and join the patches with springs (see _joint).
    joints: list[Joint] = []
    if soft:
        materials = materials_for(params)
        split: list[Cluster] = []
        for c, members in zip(clusters, members_of + [[]] * (len(clusters) - len(members_of))):
            fast = [i - n_g for i in members if i >= n_g]
            if c.kind == "bond" or not fast:
                split.append(c)
                continue
            own = owner[c.nodes]
            hub = None
            if c.kind != "bolt":
                hub = len(split)
                screws = {fasteners[fi].part_id for fi in fast}
                split.append(Cluster(c.name, c.kind, c.nodes[own < n_g], [pid for pid in c.part_ids if pid not in screws],
                                     [pm for pm, i in zip(c.point_masses, _pm_items(members, n_g)) if i < n_g]))
            for fi in fast:
                f = fasteners[fi]
                mine = c.nodes[own == n_g + fi]
                mine = mine[~np.isin(body_of[mine], list(dropped))]
                t_all = (nodes[mine] - f.head) @ f.axis
                patches = []
                for bi in np.unique(body_of[mine]):
                    sel = body_of[mine] == bi
                    pn, t = mine[sel], t_all[sel]
                    if len(pn) < 3 or np.linalg.svd(nodes[pn] - nodes[pn].mean(axis=0), compute_uv=False)[1] < 0.3:
                        continue
                    patches.append((float(t.mean()), float(t.min()), float(t.max()), int(bi), len(split)))
                    split.append(Cluster(f"{by_id[f.part_id].name} in {bodies[bi].name}", "patch", pn, []))
                patches.sort()
                screw = (by_id[f.part_id].com, mass_t(f.part_id))
                if patches:
                    split[patches[-1][4]].point_masses.append(screw)
                    split[patches[-1][4]].part_ids.append(f.part_id)
                elif hub is not None:
                    split[hub].point_masses.append(screw)
                    split[hub].part_ids.append(f.part_id)
                else:
                    to_smear.append(f.part_id)
                for (ma, lo_a, hi_a, ba, ca), (mb, lo_b, hi_b, bb, cb) in zip(patches, patches[1:]):
                    reach = face_reach.get((fi, min(ba, bb), max(ba, bb)), [])
                    joints.append(_joint(f, ca, cb, (hi_a + lo_b) / 2, params, reach,
                                         [(materials[bodies[ba].material][0], (hi_a - lo_a) / 2),
                                          (materials[bodies[bb].material][0], (hi_b - lo_b) / 2)],
                                         f"{bodies[ba].name} to {bodies[bb].name}"))
                if hub is not None and patches:
                    ma, lo_a, hi_a, ba, ca = patches[-1]
                    joints.append(_joint(f, ca, hub, hi_a, params, [],
                                         [(materials[bodies[ba].material][0], (hi_a - lo_a) / 2)],
                                         f"{bodies[ba].name} to {c.name}"))
        clusters = split
        carriage = [i for i, c in enumerate(clusters) if c.kind == "carriage"]

    # ---- smeared masses ----------------------------------------------------
    progress("placing non-structural masses")
    live = ~np.isin(body_of, list(dropped))
    live_idx = np.nonzero(live)[0]
    live_tree = cKDTree(nodes[live_idx])
    smeared: list[tuple[int, np.ndarray, float]] = []
    for p in parts:
        if roles[p.id].role != "mass" and p.id not in to_smear:
            continue
        m = mass_t(p.id)
        if m <= 0:
            continue
        cn = contact_nodes([p.id], params["mass_tol"])
        cn = cn[live[cn]]
        if len(cn) < 3:
            _, j = live_tree.query(p.com, k=min(12, len(live_idx)))
            cn = live_idx[np.atleast_1d(j)]
        smeared.append((p.id, cn, m / len(cn)))

    # ---- nozzle ------------------------------------------------------------
    nozzle_cluster = None
    best = np.inf
    for ci, c in enumerate(clusters):
        if c.kind != "rigid":
            continue
        for pid in c.part_ids:
            v = by_id[pid].verts
            if len(v):
                d = np.linalg.norm(v - nozzle, axis=1).min()
                if d < best and d < 1.0:
                    best, nozzle_cluster = d, ci
    nozzle_node = None
    if nozzle_cluster is None:
        _, j = live_tree.query(nozzle)
        nozzle_node = int(live_idx[j])
        if np.linalg.norm(nodes[nozzle_node] - nozzle) > 5.0:
            warnings.append("nozzle point is not on a modelled part; using the nearest mesh node")

    for c in clusters:
        c.mass = sum(m for _, m in c.point_masses)
        c.com = (sum(m * x for x, m in c.point_masses) / c.mass) if c.mass > 0 else nodes[c.nodes].mean(axis=0)
    total = (sum(b.mass for bi, b in enumerate(bodies) if bi not in dropped)
             + sum(c.mass for c in clusters) + sum(len(n) * m for _, n, m in smeared))
    return Model(nodes, bodies, clusters, smeared, nozzle, nozzle_cluster,
                 nozzle_node, warnings, total, dropped, carriage=carriage[0], joints=joints)
