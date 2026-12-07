"""The airflow job on the box toolhead: settings, setup report, cell limit, operating point, API."""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

from test_cfd_domain import toolhead
from tfea import server
from tfea.cad import Part
from tfea.cfd import job
from tfea.cfd.fans import FANS, LPM, fit_system, operating_point
from tfea.cfd.foam import find_openfoam
from tfea.classify import Role
from tfea.params import base_key, cfd_key, full_key

BOX = [[-31, -13, 0], [14, 13, 33]]


def project(**params):
    bodies, noz = toolhead()
    parts, roles = [], {}
    for i, b in enumerate(bodies):
        parts.append(Part(i, b.name, [], None, 1, 1.0, b.verts.mean(0), np.eye(3),
                          np.array([b.verts.min(0), b.verts.max(0)]), b.verts, b.tris))
        roles[i] = Role("mass" if b.kind == "fan" else "rigid" if b.kind == "hotend" else "mesh",
                        kind=b.kind if b.kind != "solid" else "printed part")
    setup = {"roles": {str(i): r.to_json() for i, r in roles.items()}, "params": {"up": [0, 0, 1], **params}}
    return parts, roles, setup, noz


def test_airflow_settings_leave_the_fea_alone():
    _, _, setup, _ = project()
    keys = base_key(setup), full_key(setup, None), cfd_key(setup), cfd_key(setup, solve=True)
    s2 = json.loads(json.dumps(setup))
    s2["params"].update(cfd_fan_speed=0.6, cfd_fans=["5015 blower"])
    assert (base_key(s2), full_key(s2, None), cfd_key(s2), cfd_key(s2, solve=True)) == keys
    s2["params"]["cfd_iterations"] = 50
    assert cfd_key(s2) == keys[2] and cfd_key(s2, solve=True) != keys[3]
    s2["params"]["cfd_cell_mm"] = 1.0
    assert cfd_key(s2) != keys[2] and base_key(s2) == keys[0] and full_key(s2, None) == keys[1]


def test_setup_report(tmp_path):
    parts, roles, setup, noz = project(cfd_mesh="blocks")
    dom, rep = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    back = json.load(open(tmp_path / "cfd" / "cfd.json"))
    assert back["key"] == cfd_key(setup) and back["refused"] is None
    assert [f["type"] for f in back["fans"]] == ["4010 blower"]        # a 20 mm blower is nearer a 4010
    assert sorted(o["side"] for o in back["outlets"]) == ["left", "right"]
    assert back["solve_cells"] == int(dom.fluid.sum()) > 0 and len(back["box_corners"]) == 8
    # the automatic box is cropped to the duct and the nozzle, smaller than the search box
    assert back["found"]["outlets"] == 2
    assert back["estimate_s"] > 0 and back["cores"] >= 1


def test_fan_type_setting(tmp_path):
    parts, roles, setup, noz = project(cfd_fans=["5015 blower"])
    _, rep = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    assert rep["fans"][0]["type"] == "5015 blower" and rep["fans"][0]["type_auto"] == "4010 blower"


def test_cell_limit_coarsens_then_refuses(tmp_path):
    parts, roles, setup, noz = project(cfd_mesh="blocks")
    _, rep = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    n = rep["solve_cells"]
    parts, roles, setup, noz = project(cfd_mesh="blocks", cfd_max_cells=n // 2)
    _, rep2 = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    assert rep2["solve_cell_mm"] > 0.5 and rep2["solve_cells"] <= n // 2 and rep2["refused"] is None
    assert any("cells instead" in x for x in rep2["notes"])
    parts, roles, setup, noz = project(cfd_mesh="blocks", cfd_max_cells=n // 50)
    _, rep3 = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    assert rep3["refused"] and "too coarse" in rep3["refused"]
    with pytest.raises(job.Refused if find_openfoam() is not None else RuntimeError):
        job.solve(str(tmp_path), parts, roles, setup, noz)



def test_fitted_mesh_is_not_coarsened(tmp_path):
    parts, roles, setup, noz = project(cfd_max_cells=1000)
    _, rep = job.write_setup(str(tmp_path), parts, roles, setup, noz)
    assert rep["mesh"] == "fitted" and rep["refused"] is None and rep["solve_cell_mm"] == 0.25
    assert not any("cells instead" in x for x in rep["notes"])

def _solved(dp_coef=2e8):
    """Three solves of a duct with dp = c Q^2, the metrics growing linearly with flow."""
    free = float(FANS["4010 blower"]["curve"][:, 0].max())
    pts = []
    for f in (0.2, 0.5, 0.8):
        q = f * free
        summ = {"inlets": [{"patch": "inlet0", "flow_m3s": q, "p_static_pa": dp_coef * q * q}],
                "outlets": {"total_m3s": q, "left_right_balance": 0.1, "outlets": [{"side": "left", "flow_lpm": q / LPM}]},
                "nozzle": [{"height_mm": 1.0, "mean_speed": 10 * f}], "heater": {"mean_speed": f}, "duct": {"dead_fraction": 0.2}}
        pts.append({"fraction": f, "flows": {"inlet0": q}, "summary": summ, "converged": True, "iterations": 100,
                    "through_outlets": 1.0, "planes": [{"speed": [[None, 2 * f], [f, f]]}]})
    return {"key": "k", "inlets": ["inlet0"], "free_m3s": {"inlet0": free}, "points": pts, "cells": 10,
            "cell_mm": 0.5, "cores": 1, "turbulent": True, "elapsed_s": 1.0, "created": 0, "plane_heights": [1.0]}


REPORT = {"fans": [{"name": "blower", "type": "4010 blower", "type_auto": "4010 blower"}]}


def test_operating_point_and_interpolation():
    solved = _solved()
    out = job.operating(solved, REPORT, {"params": {}})
    q, p = operating_point(FANS["4010 blower"]["curve"], *fit_system([solved["points"][0]["flows"]["inlet0"],
                                                                      solved["points"][2]["flows"]["inlet0"]],
                                                                     [2e8 * (x * solved["free_m3s"]["inlet0"]) ** 2
                                                                      for x in (0.2, 0.8)]))
    fan = out["fans"][0]
    assert fan["flow_lpm"] == pytest.approx(q / LPM, rel=1e-6) and fan["pressure_pa"] == pytest.approx(p, rel=1e-6)
    s = out["fraction"]
    assert s == pytest.approx(q / solved["free_m3s"]["inlet0"])
    assert 0.2 < s < 0.8 and not out["extrapolated"]
    # metrics linear in flow come out exactly at the operating point
    assert out["metrics"]["nozzle"][0]["mean_speed"] == pytest.approx(10 * s)
    assert out["metrics"]["outlets"]["outlets"][0]["side"] == "left"
    assert out["planes"][0]["speed"][0] == [None, pytest.approx(2 * s)]
    # half speed: less flow, no new solve needed
    slow = job.operating(solved, REPORT, {"params": {"cfd_fan_speed": 0.5}})
    assert slow["fans"][0]["flow_lpm"] < fan["flow_lpm"]
    assert slow["extrapolated"] == (slow["fraction"] < 0.18)


def test_without_openfoam_the_report_is_still_written(tmp_path, monkeypatch):
    import tfea.cfd.foam as foam
    monkeypatch.setattr(foam, "find_openfoam", lambda: None)
    parts, roles, setup, noz = project()
    with pytest.raises(RuntimeError, match="not installed"):
        job.solve(str(tmp_path), parts, roles, setup, noz)
    rep = json.load(open(tmp_path / "cfd" / "cfd.json"))
    assert rep["openfoam"] is False and len(rep["outlets"]) == 2


@pytest.mark.skipif(find_openfoam() is None, reason="OpenFOAM is not installed")
def test_solve_the_box_toolhead(tmp_path):
    """Coarse and short, so it runs in seconds: checks the plumbing, not the numbers."""
    parts, roles, setup, noz = project(cfd_cell_mm=1.0, cfd_box=BOX, cfd_iterations=40, cfd_turbulent=False, cfd_mesh="blocks")
    t = time.time()
    solved = job.solve(str(tmp_path), parts, roles, setup, noz)
    assert time.time() - t < 120
    assert len(solved["points"]) == 3 and solved["key"] == cfd_key(setup, solve=True)
    for pt in solved["points"]:
        inl = pt["summary"]["inlets"][0]
        assert inl["flow_m3s"] == pytest.approx(pt["flows"]["inlet0"], rel=1e-3)
        assert len(pt["summary"]["outlets"]["outlets"]) == 2 and len(pt["planes"]) == 2
        # the dye: the box's outlets point at the bed, so a good part of the fan's air enters the print zone
        air = pt["summary"]["fan_air"]
        print(air)
        assert 0.05 < air["to_print"] < 1.5 and 0 < air["strength"] <= 1
    # more flow needs more pressure
    dps = [pt["summary"]["inlets"][0]["p_static_pa"] for pt in solved["points"]]
    assert dps[0] < dps[1] < dps[2]
    paths = json.load(open(tmp_path / "cfd" / "streams.json"))
    assert len(paths["lines"]) > 10 and paths["max_speed"] > 0
    assert all(len(ln["points"]) == len(ln["speed"]) > 3 for ln in paths["lines"])
    rep = json.load(open(tmp_path / "cfd" / "cfd.json"))
    out = job.operating(solved, rep, setup)
    assert out["metrics"]["fan_air"]["to_print"] > 0
    assert 0 < out["fans"][0]["flow_lpm"] < out["fans"][0]["free_lpm"]
    json.dumps(out)


# ---------------------------------------------------------------- the API

@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATA", str(tmp_path))
    started = []
    real_start = server._start
    monkeypatch.setattr(server, "_start", lambda pid, j: started.append((pid, j)))
    srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"

    def call(path, method="GET"):
        req = urllib.request.Request(base + path, method=method, data=b"" if method != "GET" else None)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    yield call, started, tmp_path, real_start
    srv.shutdown()


def test_cfd_endpoints(api):
    call, started, data, _ = api
    pid = "0123456789ab"
    d = data / pid
    (d / "cfd").mkdir(parents=True)
    _, _, setup, _ = project()
    (d / "setup.json").write_text(json.dumps(setup))
    (d / "meta.json").write_text(json.dumps({"name": "box", "created": 1}))
    assert call(f"projects/{pid}/cfd/report")[0] == 404
    assert call(f"projects/{pid}/cfd/results")[0] == 404
    assert call(f"projects/{pid}/cfd/setup", "POST")[0] == 200
    assert call(f"projects/{pid}/cfd/run", "POST")[0] == 200
    assert started == [(pid, "cfd_setup"), (pid, "cfd")]
    (d / "cfd" / "cfd.json").write_text(json.dumps({**REPORT, "key": cfd_key(setup)}))
    solved = _solved()
    solved["key"] = cfd_key(setup, solve=True)
    (d / "cfd" / "solved.json").write_text(json.dumps(solved))
    code, rep = call(f"projects/{pid}/cfd/report")
    assert code == 200 and rep["stale"] is False
    code, res = call(f"projects/{pid}/cfd/results")
    assert code == 200 and res["stale"] is False and res["fans"][0]["flow_lpm"] > 0
    code, p = call(f"projects/{pid}")
    assert p["cfd"] == {"report": True, "results": True, "report_stale": False, "results_stale": False}
    setup["params"]["cfd_cell_mm"] = 0.8
    (d / "setup.json").write_text(json.dumps(setup))
    assert call(f"projects/{pid}")[1]["cfd"]["results_stale"] is True
    assert call(f"projects/{pid}/cancel", "POST")[0] == 400


def test_cancel_stops_the_job_and_what_it_started(api):
    call, _, data, _ = api
    pid = "0123456789ac"
    (data / pid).mkdir()
    (data / pid / "status.json").write_text(json.dumps({"job": "cfd", "state": "running", "message": "solving"}))
    # a job that has started a child of its own, like the worker starting mpirun
    proc = subprocess.Popen(["bash", "-c", "sleep 300 & wait"], start_new_session=True)
    server.JOBS[pid] = proc
    time.sleep(0.3)
    code, p = call(f"projects/{pid}/cancel", "POST")
    assert code == 200 and p["status"]["state"] == "error" and p["status"]["error"] == "cancelled"
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(proc.pid, 0)
