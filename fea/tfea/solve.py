"""Write the CalculiX input deck, run the modal analysis and read the results back."""
from __future__ import annotations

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
    nozzle: int
    out_nodes: np.ndarray       # zero-based mesh nodes written to the .frd


# Stiff enough that the rail block does not move, soft enough that the force and
# moment it takes can still be read from its displacement.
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
    nset("NPROBE", ref + rot + [nozzle])

    lines += ["*STEP", "*FREQUENCY", f"{n_modes}",
              "*NODE FILE, NSET=NOUT", "U", "*NODE PRINT, NSET=NPROBE", "U"]
    for bi, _ in live_bodies:
        lines += [f"*EL PRINT, ELSET=B{bi}, TOTALS=ONLY", "ELSE"]
    lines.append("*END STEP")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return Layout(n_mesh, ref, rot, hold, nozzle, out)


def run_ccx(workdir: str, job: str = "model", threads: int | None = None, progress=lambda m: None):
    exe = shutil.which("ccx") or shutil.which("ccx_2.21") or shutil.which("ccx_static")
    if exe is None:
        raise RuntimeError("CalculiX (ccx) is not installed or not on PATH")
    n = str(threads or os.cpu_count() or 1)
    # The multithreaded SPOOLES factorisation is not reproducible: the same deck gives
    # slightly different eigenvalues from run to run and occasionally badly wrong mode
    # shapes. Assembly and stress recovery are fine in parallel; the solver runs serial.
    env = dict(os.environ, OMP_NUM_THREADS=n, CCX_NPROC_STIFFNESS=n, CCX_NPROC_EQUATION_SOLVER="1")
    progress("solving (CalculiX)")
    with open(os.path.join(workdir, "ccx.log"), "w") as log:
        proc = subprocess.run([exe, "-i", job], cwd=workdir, stdout=log, stderr=subprocess.STDOUT, env=env)
    if proc.returncode != 0 or not os.path.exists(os.path.join(workdir, job + ".frd")):
        with open(os.path.join(workdir, "ccx.log")) as log:
            tail = "".join(log.readlines()[-25:])
        raise RuntimeError(f"CalculiX failed:\n{tail}")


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
