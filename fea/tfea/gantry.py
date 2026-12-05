"""The X beam the toolhead's rail is bolted to, reduced to springs at the toolhead.

The beam is not meshed. Its cross-section is read from the CAD (extrusion plus
the rail bolted to it), which gives bending and torsion stiffness; beam theory
turns those and the span into what the rail block feels at its position along
the beam. The gantry's mass and the Y belts complete the picture.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

# E, G (MPa), density (g/cm^3)
ALUMINIUM_6063 = (68900.0, 25800.0, 2.70)
RAIL_STEEL = (205000.0, 79000.0, 7.85)

# 20x20 T-slot extrusion with an MGN12 rail bolted to one face, as computed by
# beam_section() from Misumi HFSB5-2020 and HIWIN MGN12 CAD. Used when the
# uploaded assembly does not include the beam.
PRESET_2020_MGN12 = {"EI_out": 2.08e9, "EI_cross": 7.2e8, "GJ": 2.2e8, "mass_per_mm": 1.21}


@dataclass
class Section:
    """Stiffness of a prismatic beam's cross-section. u, v are the two in-plane axes."""
    EA: float            # N
    EI_u: float          # N mm^2, resists deflection along u
    EI_v: float          # N mm^2, resists deflection along v
    GJ: float            # N mm^2
    centroid: np.ndarray  # (u, v) of the stiffness-weighted centroid, mm
    mass_per_mm: float   # g/mm

    def to_json(self):
        return {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in asdict(self).items()}


def torsion_stiffness(G: np.ndarray, h: float) -> float:
    """GJ of a section given as a grid of shear moduli (0 = no material).

    Solves Prandtl's stress function, div(1/G grad phi) = -2 per unit twist, by
    finite volumes. phi is zero on the outside; enclosed holes are filled with a
    very soft material so phi takes its constant value there by itself.
    """
    solid = G > 0
    outside = ndimage.binary_fill_holes(solid) == 0
    comp = np.where(solid, 1.0 / np.where(solid, G, 1.0), 1.0 / (G[solid].min() * 1e-6))
    idx = -np.ones(G.shape, dtype=np.int64)
    idx[~outside] = np.arange((~outside).sum())
    n = int((~outside).sum())
    rows, cols, vals = [], [], []
    diag = np.zeros(n)
    for axis in (0, 1):
        for shift in (-1, 1):
            nb_idx = np.roll(idx, shift, axis=axis)
            nb_comp = np.roll(comp, shift, axis=axis)
            nb_out = np.roll(outside, shift, axis=axis)
            # the grid is padded, so wrapped-around neighbours are all outside
            me = ~outside
            c = 2 * comp * nb_comp / (comp + nb_comp)
            c = np.where(nb_out, 2 * comp, c)     # the boundary is half a cell away
            i = idx[me]
            diag[i] += c[me]
            inner = me & ~nb_out
            rows.append(idx[inner]); cols.append(nb_idx[inner]); vals.append(-c[inner])
    rows.append(np.arange(n)); cols.append(np.arange(n)); vals.append(diag)
    A = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n)).tocsr()
    phi = spsolve(A, np.full(n, 2.0 * h * h))
    return float(2.0 * phi.sum() * h * h)


def section_from_grid(E: np.ndarray, G: np.ndarray, rho: np.ndarray, h: float, origin=(0.0, 0.0)) -> Section:
    """Section properties from per-cell material grids indexed [u, v]."""
    E = np.pad(E, 1); G = np.pad(G, 1); rho = np.pad(rho, 1)
    u = origin[0] + (np.arange(E.shape[0]) - 0.5) * h
    v = origin[1] + (np.arange(E.shape[1]) - 0.5) * h
    U, V = np.meshgrid(u, v, indexing="ij")
    dA = h * h
    EA = E.sum() * dA
    cu, cv = (E * U).sum() * dA / EA, (E * V).sum() * dA / EA
    # a cell's own second moment (h^2/12) matters for thin walls
    EI_u = (E * ((U - cu) ** 2 + h * h / 12)).sum() * dA
    EI_v = (E * ((V - cv) ** 2 + h * h / 12)).sum() * dA
    return Section(float(EA), float(EI_u), float(EI_v), torsion_stiffness(G, h),
                   np.array([cu, cv]), float(rho.sum() * dA * 1e-3))


def rasterize(shape, station: float, ia: int, lo: np.ndarray, hi: np.ndarray, h: float) -> np.ndarray:
    """Which cells of the cutting plane (normal to global axis ia) are inside the solid."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    iu, iv = [i for i in range(3) if i != ia]
    us = np.arange(lo[iu] + h / 2, hi[iu], h)
    vs = np.arange(lo[iv] + h / 2, hi[iv], h)
    clf = BRepClass3d_SolidClassifier(shape)
    out = np.zeros((len(us), len(vs)), dtype=bool)
    p = [0.0, 0.0, 0.0]
    p[ia] = station
    for i, uu in enumerate(us):
        p[iu] = float(uu)
        for j, vv in enumerate(vs):
            p[iv] = float(vv)
            clf.Perform(gp_Pnt(*p), 1e-4)
            out[i, j] = clf.State() in (TopAbs_IN, TopAbs_ON)
    return out


def beam_section(beam, rail, ia: int, station: float, h: float = 0.25) -> tuple[Section, np.ndarray]:
    """Composite section of the extrusion and the rail bolted to it, cut near `station`.

    Returns the section and the grid origin (global coordinates of cell [0, 0]'s corner).
    The rail is assumed to act together with the extrusion.
    """
    members = [(beam, ALUMINIUM_6063)] + ([(rail, RAIL_STEEL)] if rail is not None else [])
    lo = np.min([p.bbox[0] for p, _ in members], axis=0)
    hi = np.max([p.bbox[1] for p, _ in members], axis=0)
    iu, iv = [i for i in range(3) if i != ia]
    best = None
    # rails have a bolt hole every 25 mm or so: cut where the section is fullest
    for offset in (0.0, 7.0, 13.0):
        E = G = rho = None
        for p, (e, g, r) in members:
            m = rasterize(p.shape, station + offset, ia, lo, hi, h)
            if E is None:
                E, G, rho = np.zeros(m.shape), np.zeros(m.shape), np.zeros(m.shape)
            E[m], G[m], rho[m] = e, g, r
        if best is None or E.sum() > best[0].sum():
            best = (E, G, rho)
    origin = (lo[iu], lo[iv])
    return section_from_grid(*best, h, origin), np.array(origin)


@dataclass
class Gantry:
    """What the rail block is mounted on, as seen at the toolhead."""
    point: np.ndarray          # where the springs act: beam centroid at the toolhead
    travel: np.ndarray         # unit vector: the direction the whole gantry moves in (Y)
    up: np.ndarray             # unit vector away from the bed
    span: float                # mm between the beam's supports
    position: float            # mm from one support to the toolhead
    mass: float                # g: beam, rail and whatever else rides with them
    k_travel: float            # N/mm: Y belts in series with the beam bending sideways
    k_up: float                # N/mm: beam bending vertically
    k_twist: float             # N mm/rad about the beam
    k_tilt_travel: float       # N mm/rad about the travel direction (slope from vertical bending)
    k_tilt_up: float           # N mm/rad about vertical (slope from sideways bending)
    source: str                # where the section came from

    def to_json(self):
        return {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in asdict(self).items()}


def gantry_springs(EI_travel, EI_up, GJ, span, position, k_belt_y, k_end=None) -> dict:
    """Beam theory for a beam held at both ends: free to tilt there.

    `k_end` (N mm/rad) is how firmly each end is held against twisting about the
    beam's own axis; None means it cannot twist there at all.
    """
    a, b, L = position, span - position, span
    k_side = 3 * EI_travel * L / (a * a * b * b)
    give = 1.0 / k_end if k_end else 0.0
    return {"k_travel": 1.0 / (1.0 / k_belt_y + 1.0 / k_side),
            "k_up": 3 * EI_up * L / (a * a * b * b),
            "k_twist": 1.0 / (a / GJ + give) + 1.0 / (b / GJ + give),
            "k_tilt_travel": 3 * EI_up * L * L / (a ** 3 + b ** 3),
            "k_tilt_up": 3 * EI_travel * L * L / (a ** 3 + b ** 3)}


# Gates PowerGrip GT2 2 mm: 18 000 lbf per inch of width per unit strain.
BELT_EA_PER_MM = 18000 * 4.448 / 25.4
# What a held NEMA17 gives at a 20-tooth pulley, N/mm of belt: see motor_stiffness().
MOTOR_STIFFNESS = 540.0
# How firmly a Y carriage holds the beam's end square, N mm/rad: an MGN12H block
# resisting yaw, its catalogue stiffness spread over the 27 mm its ball rows cover.
Y_BLOCK_YAW = 63000.0 * 27.0 ** 2 / 12


def motor_stiffness(holding_torque: float, rated_current: float, run_current: float, pulley_teeth: int = 20,
                    pitch: float = 2.0) -> float:
    """N/mm of belt a held stepper gives: torque rises with rotor angle like a spring.

    `holding_torque` (N m) and `rated_current` (A per phase) are from the data
    sheet; `run_current` is Klipper's (RMS). A 1.8 degree motor has 50 rotor
    teeth, so its torque is T sin(50 angle) and its stiffness 50 T per radian.
    """
    torque = holding_torque * run_current / rated_current        # peak of the sine drive against both phases on
    r = pulley_teeth * pitch / (2 * np.pi)                       # mm
    return 50.0 * torque * 1000.0 / (r * r)
# How firmly an XY joint holds the beam's end against twisting, N mm/rad: an
# MGN9H block pitching on its rail (stiffness of an MGN12H scaled to the smaller
# balls, spread over the 24 mm its ball rows cover). A rough figure.
BEAM_END_TWIST = 2.0e6


def belt_stiffness(width: float, span: float, motors: int = 2, k_motor: float | None = None,
                   k_rack: float | None = None) -> tuple[float, float]:
    """(along the rail at the toolhead, in gantry travel at the gantry), N/mm, for a CoreXY.

    Each belt runs from the toolhead past one XY joint straight to its motor
    (the short run) and from the toolhead past the other joint the long way
    round the frame back to the same motor. With four motors a second motor
    cuts the long run down to the length of the short one. Toolhead in the
    middle of a square machine; the motors give a little (`k_motor`, N/mm of
    belt each). One end of the gantry getting ahead of the other (racking) is
    resisted by the belts and by the Y carriages holding the beam square
    (`k_rack`, N/mm at each end); it makes the toolhead direction the softer one.
    """
    k_motor = k_motor or MOTOR_STIFFNESS
    k_rack = 8.0 * Y_BLOCK_YAW / span ** 2 if k_rack is None else k_rack
    ea = BELT_EA_PER_MM * width
    # Short run: half the beam, half the Y travel (taken equal to the beam) and a
    # tenth for the wraps round idlers and pulley. Long run: the same, then to the
    # front idler's far side and back along the whole of Y and across the frame.
    ka = ea / (1.1 * span)
    kb = ka if motors >= 4 else ea / (3.3 * span)
    # stretch of each run per unit of: toolhead x, gantry y, racking, belt fed past each motor
    n = 5 if motors < 4 else 7
    runs = np.zeros((4, n))
    runs[0, [0, 1, 2, 3]] = 1, -1, -1, -1                    # belt 1, short run
    runs[1, [0, 1, 2, 3 if motors < 4 else 5]] = -1, 1, -1, 1   # belt 1, long run
    runs[2, [0, 1, 2, 4]] = -1, -1, 1, 1                     # belt 2, short run
    runs[3, [0, 1, 2, 4 if motors < 4 else 6]] = 1, 1, 1, -1    # belt 2, long run
    K = runs.T @ np.diag([ka, kb, ka, kb]) @ runs
    K[3:, 3:] += np.eye(n - 3) * k_motor
    K[2, 2] += k_rack
    free = list(range(2, n))                                 # racking and the motors settle by themselves
    out = []
    for i in (0, 1):
        out.append(float(K[i, i] - K[i, free] @ np.linalg.solve(K[np.ix_(free, free)], K[free, i])))
    return out[0], out[1]


def belt_defaults(params: dict, span: float) -> dict:
    """k_belt and k_belt_y for these assumptions, wherever they are left to be worked out."""
    kx, ky = belt_stiffness(float(params["belt_width"]), span, int(params.get("belt_motors") or 2),
                            params.get("k_motor"), params.get("k_rack"))
    return {"k_belt": params.get("k_belt") or kx, "k_belt_y": params.get("k_belt_y") or ky}


RAIL_BLOCK_STIFFNESS = {"MGN12C": 44000.0, "MGN12H": 63000.0}


def rail_block_stiffness(block_length: float) -> float:
    """Short (C) or long (H) block, told apart by length."""
    return RAIL_BLOCK_STIFFNESS["MGN12H" if block_length >= 40.0 else "MGN12C"]


def pick_rail(candidates, ia: int | None = None):
    """Of the parts taken for a linear rail, the real one is the slimmest long bar
    (an extrusion in a sub-assembly named after the rail gets the same label)."""
    def slimness(p):
        ext = np.sort(p.bbox[1] - p.bbox[0])
        return ext[0] * ext[1]
    return min(candidates, key=slimness) if candidates else None


def gantry_section(parts, roles, frame, params: dict, cache_dir: str | None = None,
                   progress=lambda m: None) -> dict:
    """The X beam as the toolhead sees it: bending and twisting stiffness, mass per mm, where it is."""
    import json
    import os
    up = np.asarray(params["up"], dtype=float)
    travel = np.cross(up, frame.axis)
    if np.linalg.norm(travel) < 0.5:        # rail runs vertically: no sideways gantry travel to speak of
        travel = frame.radial.copy()
    travel /= np.linalg.norm(travel)
    ia, it = int(np.argmax(np.abs(frame.axis))), int(np.argmax(np.abs(travel)))
    ground = [p for p in parts if roles[p.id].role == "ground"]
    rails = [p for p in ground if roles[p.id].kind == "linear rail"]
    rail = pick_rail(rails, ia)

    def is_beam(p):
        ext = p.bbox[1] - p.bbox[0]
        if p is rail or int(np.argmax(ext)) != ia or ext[ia] < 150:
            return False
        if rail is None:
            return True
        gap = np.maximum(np.maximum(p.bbox[0] - rail.bbox[1], rail.bbox[0] - p.bbox[1]), 0)
        return float(gap.max()) < 3.0        # the rail is bolted to it
    beams = [p for p in ground if is_beam(p)]
    beam = max(beams, key=lambda p: p.volume) if beams else None

    if beam is not None:
        from .model import _shape_key
        key = _shape_key(beam.shape, 0.25) + (_shape_key(rail.shape, 0.25) if rail is not None else "")
        path = os.path.join(cache_dir, f"section_{key[:40]}.json") if cache_dir else None
        if path and os.path.exists(path):
            with open(path) as f:
                c = json.load(f)
        else:
            progress(f"reading the cross-section of {beam.name}")
            sec, _ = beam_section(beam, rail, ia, float(frame.origin[ia]))
            iu, iv = [i for i in range(3) if i != ia]
            c = {"EI": {str(iu): sec.EI_u, str(iv): sec.EI_v}, "GJ": sec.GJ,
                 "centroid": {str(iu): float(sec.centroid[0]), str(iv): float(sec.centroid[1])},
                 "mass_per_mm": sec.mass_per_mm}
            if path:
                os.makedirs(cache_dir, exist_ok=True)
                with open(path, "w") as f:
                    json.dump(c, f)
        iz = next(i for i in range(3) if i not in (ia, it))
        EI_travel, EI_up, GJ, mpm = c["EI"][str(it)], c["EI"][str(iz)], c["GJ"], c["mass_per_mm"]
        point = frame.origin.copy()
        for i, v in c["centroid"].items():
            point[int(i)] = v
        length = float(beam.bbox[1][ia] - beam.bbox[0][ia])
        source = f"{beam.name}" + (f" with {rail.name}" if rail is not None else "") + ", section read from the CAD"
    else:
        pre = PRESET_2020_MGN12
        out_is_travel = abs(float(frame.radial @ travel)) > 0.5
        EI_travel = pre["EI_out"] if out_is_travel else pre["EI_cross"]
        EI_up = pre["EI_cross"] if out_is_travel else pre["EI_out"]
        GJ, mpm, point, length = pre["GJ"], pre["mass_per_mm"], frame.origin.copy(), 370.0
        source = "no X beam in the CAD: assumed a 2020 extrusion with an MGN12 rail"
    return {"EI_travel": EI_travel, "EI_up": EI_up, "GJ": GJ, "mass_per_mm": mpm, "point": point,
            "length": length, "travel": travel, "up": up, "source": source}


def gantry_from(section: dict | None, params: dict) -> Gantry | None:
    """The gantry for the given assumptions (cheap), or None when the rail is to be held fixed."""
    if section is None or params.get("gantry", "auto") == "fixed":
        return None
    c = section
    span = float(params.get("beam_span") or c["length"])
    position = span * float(params.get("beam_position") or 0.5)
    k_belt_y = float(belt_defaults(params, span)["k_belt_y"])
    k_end = params.get("k_beam_end") or BEAM_END_TWIST
    mass = c["mass_per_mm"] * span + float(params["gantry_extra_mass_g"])
    return Gantry(point=c["point"], travel=c["travel"], up=c["up"], span=span, position=position, mass=mass,
                  source=c["source"],
                  **gantry_springs(c["EI_travel"], c["EI_up"], c["GJ"], span, position, k_belt_y, k_end))


def make_gantry(parts, roles, frame, params: dict, cache_dir: str | None = None,
                progress=lambda m: None) -> Gantry | None:
    """The gantry for this assembly, or None when the rail is to be held fixed."""
    if params.get("gantry", "auto") == "fixed":
        return None
    return gantry_from(gantry_section(parts, roles, frame, params, cache_dir, progress), params)
