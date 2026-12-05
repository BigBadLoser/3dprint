"""Screw joints: two printed bars held together by two screws."""
import shutil

import numpy as np
import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

import tfea.model as model
from tfea.cad import _make_part
from tfea.pipeline import analyze, auto_setup, resolve

pytestmark = pytest.mark.skipif(shutil.which("ccx") is None, reason="CalculiX not installed")


def _box(pid, name, path, p0, size):
    return _make_part(pid, name, path, BRepPrimAPI_MakeBox(gp_Pnt(*p0), *size).Shape())


def _screw(pid, x, y, z_head, length):
    """Socket head screw pointing down from z_head."""
    down = gp_Dir(0, 0, -1)
    head = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z_head), down), 2.75, 3.0).Shape()
    shank = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z_head - 3.0), down), 1.5, length).Shape()
    return _make_part(pid, "M3x%d SHCS" % length, ["asm", "hardware"], BRepAlgoAPI_Fuse(head, shank).Shape())


def _freqs(res, n=3):
    return np.array([m["freq_hz"] for m in res["modes"][:n]])


def test_soft_screw_joints(tmp_path, monkeypatch):
    # a plate held in the rail block, and an arm lying on it, screwed down at two points
    parts = [
        _box(0, "plate", ["asm"], (-20, 0, 0), (60, 14, 5)),
        _box(1, "block_top", ["asm", "MGN12H"], (-20, 0, 5), (20, 14, 8)),
        _box(2, "block_bottom", ["asm", "MGN12H"], (-20, 0, -8), (20, 14, 8)),
        _box(3, "arm", ["asm"], (8, 0, 5), (90, 14, 5)),
        _screw(4, 14, 7, 13, 8),
        _screw(5, 34, 7, 13, 8),
    ]
    setup = auto_setup(parts)
    assert setup["roles"]["4"]["role"] == "fastener" and setup["roles"]["3"]["role"] == "mesh"
    setup["params"].update(k_rail_radial=1e9, k_rail_lateral=1e9, k_belt=1e9, gantry="fixed",
                           mesh_size=2.5, n_modes=6)
    soft = analyze(parts, setup, str(tmp_path / "soft"))
    rigid = analyze(parts, {**setup, "params": {**setup["params"], "joints": "rigid"}}, str(tmp_path / "rigid"))
    # the joints give: lower frequencies, and some of the flexing is in the screws
    assert _freqs(soft)[0] < 0.97 * _freqs(rigid)[0]
    in_screws = sum(v for k, v in soft["modes"][0]["energy"].items() if k.startswith("screws"))
    assert 0.02 < in_screws < 0.9
    assert all(abs(m["energy_check"] - 1) < 0.05 for m in soft["modes"][:3])

    # Changing the joint stiffness without a new finite-element solve agrees with doing it the slow way
    fast = resolve(parts, {**setup, "params": {**setup["params"], "joint_stiffness": 0.25}}, str(tmp_path / "soft"))
    orig = model._joint

    def quarter(*a, **k):
        j = orig(*a, **k)
        j.k_contact, j.k_shear, j.k_bolt = j.k_contact / 4, j.k_shear / 4, j.k_bolt / 4
        return j
    monkeypatch.setattr(model, "_joint", quarter)
    slow = analyze(parts, setup, str(tmp_path / "slow"))
    assert _freqs(fast)[0] < 0.98 * _freqs(soft)[0]
    assert _freqs(fast) == pytest.approx(_freqs(slow), rel=0.01)
