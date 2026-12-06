"""OpenFOAM case files, and (when OpenFOAM is installed) laminar pipe flow against Hagen-Poiseuille."""
import os

import numpy as np
import pytest

from test_cfd_domain import toolhead
from tfea.cfd.domain import build_domain
from tfea.cfd.fans import FANS, DEFAULT_FAN, LPM, NU_AIR, RHO_AIR
from tfea.cfd.foam import (find_openfoam, read_field, read_polymesh, run, write_case, write_polymesh,
                           write_snappy_case)
from tfea.cfd.mesh import gmsh_polymesh, voxel_polymesh
from tfea.cfd.post import read_result


@pytest.fixture(scope="module")
def small():
    bodies, noz = toolhead()
    dom = build_domain(bodies, noz, h=1.0, box=((-31, -13, 0), (14, 13, 33)))
    return bodies, dom


def test_polymesh_round_trip(small, tmp_path):
    _, dom = small
    mesh = voxel_polymesh(dom)
    write_polymesh(mesh, str(tmp_path))
    back = read_polymesh(str(tmp_path))
    assert np.allclose(back.points, mesh.points, atol=1e-6)
    assert np.array_equal(np.array(back.faces), mesh.faces)
    assert np.array_equal(back.owner, mesh.owner) and np.array_equal(back.neighbour, mesh.neighbour)
    assert back.patches == mesh.patches


def test_case_files(small, tmp_path):
    _, dom = small
    mesh = voxel_polymesh(dom)
    case = str(tmp_path)
    write_polymesh(mesh, case)
    names = [n for n, _, _ in mesh.patches]
    write_case(case, names, {"inlet0": {"fan": True}}, fan_curves={"inlet0": FANS[DEFAULT_FAN]["curve"]})
    for f in ("system/controlDict", "system/fvSchemes", "system/fvSolution", "constant/turbulenceProperties",
              "constant/transportProperties", "0/U", "0/p", "0/k", "0/omega", "0/nut", "constant/fan_inlet0"):
        assert os.path.exists(os.path.join(case, f)), f
    p = open(os.path.join(case, "0/p")).read()
    assert "fanPressure" in p and "totalPressure" in p
    table = open(os.path.join(case, "constant/fan_inlet0")).read()
    first = table.split("\n")[1].strip("() ").split()
    assert float(first[1]) == pytest.approx(0.866 * 249.0889 / RHO_AIR, rel=1e-6)   # kinematic
    write_case(case, names, {"inlet0": {"flow": 4 * LPM}}, turbulent=False)
    assert "flowRateInletVelocity" in open(os.path.join(case, "0/U")).read()


def test_read_field(tmp_path):
    path = tmp_path / "U"
    path.write_text("""FoamFile { class volVectorField; object U; }
dimensions [0 1 -1 0 0 0 0];
internalField nonuniform List<vector> 3((1 2 3) (4 5 6) (-1e-3 0 2.5e+1));
boundaryField
{
    inlet0 { type flowRateInletVelocity; volumetricFlowRate constant 1e-4; value nonuniform List<vector> 2((0 0 1) (0 0 2)); }
    walls { type noSlip; }
    open { type pressureInletOutletVelocity; value uniform (0 0 0); }
}
""")
    f = read_field(str(path))
    assert f["internal"].shape == (3, 3) and f["internal"][2, 2] == 25.0
    assert f["inlet0"].shape == (2, 3) and f["walls"] is None
    assert np.allclose(f["open"], 0)


def test_snappy_case(small, tmp_path):
    bodies, dom = small
    names = write_snappy_case(str(tmp_path), dom, bodies)
    assert "inlet0" in names and "bed" in names and "open" in names
    d = open(tmp_path / "system/snappyHexMeshDict").read()
    assert "locationInMesh" in d and "inlet0" in d
    # the seed point lies in the fluid
    seed = np.array(d.split("locationInMesh")[1].split("(")[1].split(")")[0].split(), float) * 1e3
    ijk = dom.grid.index(seed)
    assert dom.fluid[tuple(ijk)]
    stl = (tmp_path / "constant/triSurface/walls.stl").read_bytes()
    n = int(np.frombuffer(stl[80:84], np.uint32)[0])
    assert len(stl) == 84 + 50 * n and n > 0


def _pipe(tmp, D=4.0, L=100.0):
    """A block with a bore through it, as BREP: box minus block = the bore."""
    import gmsh
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    occ = gmsh.model.occ
    b = occ.addBox(0, -5, -5, L, 10, 10)
    c = occ.addCylinder(0, 0, 0, L, 0, 0, D / 2)
    occ.cut([(3, b)], [(3, c)])
    occ.synchronize()
    path = os.path.join(tmp, "block.brep")
    gmsh.write(path)
    gmsh.finalize()
    return path


def test_gmsh_pipe_mesh(tmp_path):
    path = _pipe(str(tmp_path), L=20.0)
    mesh = gmsh_polymesh((0, -5, -5), (20, 5, 5), [path], [((0, 0, 0), (1, 0, 0), 2.0, 2.0)], 0.6, 0.6,
                         bed=False)
    chk = mesh.check()
    assert chk["max_open"] < 1e-9 and chk["min_volume"] > 0 and chk["upper_triangular"]
    assert set(chk["patches"]) == {"inlet0", "open", "walls"}
    vol, _ = mesh.cell_geometry()
    assert vol.sum() == pytest.approx(np.pi * 4 * 20, rel=0.02)


@pytest.mark.skipif(find_openfoam() is None, reason="OpenFOAM is not installed")
def test_laminar_pipe_pressure_gradient(tmp_path):
    """Developed laminar flow in a 4 mm bore at Re 100: dp/dx = 128 mu Q / (pi D^4)."""
    D, L = 4.0, 100.0
    path = _pipe(str(tmp_path), D, L)
    mesh = gmsh_polymesh((0, -5, -5), (L, 5, 5), [path], [((0, 0, 0), (1, 0, 0), 2.0, 2.0)], 0.35, 0.35,
                         bed=False)
    case = str(tmp_path / "case")
    write_polymesh(mesh, case)
    U = 100 * NU_AIR / (D * 1e-3)
    Q = U * np.pi * (D * 1e-3) ** 2 / 4
    write_case(case, [n for n, _, _ in mesh.patches], {"inlet0": {"flow": Q}}, turbulent=False, iterations=3000)
    run(case, "simpleFoam")
    res = read_result(case, mesh)
    _, C = mesh.cell_geometry()
    sel = (C[:, 0] > 0.5 * L) & (C[:, 0] < 0.9 * L)
    slope = np.polyfit(C[sel, 0] * 1e-3, res.p[sel], 1)[0]
    expect = -128 * NU_AIR * RHO_AIR * Q / (np.pi * (D * 1e-3) ** 4)
    assert slope == pytest.approx(expect, rel=0.05)
    out = -res.phi[[i for n, s, c in mesh.patches if n == "open" for i in range(s, s + c)]].sum()
    assert -out == pytest.approx(Q, rel=1e-3)
