"""Voxel mesh of the box toolhead, a hand-made flow through it, and the metrics read from it."""
import numpy as np
import pytest

from test_cfd_domain import toolhead
from tfea.cfd.domain import build_domain
from tfea.cfd.fans import LPM
from tfea.cfd.mesh import tet_polymesh, voxel_polymesh
from tfea.cfd.post import Result, gci, nozzle_zone, outlet_flows, potential_flow, summary


@pytest.fixture(scope="module")
def case():
    bodies, noz = toolhead()
    dom = build_domain(bodies, noz, h=0.5, box=((-31, -13, 0), (14, 13, 33)))
    return dom, voxel_polymesh(dom)


def test_voxel_mesh_is_closed_and_ordered(case):
    dom, mesh = case
    chk = mesh.check()
    assert chk["cells"] == int(dom.fluid.sum())
    assert chk["max_open"] < 1e-9 and chk["min_volume"] == pytest.approx(0.125)
    assert chk["upper_triangular"]
    p = chk["patches"]
    assert set(p) >= {"inlet0", "bed", "open", "walls", "hotend"}
    # the inlet patch is the duct's mouth at the fan: 18 x 8 mm
    assert p["inlet0"] * 0.25 == pytest.approx(18 * 8, rel=0.1)


def test_tet_faces_are_consistent():
    nodes = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1]], float)
    tets = np.array([[0, 1, 2, 3], [1, 2, 3, 4]])
    f = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 4], [1, 3, 4], [2, 3, 4]])
    m = tet_polymesh(nodes, tets, f, np.zeros(6, int), ["walls"])
    chk = m.check()
    assert chk["cells"] == 2 and chk["internal_faces"] == 1 and chk["max_open"] < 1e-12
    vol, _ = m.cell_geometry()
    assert vol.sum() == pytest.approx(1 / 6 + 1 / 3)


def test_potential_flow_conserves_and_splits(case):
    dom, mesh = case
    q = 3.0 * LPM
    res = potential_flow(mesh, {"inlet0": q})
    out = outlet_flows(res, dom)
    assert len(out["outlets"]) == 2
    assert out["total_m3s"] == pytest.approx(q, rel=1e-6)          # every litre leaves by an outlet
    shares = sorted(o["share"] for o in out["outlets"])
    assert 0.3 < shares[0] <= 0.5 <= shares[1] < 0.7
    assert out["left_right_balance"] == pytest.approx(
        out["by_side"]["left"] - out["by_side"]["right"], abs=1e-9)
    s = summary(res, dom)
    assert s["inlets"][0]["flow_lpm"] == pytest.approx(3.0, rel=1e-6)
    assert s["nozzle"][0]["mean_speed"] > 0 and 0 <= s["nozzle"][0]["evenness"] <= 1
    assert s["heater"]["cells"] > 0
    assert 0 <= s["duct"]["dead_fraction"] < 1


def test_metrics_from_a_hand_made_field(case):
    """Uniform 2 m/s straight down everywhere: the nozzle-zone numbers must read exactly that."""
    dom, mesh = case
    n = mesh.n_cells
    U = np.tile([0.0, 0.0, -2.0], (n, 1))
    res = Result(mesh, U, np.zeros(n), np.zeros(len(mesh.owner)), {}, {})
    z = nozzle_zone(res, dom, heights=(1.0,))[0]
    assert z["mean_speed"] == pytest.approx(2.0) and z["mean_down"] == pytest.approx(2.0)
    assert z["evenness"] == pytest.approx(1.0)


def test_backflow_is_counted(case):
    dom, mesh = case
    res = potential_flow(mesh, {"inlet0": 1e-4})
    out0 = outlet_flows(res, dom)
    assert all(o["backflow"] < 0.05 for o in out0["outlets"])      # potential flow barely turns back
    res.phi = -res.phi                                               # the same flow sucked into the duct
    out1 = outlet_flows(res, dom)
    assert out1["total_m3s"] == pytest.approx(-1e-4, rel=1e-6)
    assert all(o["backflow"] > 10 for o in out1["outlets"])


def test_gci_on_a_known_sequence():
    # f = 1 + h^2 on h = 1, 2, 4
    g = gci(2.0, 5.0, 17.0, 2.0)
    assert g["order"] == pytest.approx(2.0) and g["extrapolated"] == pytest.approx(1.0)
