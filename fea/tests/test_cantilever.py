"""End-to-end check against beam theory: a printed bar held at one end by a rail block.

Run with: pytest fea/tests  (needs gmsh, OCP and the ccx executable)
"""
import math
import shutil

import numpy as np
import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt

from tfea.cad import _make_part
from tfea.classify import MATERIALS
from tfea.pipeline import analyze, auto_setup

pytestmark = pytest.mark.skipif(shutil.which("ccx") is None, reason="CalculiX not installed")

L, B, H = 120.0, 12.0, 6.0     # free length, width, thickness (mm)
GRIP = 20.0                    # length held inside the block


def _box(pid, name, path, p0, size):
    shape = BRepPrimAPI_MakeBox(gp_Pnt(*p0), *size).Shape()
    return _make_part(pid, name, path, shape)


def test_cantilever_matches_beam_theory(tmp_path):
    # bar along X; the block wraps the first GRIP mm from above and below
    parts = [
        _box(0, "bar", ["asm"], (-GRIP, 0, 0), (L + GRIP, B, H)),
        _box(1, "block_top", ["asm", "MGN12H"], (-GRIP, 0, H), (GRIP, B, 8)),
        _box(2, "block_bottom", ["asm", "MGN12H"], (-GRIP, 0, -8), (GRIP, B, 8)),
    ]
    setup = auto_setup(parts)
    assert setup["roles"]["0"]["role"] == "mesh"
    assert setup["roles"]["1"]["role"] == "carriage"
    # hold the block essentially rigidly so the bar is a clamped cantilever
    setup["params"].update(k_rail_radial=1e9, k_rail_lateral=1e9, k_belt=1e9, mesh_size=3.0, n_modes=4)
    res = analyze(parts, setup, str(tmp_path / "run"))

    E, _, rho = MATERIALS["printed"]
    E *= 1e6            # Pa
    rho *= 1e3          # kg/m^3
    b, h, length = B / 1e3, H / 1e3, L / 1e3
    def f1(width, thick):
        inertia = width * thick ** 3 / 12
        return 1.8751 ** 2 / (2 * math.pi) * math.sqrt(E * inertia / (rho * width * thick * length ** 4))
    freqs = [m["freq_hz"] for m in res["modes"]]
    assert freqs[0] == pytest.approx(f1(b, h), rel=0.05)     # bending about the thin direction
    assert freqs[1] == pytest.approx(f1(h, b), rel=0.07)     # bending about the wide direction
    # the tip is the lowest point, so it is the "nozzle"; the bar's strain energy must add up
    assert res["modes"][0]["energy_check"] == pytest.approx(1.0, abs=0.02)
    assert res["mass_g"] == pytest.approx(MATERIALS["printed"][2] * (L + GRIP) * B * H / 1000
                                          + 6.0 * 2 * GRIP * B * 8 / 1000, rel=0.02)


def test_voxel_fallback_volume():
    from tfea.cad import tessellate
    from tfea.mesh import voxel_mesh
    shape = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 20, 10, 5).Shape()
    verts, tris = tessellate(shape)
    m = voxel_mesh(verts, tris, 1.0)
    assert m.etype == "C3D8I"
    assert m.volume == pytest.approx(1000.0, rel=0.12)
    assert np.all(m.surf_tris < len(m.nodes))
