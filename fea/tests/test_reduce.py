"""The rigid-body bookkeeping behind the fast re-solve."""
import numpy as np
import pytest

from tfea.reduce import Base, Spring, rigid_mass, solve


def _box_cloud(size, n=20):
    g = [(np.arange(n) + 0.5) / n * s - s / 2 for s in size]
    pts = np.stack(np.meshgrid(*g, indexing="ij"), -1).reshape(-1, 3)
    return pts, np.full(len(pts), 1.0 / len(pts))


def test_rigid_mass_of_a_box():
    a, b, c = 30.0, 20.0, 10.0
    pts, m = _box_cloud((a, b, c), 40)
    M = rigid_mass(pts, m, np.zeros(3))
    assert np.allclose(M[:3, :3], np.eye(3))
    assert np.allclose(M[:3, 3:], 0, atol=1e-9)
    assert np.diag(M[3:, 3:]) == pytest.approx([(b * b + c * c) / 12, (a * a + c * c) / 12, (a * a + b * b) / 12],
                                               rel=2e-3)
    # about another point: parallel axes
    d = np.array([5.0, 0.0, 0.0])
    M2 = rigid_mass(pts, m, d)
    assert M2[4, 4] == pytest.approx(M[4, 4] + 25.0, rel=1e-9)
    assert M2[5, 5] == pytest.approx(M[5, 5] + 25.0, rel=1e-9)


def test_rigid_body_on_springs():
    # a rigid box on one spring through its centre, and a pair that resists rotation
    pts, m = _box_cloud((30.0, 20.0, 10.0))
    Mrr = rigid_mass(pts, m * 1e-3, np.zeros(3))            # 1 kg in tonnes
    base = Base(lam=np.zeros(0), L=np.zeros((0, 6)), Mrr=Mrr, center=np.zeros(3),
                phi_nozzle=np.zeros((0, 3)), efrac=np.zeros((0, 0)), printed=np.zeros(0, dtype=bool))
    ex, ey, ez = np.eye(3)
    hold = [Spring("hold", 1e9, np.zeros(3), d, "carriage") for d in (ey, ez)]
    hold += [Spring("hold", 1e12, None, d, "carriage", rot=True) for d in (ex, ey)]
    k = 100.0
    springs = hold + [Spring("belt", k, np.zeros(3), ex, "carriage"),
                      Spring("rail bearing", 1e3, np.array([10.0, 0, 0]), ey, "carriage"),
                      Spring("rail bearing", 1e3, np.array([-10.0, 0, 0]), ey, "carriage")]
    red = solve(base, springs)
    f_x = np.sqrt(k / 1e-3) / (2 * np.pi)
    f_rot = np.sqrt(2 * 1e3 * 100.0 / Mrr[5, 5]) / (2 * np.pi)
    assert red.freqs[0] == pytest.approx(f_x, rel=1e-6)
    assert red.freqs[1] == pytest.approx(f_rot, rel=1e-4)
    assert red.gamma[0, 0] ** 2 == pytest.approx(1e-3, rel=1e-6)      # all the mass moves in X
    assert sum(red.energy[0].values()) == pytest.approx(0.5 * (2 * np.pi * f_x) ** 2, rel=1e-6)


def test_fingerprints():
    from tfea.params import base_key, full_key
    setup = {"roles": {"1": {"role": "mesh"}}, "params": {"mesh_size": 4.0, "k_belt": None, "damping": 0.03}}
    # a trip through the browser turns 4.0 into 4
    assert base_key({**setup, "params": {**setup["params"], "mesh_size": 4}}) == base_key(setup)
    assert base_key({**setup, "params": {**setup["params"], "printed_density": None}}) == base_key(setup)
    # the supports and damping are cheap to change; the mesh is not
    fast = {**setup, "params": {**setup["params"], "k_belt": 120.0, "damping": 0.05}}
    assert base_key(fast) == base_key(setup) and full_key(fast, None) != full_key(setup, None)
    assert base_key({**setup, "params": {**setup["params"], "mesh_size": 3.0}}) != base_key(setup)
    assert base_key({**setup, "roles": {"1": {"role": "ignore"}}}) != base_key(setup)
    assert full_key(setup, {"k_belt": 100.0}) != full_key(setup, None)


def test_printer_profile_fills_what_the_project_leaves_open():
    from tfea.pipeline import resolve_params
    profile = {"k_belt": 140.0, "damping": 0.05, "mesh_size": 1.0}
    p = resolve_params({"params": {"k_belt": None, "damping": 0.1, "belt_width": 9.0}}, None, profile)
    assert p["k_belt"] == 140.0 and p["damping"] == 0.05      # empty, and still the default
    assert p["belt_width"] == 9.0 and p["mesh_size"] == 4.0   # the profile cannot touch the mesh
    p = resolve_params({"params": {"k_belt": 99.0, "damping": 0.02}}, None, profile)
    assert p["k_belt"] == 99.0 and p["damping"] == 0.02       # set in the project: stays
    # emptied in the project and no profile: back to the default
    assert resolve_params({"params": {"damping": None}}, None, None)["damping"] == 0.1


def test_joint_stiffness_too_far_from_the_analysis_is_refused():
    # one clamped mode whose stiffness is all in a joint: nothing is left when the joint goes
    pts, m = _box_cloud((30.0, 20.0, 10.0))
    base = Base(lam=np.array([1e6]), L=np.zeros((1, 6)), Mrr=rigid_mass(pts, m * 1e-3, np.zeros(3)),
                center=np.zeros(3), phi_nozzle=np.zeros((1, 3)), efrac=np.zeros((1, 0)),
                printed=np.zeros(0, dtype=bool), joint_S=np.array([[1e3]]), joint_of=np.zeros(1, dtype=int))
    hold = [Spring("hold", 1e6, np.zeros(3), d, "carriage") for d in np.eye(3)]
    hold += [Spring("hold", 1e9, None, d, "carriage", rot=True) for d in np.eye(3)]
    assert solve(base, hold, joint_scale=0.5).freqs.min() > 0
    with pytest.raises(ValueError, match="run the analysis again"):
        solve(base, hold, joint_scale=0.0)


def test_damping_can_differ_between_the_two_directions():
    from tfea.pipeline import axis_damping
    assert axis_damping({"damping": 0.1}) == {"x": 0.1, "y": 0.1}
    assert axis_damping({"damping": 0.1, "damping_y": 0.2}) == {"x": 0.1, "y": 0.2}
