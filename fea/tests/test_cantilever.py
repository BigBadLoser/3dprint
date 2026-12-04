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
    setup["params"].update(k_rail_radial=1e9, k_rail_lateral=1e9, k_belt=1e9, mesh_size=3.0, n_modes=4,
                           gantry="fixed")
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


def test_belt_and_gantry_modes_of_a_stiff_lump(tmp_path):
    # a short bar in a block is nearly rigid: its lowest modes are the whole thing
    # on the X belt, and the whole gantry on the Y belts
    parts = [
        _box(0, "bar", ["asm"], (-45, 0, 0), (65, B, H)),
        _box(1, "block_top", ["asm", "MGN12H"], (-45, -7.5, H), (45, 27, 8)),
        _box(2, "block_bottom", ["asm", "MGN12H"], (-45, -7.5, -8), (45, 27, 8)),
    ]
    setup = auto_setup(parts)
    setup["params"].update(k_rail_radial=1e7, k_rail_lateral=1e7, k_belt=50.0, k_belt_y=80.0,
                           gantry_extra_mass_g=500.0, mesh_size=3.0, n_modes=6, damping=0.03,
                           sensor_point=[-20.0, 6.0, 3.0])
    res = analyze(parts, setup, str(tmp_path / "run"))
    g = res["gantry"]
    assert "2020" in g["source"] and g["travel"] == [0.0, 1.0, 0.0]
    m_tool, m_all = res["mass_g"] * 1e-6, (res["mass_g"] + g["mass"]) * 1e-6     # tonne
    gam = np.array([m["participation"] for m in res["modes"]])
    fx = res["modes"][int(np.argmax(np.abs(gam[:, 0])))]
    fy = res["modes"][int(np.argmax(np.abs(gam[:, 1])))]
    assert fx["freq_hz"] == pytest.approx(math.sqrt(50.0 / m_tool) / (2 * math.pi), rel=0.02)
    assert fy["freq_hz"] == pytest.approx(math.sqrt(g["k_travel"] / m_all) / (2 * math.pi), rel=0.03)
    # effective mass of each of those modes is everything that moves in it
    assert fx["participation"][0] ** 2 == pytest.approx(m_tool, rel=0.03)
    assert fy["participation"][1] ** 2 == pytest.approx(m_all, rel=0.05)
    # a single clean resonance peaks at 1 / (2 * damping)
    assert max(res["frf"]["x"]) == pytest.approx(1 / 0.06, rel=0.08)
    assert all(abs(m["energy_check"] - 1) < 0.02 for m in res["modes"])
    # the lump moves as one piece, so an accelerometer anywhere on it sees the same X peak
    assert res["sensor"]["source"] == "set by you"
    assert max(res["frf_sensor"]["x"]) == pytest.approx(max(res["frf"]["x"]), rel=0.02)
    assert res["shaper_sensor"]["x"]["best"] == res["shaper"]["x"]["best"]


def test_voxel_fallback_volume():
    from tfea.cad import tessellate
    from tfea.mesh import voxel_mesh
    shape = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 20, 10, 5).Shape()
    verts, tris = tessellate(shape)
    m = voxel_mesh(verts, tris, 1.0)
    assert m.etype == "C3D8I"
    assert m.volume == pytest.approx(1000.0, rel=0.12)
    assert np.all(m.surf_tris < len(m.nodes))
