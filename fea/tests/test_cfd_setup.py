import json

import numpy as np

from test_cfd_domain import toolhead
from tfea.cad import Part
from tfea.cfd.setup import find_domain, write_report
from tfea.classify import Role


def test_from_parts_with_y_up(tmp_path):
    """The box toolhead built with +y up instead of +z: same duct, report back in CAD coordinates."""
    bodies, noz = toolhead()
    to_cad = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)     # frame z -> CAD y, frame y -> CAD -z
    parts, roles = [], {}
    for i, b in enumerate(bodies):
        v = b.verts @ to_cad.T
        parts.append(Part(i, b.name, [], None, 1, 1.0, v.mean(0), np.eye(3), np.array([v.min(0), v.max(0)]), v, b.tris))
        roles[i] = Role("mass" if b.kind == "fan" else "rigid" if b.kind == "hotend" else "mesh",
                        kind=b.kind if b.kind != "solid" else "printed part")
    parts.append(Part(len(parts), "rail", [], None, 1, 1.0, np.zeros(3), np.eye(3), np.zeros((2, 3)),
                      bodies[1].verts, bodies[1].tris))
    roles[len(parts) - 1] = Role("ground", kind="linear rail")
    dom, _ = find_domain(parts, roles, to_cad @ noz, up=(0, 1, 0), h=0.5, margin=10.0)
    assert len(dom.outlets) == 2
    rep = write_report(dom, str(tmp_path / "cfd.json"))
    back = json.load(open(tmp_path / "cfd.json"))
    assert back["fans"][0]["normal"] == [1.0, 0.0, 0.0]
    for o in back["outlets"]:
        assert o["normal"][1] < -0.9            # down is -y in this CAD
    assert rep["fan_curve"]["source"]
