"""From an imported toolhead (tfea parts and their roles) to a CFD domain and case."""
from __future__ import annotations

import json
import os

import numpy as np

from ..cad import Part
from ..classify import Role
from .domain import Body, Domain, build_domain, up_frame
from .fans import DEFAULT_FAN, FANS


def bodies_from_parts(parts: list[Part], roles: dict[int, Role], frame: np.ndarray) -> list[Body]:
    """Every part that is on the toolhead, in frame coordinates, tagged fan / hotend / solid.

    Ignored alternates and the frame (rail, extrusion) are left out; screws
    stay in, they are small but they do sit in ducts.
    """
    out = []
    for p in parts:
        r = roles[p.id]
        if r.role in ("ignore", "ground") or p.tris is None or len(p.tris) == 0:
            continue
        kind = r.kind if r.kind in ("fan", "hotend") else "solid"
        out.append(Body(p.name, kind, p.verts.astype(float) @ frame.T, p.tris,
                        "" if kind != "fan" else (r.group if r.group and "#" not in r.group else "")))
    return out


def find_domain(parts: list[Part], roles: dict[int, Role], nozzle, up=(0, 0, 1), **kw) -> tuple[Domain, list[Body]]:
    frame = up_frame(up)
    bodies = bodies_from_parts(parts, roles, frame)
    return build_domain(bodies, frame @ np.asarray(nozzle, dtype=float), frame=frame, **kw), bodies


def fan_type(port) -> str:
    """The stock fan a blower of this size most likely is: 5015 (51 mm square) or 4010 (40 mm)."""
    side = max(port.box_hi[:2] - port.box_lo[:2])
    return "5015 blower" if side >= 45.0 else "4010 blower"


def write_report(dom: Domain, path: str, fan: str | list = DEFAULT_FAN, extra: dict | None = None) -> dict:
    """The domain's findings as JSON for the UI, in CAD coordinates. `fan`: one type for all, or one per blower."""
    rep = dom.report()
    R = dom.frame
    types = fan if isinstance(fan, list) else [fan] * len(rep["fans"])
    for f, port, t in zip(rep["fans"], dom.ports, types):
        for k in ("centre", "normal", "axis"):
            f[k] = (np.array(f[k]) @ R).round(4).tolist()
        f["size_mm"] = (port.box_hi - port.box_lo).round(1).tolist()
        f["type"], f["type_auto"] = t, fan_type(port)
    fan = types[0] if types else DEFAULT_FAN
    for o in rep["outlets"]:
        for k in ("centre", "normal", "aim"):
            o[k] = (np.array(o[k]) @ R).round(3).tolist()
    rep["frame"] = R.tolist()
    rep["fan_curve"] = {"name": fan, "curve": FANS[fan]["curve"].tolist(), "source": FANS[fan]["source"]}
    rep.update(extra or {})
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    rep = _no_nan(rep)
    with open(path, "w") as f:
        json.dump(rep, f)
    return rep


def _no_nan(x):
    """JSON has no NaN: an outlet that never reaches the bed aims at null."""
    if isinstance(x, dict):
        return {k: _no_nan(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_no_nan(v) for v in x]
    if isinstance(x, float) and x != x:
        return None
    return x
