"""Write the CalculiX input deck, run the modal analysis and read the results back."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass

import numpy as np

from .classify import MATERIALS
from .model import Model

# gmsh -> Abaqus/CalculiX node order for 10-node tets (last two mid-edge nodes swap)
_TET10 = [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]


@dataclass
class Layout:
    """Where the extra (non-mesh) nodes of the deck ended up. Node ids are 1-based."""
    n_mesh: int
    ref: list[int]              # per cluster
    rot: list[int]              # per cluster
    hold: list[tuple[int, int, float]]   # springs clamping the rail block: (node, dof 0..2, k)
    joint_springs: list[tuple[int, int, np.ndarray, float, int]]   # (node a, node b, direction, k, joint)
    nozzle: int
    out_nodes: np.ndarray       # zero-based mesh nodes written to the .frd


# Stiff enough that the rail block does not move, soft enough that the force and
# moment it takes can still be read from its displacement.
_SPRING_LEN = 10.0   # mm between the two nodes of a joint spring
HOLD_K = 1.0e9       # N/mm
HOLD_KR = 1.0e12     # N mm/rad


def write_deck(model: Model, path: str, n_modes: int, materials: dict = MATERIALS) -> Layout:
    """Modal analysis of the toolhead with its rail block clamped.

    Belts, rail bearing and gantry are not in this model: they are added
    afterwards (reduce.py), which is exact and makes them cheap to change.
    """
    nodes = model.nodes
    n_mesh = len(nodes)
    extra: list[np.ndarray] = []

    def add(xyz) -> int:
        extra.append(np.asarray(xyz, dtype=float))
        return n_mesh + len(extra)   # 1-based id

    lines: list[str] = ["*HEADING", "tfea toolhead modal model (mm, tonne, s)"]
    ref, rot, cl_sets, mass_elems = [], [], [], []
    for c in model.clusters:
        ref.append(add(c.com))
        rot.append(add(c.com))
        ids = [int(i) + 1 for i in c.nodes]
        for xyz, m in c.point_masses:
            nid = add(xyz)
            ids.append(nid)
            mass_elems.append((nid, m))
        cl_sets.append(ids)
    if model.nozzle_cluster is not None:
        nozzle = add(model.nozzle)
        cl_sets[model.nozzle_cluster].append(nozzle)
    else:
        nozzle = model.nozzle_node + 1
    ci = model.carriage
    hold = [(ref[ci], d, HOLD_K) for d in range(3)] + [(rot[ci], d, HOLD_KR) for d in range(3)]

    # Screw joints: springs spread over the pressed area. Each spring joins a node
    # on one rigid patch to a node on the other, set apart along the spring's
    # direction, so it reads exactly the relative movement at the interface.
    joint_springs = []
    for ji, j in enumerate(model.joints):
        t1 = np.cross(j.axis, [1.0, 0.0, 0.0] if abs(j.axis[0]) < 0.9 else [0.0, 1.0, 0.0])
        t1 /= np.linalg.norm(t1)
        t2 = np.cross(j.axis, t1)
        re = j.radius / np.sqrt(2)      # four points at this radius tilt and twist like a full disc
        todo = [(j.point, j.axis, j.k_bolt)]
        for off in (re * t1, -re * t1, re * t2, -re * t2):
            todo += [(j.point + off, j.axis, j.k_contact / 4), (j.point + off, t1, j.k_shear / 4),
                     (j.point + off, t2, j.k_shear / 4)]
        for x, d, kk in todo:
            na, nb = add(x), add(x + _SPRING_LEN * d)
            cl_sets[j.a].append(na)
            cl_sets[j.b].append(nb)
            joint_springs.append((na, nb, d, kk, ji))

    allnodes = np.vstack([nodes] + [e[None, :] for e in extra]) if extra else nodes
    lines.append("*NODE, NSET=NALL")
    lines += [f"{i + 1},{x:.6f},{y:.6f},{z:.6f}" for i, (x, y, z) in enumerate(allnodes)]

    eid = 0
    live_bodies = [(bi, b) for bi, b in enumerate(model.bodies) if bi not in model.dropped]
    for bi, b in live_bodies:
        lines.append(f"*ELEMENT, TYPE={b.etype}, ELSET=B{bi}")
        conn = (b.elems[:, _TET10] if b.etype == "C3D10" else b.elems) + 1
        for row in conn:
            eid += 1
            lines.append(f"{eid}," + ",".join(map(str, row)))
        E, nu, _ = materials[b.material]
        lines += [f"*MATERIAL, NAME=M{bi}", "*ELASTIC", f"{E},{nu}", "*DENSITY", f"{b.density:.6e}",
                  f"*SOLID SECTION, ELSET=B{bi}, MATERIAL=M{bi}"]

    # point masses: rigid-body inertia points and screws
    for k, (nid, m) in enumerate(mass_elems):
        eid += 1
        lines += [f"*ELEMENT, TYPE=MASS, ELSET=PM{k}", f"{eid},{nid}", f"*MASS, ELSET=PM{k}", f"{m:.6e}"]
    # non-structural masses spread over the nodes they sit on
    for k, (_, idx, m) in enumerate(model.smeared):
        lines.append(f"*ELEMENT, TYPE=MASS, ELSET=SM{k}")
        for i in idx:
            eid += 1
            lines.append(f"{eid},{int(i) + 1}")
        lines += [f"*MASS, ELSET=SM{k}", f"{m:.6e}"]
    for k, (nid, d, kk) in enumerate(hold):
        eid += 1
        lines += [f"*ELEMENT, TYPE=SPRING1, ELSET=HS{k}", f"{eid},{nid}",
                  f"*SPRING, ELSET=HS{k}", f"{d + 1}", f"{kk:.6e}"]

    for k, (na, nb, _, kk, _) in enumerate(joint_springs):
        eid += 1
        lines += [f"*ELEMENT, TYPE=SPRINGA, ELSET=JS{k}", f"{eid},{na},{nb}",
                  f"*SPRING, ELSET=JS{k}", "", f"{kk:.6e}"]

    def nset(name, ids):
        lines.append(f"*NSET, NSET={name}")
        ids = list(ids)
        for i in range(0, len(ids), 12):
            lines.append(",".join(map(str, ids[i:i + 12])))

    for cj, ids in enumerate(cl_sets):
        nset(f"C{cj}", ids)
        lines.append(f"*RIGID BODY, NSET=C{cj}, REF NODE={ref[cj]}, ROT NODE={rot[cj]}")

    out = np.unique(np.concatenate([b.surf_tris.ravel() for _, b in live_bodies]))
    nset("NOUT", (out + 1).tolist())
    nset("NPROBE", ref + rot + [nozzle] + [n for sp in joint_springs for n in sp[:2]])

    lines += ["*STEP", "*FREQUENCY", f"{n_modes}",
              "*NODE FILE, NSET=NOUT", "U", "*NODE PRINT, NSET=NPROBE", "U"]
    for bi, _ in live_bodies:
        lines += [f"*EL PRINT, ELSET=B{bi}, TOTALS=ONLY", "ELSE"]
    lines.append("*END STEP")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return Layout(n_mesh, ref, rot, hold, joint_springs, nozzle, out)


def run_ccx(workdir: str, job: str = "model", threads: int | None = None, progress=lambda m: None):
    exe = shutil.which("ccx") or shutil.which("ccx_2.21") or shutil.which("ccx_static")
    if exe is None:
        raise RuntimeError("CalculiX (ccx) is not installed or not on PATH")
    n = str(threads or os.cpu_count() or 1)
    # The multithreaded SPOOLES factorisation is not reproducible: the same deck gives
    # slightly different eigenvalues from run to run and occasionally badly wrong mode
    # shapes. Assembly and stress recovery are fine in parallel; the solver runs serial.
    env = dict(os.environ, OMP_NUM_THREADS=n, CCX_NPROC_STIFFNESS=n, CCX_NPROC_EQUATION_SOLVER="1")
    # the same deck, already solved (a run that failed later on): keep that solve
    stamp, deck = os.path.join(workdir, job + ".solved"), os.path.join(workdir, job + ".inp")
    with open(deck, "rb") as f:
        digest = hashlib.sha1(f.read()).hexdigest()
    if os.path.exists(stamp) and open(stamp).read() == digest and os.path.exists(os.path.join(workdir, job + ".frd")):
        return
    watch = getattr(progress, "watch", lambda path: None)
    watch(os.path.join(workdir, "ccx.log"))
    progress(f"solving (CalculiX, {n} threads): its output is under Console output")
    with open(os.path.join(workdir, "ccx.log"), "w") as log:
        proc = subprocess.run([exe, "-i", job], cwd=workdir, stdout=log, stderr=subprocess.STDOUT, env=env)
    watch(None)
    if proc.returncode != 0 or not os.path.exists(os.path.join(workdir, job + ".frd")):
        with open(os.path.join(workdir, "ccx.log")) as log:
            tail = "".join(log.readlines()[-25:])
        raise RuntimeError(f"CalculiX failed:\n{tail}")
    with open(stamp, "w") as f:
        f.write(digest)


def _fits_in_memory(deck_bytes: int) -> int:
    """How many solves fit in the memory that is free. One needs about what the
    main solve needed, or failing that some 140 times the size of its input file."""
    try:
        import resource
        need = max(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024.0, 140.0 * deck_bytes)
        with open("/proc/meminfo") as f:
            free = next(float(ln.split()[1]) * 1024.0 for ln in f if ln.startswith("MemAvailable"))
        return max(1, int(0.8 * free / need)) if need > 0 else 1
    except Exception:
        return 1


def run_static_cases(workdir: str, cases: list[list[tuple[int, np.ndarray]]], job: str = "model",
                     progress=lambda m: None) -> list[str]:
    """Static solves of the same model, one per load case, side by side.

    A case is a list of (node id, force vector). Returns the job name of each
    case; its .dat and .frd hold the same output as a mode of the main solve.
    CalculiX factorises again for every step, so separate processes on separate
    cores are the quick way to do several.
    """
    exe = shutil.which("ccx") or shutil.which("ccx_2.21") or shutil.which("ccx_static")
    with open(os.path.join(workdir, job + ".inp")) as f:
        deck = f.read()
    deck = deck[:deck.index("*STEP")]
    names = []
    for ci, case in enumerate(cases):
        lines = ["*STEP", "*STATIC", "*CLOAD"]
        for nid, force in case:
            lines += [f"{nid},{d + 1},{force[d]:.9e}" for d in range(3) if force[d] != 0.0]
        lines += ["*NODE FILE, NSET=NOUT", "U", "*NODE PRINT, NSET=NPROBE", "U", "*END STEP"]
        names.append(f"{job}_s{ci}")
        with open(os.path.join(workdir, names[-1] + ".inp"), "w") as f:
            f.write(deck + "\n".join(lines) + "\n")
    env = dict(os.environ, OMP_NUM_THREADS="1", CCX_NPROC_STIFFNESS="1", CCX_NPROC_EQUATION_SOLVER="1")
    # As many side by side as there are cores and memory for: each needs about
    # what the main solve needed, and running out gets a solve killed.
    width = max(1, min(len(names), (os.cpu_count() or 2) - 1, _fits_in_memory(len(deck))))
    todo, live, done = list(names), [], 0
    while todo or live:
        while todo and len(live) < width:
            name = todo.pop(0)
            log = open(os.path.join(workdir, name + ".log"), "w")
            live.append((name, log, subprocess.Popen([exe, "-i", name], cwd=workdir, stdout=log,
                                                     stderr=subprocess.STDOUT, env=env)))
        name, log, proc = live.pop(0)
        code = proc.wait()
        log.close()
        if code < 0 and width > 1:
            # killed, most likely for memory: the rest one at a time
            for other, lg, pr in live:
                pr.kill()
                pr.wait()
                lg.close()
                todo.insert(0, other)
            todo.insert(0, name)
            live, width = [], 1
            continue
        done += 1
        progress(f"joint flexing shapes: {done} of {len(names)}")
        if code != 0 or not os.path.exists(os.path.join(workdir, name + ".frd")):
            for _, lg, pr in live:
                pr.kill()
                lg.close()
            raise RuntimeError(f"CalculiX failed on a static load case (see {name}.log)")
    for name in names:
        os.remove(os.path.join(workdir, name + ".inp"))
    return names


_FLOAT = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"


def parse_dat(path: str, n_bodies: int):
    """Frequencies, participation factors, probe displacements and per-body strain energy."""
    with open(path) as f:
        text = f.read()
    lines = text.splitlines()
    freqs, part, probes, energy = [], [], [], []
    i = 0
    section = None
    cur_probe, cur_energy = None, None
    while i < len(lines):
        ln = lines[i]
        up = ln.upper()
        if "E I G E N V A L U E   O U T P U T" in up:
            section = "eig"
        elif "P A R T I C I P A T I O N   F A C T O R S" in up:
            section = "part"
        elif "E F F E C T I V E   M O D A L   M A S S" in up:
            section = None
        elif up.strip().startswith("DISPLACEMENTS"):
            section = "disp"
            cur_probe = {}
            probes.append(cur_probe)
        elif "INTERNAL ENERGY" in up and "TOTAL" in up:
            section = "ener"
            m = re.search(r"SET\s+(\S+)", up)
            name = m.group(1) if m else ""
            if cur_energy is None or name in cur_energy:
                cur_energy = {}
                energy.append(cur_energy)
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            cur_energy[name] = float(lines[j].split()[0])
            i = j
        else:
            nums = ln.split()
            if section == "eig" and len(nums) >= 4 and nums[0].isdigit():
                freqs.append(float(nums[3]))
            elif section == "part" and len(nums) >= 7 and nums[0].isdigit():
                part.append([float(x) for x in nums[1:7]])
            elif section == "disp" and len(nums) == 4 and nums[0].isdigit():
                cur_probe[int(nums[0])] = [float(x) for x in nums[1:4]]
        i += 1
    return np.array(freqs), np.array(part), probes, energy


def parse_frd_modes(path: str, node_ids: np.ndarray) -> np.ndarray:
    """Displacement results of every mode for the given (1-based, sorted) node ids.

    Returns an array (n_modes, len(node_ids), 3).
    """
    index = {int(n): k for k, n in enumerate(node_ids)}
    modes, cur = [], None
    with open(path) as f:
        in_disp = False
        for ln in f:
            if ln.startswith(" -4"):
                in_disp = ln[5:9] == "DISP"
                if in_disp:
                    cur = np.zeros((len(node_ids), 3))
                    modes.append(cur)
            elif in_disp and ln.startswith(" -1"):
                k = index.get(int(ln[3:13]))
                if k is not None:
                    cur[k] = (float(ln[13:25]), float(ln[25:37]), float(ln[37:49]))
            elif ln.startswith(" -3"):
                in_disp = False
    return np.array(modes)
