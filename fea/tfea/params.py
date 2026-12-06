"""Analysis assumptions: defaults, which are cheap to change, and fingerprints."""
from __future__ import annotations

import hashlib
import json

DEFAULT_PARAMS = {
    "mesh_size": 4.0,          # mm target element edge
    "n_modes": 20,
    "up": [0.0, 0.0, 1.0],     # direction away from the bed
    # joints
    "clamp_margin": 0.6,       # mm beyond the screw head radius that a screw clamps
    # "soft": each screw joint gives a little (the screw stretches, the plastic it
    # presses on squeezes and shears). "rigid": a screw welds what it passes through.
    "joints": "soft",
    "joint_patterns": 8,       # extra static solves that let joint stiffness be changed without a new analysis
    "joint_stiffness": 1.0,    # multiplies every soft joint's stiffness; what a fit adjusts
    # How far a screw's preload holds the mating faces together around it, as the
    # half-angle of a pressure cone (30 is the textbook value; 0: only under the head).
    "clamp_cone_deg": 30.0,
    "contact_tol": 0.5,        # mm: how close a rigid part must be to count as seated
    "bond_tol": 1.0,           # mm: fallback bonding of parts no screw holds
    "mass_tol": 1.0,           # mm: non-structural mass sticks to nodes this close
    # printed parts: filament and how much of the CAD volume is plastic
    "printed_material": "ASA",
    "printed_fill": 0.8,
    # supports. None means: work it out from published data (see gantry.py).
    "k_rail_radial": None,     # N/mm rail block, normal to the rail mounting face (HIWIN catalogue)
    "k_rail_lateral": None,    # N/mm rail block, across the rail
    "k_rail_roll": None,       # N mm/rad rail block, rolling about the rail (default: ball rows a rail width apart)
    "bearing_span": 0.6,       # fraction of the block length the ball rows act over
    "belt_width": 6.0,         # mm, GT2
    "belt_motors": 2,          # 2, or 4 for all-wheel drive: each belt held by a motor at both ends
    "k_motor": None,           # N/mm of belt each held motor gives (default 540; gantry.motor_stiffness works it out)
    "k_rack": None,            # N/mm at each beam end against racking (default: an MGN12H Y carriage's yaw stiffness)
    "k_belt": None,            # N/mm the toolhead feels along the rail (from belt width, span and motors)
    "k_belt_y": None,          # N/mm the gantry feels in its travel direction (likewise)
    "belt_point": None,        # where the belt holds the toolhead; default: rail block
    # gantry: "auto" = X beam from the CAD or a standard 2020 + MGN12; "fixed" = rail held rigidly
    "gantry": "auto",
    "beam_span": None,         # mm between the beam's supports; default: the beam's length
    "k_beam_end": None,        # N mm/rad each XY joint holds the beam's end against twisting (default: gantry.py)
    "beam_position": 0.5,      # where along the span the toolhead sits (0.5 = middle, the softest)
    "gantry_extra_mass_g": 300.0,   # XY joints, idlers and Y carriages that move with the beam
    # where the accelerometer used for resonance tests sits; None: on the toolhead board
    "sensor_point": None,
    # response
    "damping": 0.1,            # modal damping ratio (what Klipper assumes; measured printers come out near it)
    "damping_y": None,         # damping ratio when shaken in gantry travel; None: the same
    "f_max": 300.0,            # Hz
    # airflow (CFD) of the part-cooling duct; none of these touch the FEA
    "cfd_cell_mm": 0.5,        # voxel size: a 2 mm outlet slot wants at least 4 cells across
    "cfd_bed_gap": 0.2,        # mm from the nozzle tip down to the bed (a first layer's height)
    "cfd_fans": None,          # fan type per blower, in the order found; None or a None entry: by its size
    "cfd_fan_speed": 1.0,      # fraction of full speed (fan laws: flow ~ speed, pressure ~ speed^2)
    "cfd_box": None,           # [[x, y, z], [x, y, z]] CAD mm: the air solved for; None: around the duct
    "cfd_margin": 5.0,         # mm of open air kept around the duct and the nozzle when the box is automatic
    "cfd_seals": [],           # [[lo], [hi]] CAD mm boxes that close a path the duct finder got wrong
    "cfd_leak_r": 1.0,         # mm: gaps narrower than twice this do not join a cavity to the duct
    "cfd_iterations": 500,     # solver iterations per flow (fewer when it converges first)
    "cfd_turbulent": True,     # k-omega SST; False: laminar
    "cfd_mesh": "fitted",      # "fitted": cells fitted to the surfaces, fine where the air runs; "blocks": the
                               # setup check's own cubes (staircase walls, for a rough preview only)
    "cfd_max_cells": 800000,   # above this the cells are made coarser, so a run takes about an hour, not a day
}


# Assumptions that only touch the supports or the post-processing: changing
# them never needs a new mesh or finite-element solve.
FAST_PARAMS = {"k_rail_radial", "k_rail_lateral", "k_rail_roll", "k_beam_end", "bearing_span", "belt_width",
               "belt_motors", "k_motor", "k_rack", "k_belt", "k_belt_y",
               "belt_point", "gantry", "beam_span", "beam_position", "gantry_extra_mass_g",
               "sensor_point", "damping", "damping_y", "f_max", "printed_E", "n_modes", "joint_stiffness"}
# What a printer profile may carry from one project to the next.
PROFILE_PARAMS = ("belt_width", "belt_motors", "k_motor", "k_rack", "k_belt", "k_belt_y", "k_rail_radial", "k_rail_lateral",
                  "k_rail_roll", "k_beam_end", "beam_span",
                  "gantry_extra_mass_g", "damping", "damping_y", "printed_E", "joint_stiffness")
BASE_EXTRA_MODES = 12    # clamped modes kept beyond the number of modes asked for


# Airflow settings: a change needs a new airflow setup (domain and mesh), a new
# solve, or only a new operating point from the solves already done.
CFD_SETUP_PARAMS = ("cfd_cell_mm", "cfd_bed_gap", "cfd_box", "cfd_margin", "cfd_seals", "cfd_leak_r")
CFD_SOLVE_PARAMS = ("cfd_iterations", "cfd_turbulent", "cfd_mesh")
CFD_FAST_PARAMS = ("cfd_fans", "cfd_fan_speed")


def _no_cfd(setup: dict) -> dict:
    """The setup as the FEA sees it: airflow settings do not make its results stale."""
    params = setup.get("params", {})
    if not any(k.startswith("cfd_") for k in params):
        return setup
    return {**setup, "params": {k: v for k, v in params.items() if not k.startswith("cfd_")}}


def _canon(v):
    """4 and 4.0 are the same setting: a setup that has been through the browser must not look changed."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        return {str(k): _canon(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    return v


def base_key(setup: dict) -> str:
    """Changes exactly when the slow part of the analysis has to be redone."""
    # an empty value means the same as leaving the setting out
    slow = {k: v for k, v in {**DEFAULT_PARAMS, **setup.get("params", {})}.items()
            if k not in FAST_PARAMS and v is not None and not k.startswith("cfd_")}
    blob = json.dumps(_canon({"roles": setup.get("roles"), "params": slow, "v": 2}), sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()


def full_key(setup: dict, profile: dict | None) -> str:
    """Changes whenever the results would."""
    blob = json.dumps(_canon({"setup": _no_cfd(setup), "profile": profile or {}, "v": 1}), sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()


def cfd_params(setup: dict) -> dict:
    p = {k: v for k, v in DEFAULT_PARAMS.items() if k.startswith("cfd_")}
    p.update({k: v for k, v in setup.get("params", {}).items() if k.startswith("cfd_") and v is not None})
    return p


def cfd_key(setup: dict, solve: bool = False) -> str:
    """Changes when the airflow setup (or, with `solve`, the solved flow) has to be redone.

    Roles, nozzle and up decide the domain; fan type and speed only move the
    operating point along curves already solved, so they are in neither key.
    """
    p = cfd_params(setup)
    keys = CFD_SETUP_PARAMS + (CFD_SOLVE_PARAMS if solve else ())
    own = setup.get("params", {})
    blob = json.dumps(_canon({"roles": setup.get("roles"), "nozzle": own.get("nozzle"), "up": own.get("up"),
                              "params": {k: p.get(k) for k in keys}, "v": 1}), sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()
