"""Fluid domain on a toolhead made of boxes: a blower, a duct with two holes, a hotend."""
import numpy as np
import pytest

from tfea.cfd.domain import Body, Grid, build_domain, fan_outlet, openness, up_frame, voxelize


def box(lo, hi):
    """Closed triangle surface of an axis-aligned box, normals outwards."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    v = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    t = []
    for a, b, c, d in quads:
        t += [(a, b, c), (a, c, d)]
    return v, np.array(t)


def merge(*boxes):
    vs, ts, off = [], [], 0
    for v, t in boxes:
        vs.append(v)
        ts.append(t + off)
        off += len(v)
    return np.vstack(vs), np.vstack(ts)


def blower():
    """A 20 x 20 x 10 blower open on its +x side (x = -10), walls 1 mm."""
    return merge(box((-30, -10, 20), (-10, 10, 21)), box((-30, -10, 29), (-10, 10, 30)),
                 box((-30, -10, 21), (-29, 10, 29)), box((-29, -10, 21), (-10, -9, 29)),
                 box((-29, 9, 21), (-10, 10, 29)))


def toolhead():
    """Blower into a closed tube along x with two 3 x 6 mm holes underneath, either side of the hotend."""
    fv, ft = blower()
    tube = [box((-10, -10, 29), (11, 10, 30)), box((-10, -10, 20), (11, -9, 29)), box((-10, 9, 20), (11, 10, 29)),
            box((10, -9, 20), (11, 9, 29)),
            # floor at z 20..21 with holes x -6..-3 and 3..6, y -3..3
            box((-10, -9, 20), (-6, 9, 21)), box((-3, -9, 20), (3, 9, 21)), box((6, -9, 20), (10, 9, 21)),
            box((-6, -9, 20), (-3, -3, 21)), box((-6, 3, 20), (-3, 9, 21)),
            box((3, -9, 20), (6, -3, 21)), box((3, 3, 20), (6, 9, 21))]
    bodies = [Body("blower", "fan", fv, ft)]
    bodies += [Body(f"duct{i}", "solid", v, t) for i, (v, t) in enumerate(tube)]
    hv, ht = box((-2, -2, 0.5), (2, 2, 15))
    bodies.append(Body("heater", "hotend", hv, ht))
    return bodies, np.array([0.0, 0.0, 0.5])


def test_voxelize_box_volume():
    v, t = box((0.2, 0.2, 0.2), (5.2, 3.2, 2.2))
    g = Grid(np.zeros(3), 0.5, (12, 8, 6))
    assert voxelize(v, t, g).sum() * 0.125 == pytest.approx(30.0, rel=1e-9)


def test_voxelize_tolerates_a_missing_face():
    v, t = box((0.2, 0.2, 0.2), (5.2, 3.2, 2.2))
    g = Grid(np.zeros(3), 0.5, (12, 8, 6))
    assert voxelize(v, t[2:], g).sum() * 0.125 == pytest.approx(30.0, rel=0.05)


def test_up_frame():
    R = up_frame([0, 0, 1])
    assert np.allclose(R, np.eye(3))
    R = up_frame([0, -1, 0])
    assert np.allclose(R @ [0, -1, 0], [0, 0, 1]) and np.allclose(R @ R.T, np.eye(3))


def test_blower_outlet_found():
    v, t = blower()
    port = fan_outlet("b", v, t)
    assert port is not None and port.rim
    assert np.allclose(port.normal, [1, 0, 0], atol=1e-6)
    assert abs(port.axis[2]) == pytest.approx(1.0)
    # the opening inside the rim: 18 x 8 mm (to the 0.25 mm raster)
    assert sorted([port.width, port.height]) == pytest.approx([8.0, 18.0], abs=0.6)


def test_axial_fan_has_no_outlet():
    # a square frame around a hole, open along its axis only
    v, t = merge(box((0, 0, 0), (40, 4, 10)), box((0, 36, 0), (40, 40, 10)), box((0, 4, 0), (4, 36, 10)),
                 box((36, 4, 0), (40, 36, 10)))
    assert fan_outlet("axial", v, t) is None


def test_openness_counts_lines_of_sight():
    blocked = np.zeros((9, 9, 9), bool)
    assert openness(blocked)[4, 4, 4] == 26
    blocked[:, :, :] = True
    blocked[1:8, 1:8, 1:8] = False
    assert openness(blocked)[4, 4, 4] == 0
    blocked[4, 4, 8] = False                       # a hole straight up
    assert openness(blocked)[4, 4, 4] == 1


def test_duct_and_outlets():
    bodies, noz = toolhead()
    dom = build_domain(bodies, noz, h=0.5, margin=10.0)
    assert len(dom.ports) == 1 and dom.inlets[0].any()
    rep = dom.report()
    # tube interior: 20 x 18 x 8 mm, plus the holes
    assert 2.5 < rep["duct_cm3"] < 3.3
    assert len(dom.outlets) == 2
    sides = sorted(o.side for o in dom.outlets)
    assert sides == ["left", "right"]
    for o in dom.outlets:
        assert o.normal[2] < -0.9                  # both blow down
        assert o.area == pytest.approx(18.0, rel=0.25)
        assert abs(abs(o.centre[0]) - 4.5) < 1.0
    assert dom.hot.sum() * 0.125 == pytest.approx(4 * 4 * 14.5, rel=0.1)


def test_inlet_area_matches_the_duct_mouth():
    bodies, noz = toolhead()
    dom = build_domain(bodies, noz, h=0.5, margin=10.0)
    assert dom.inlet_area[0] == pytest.approx(18 * 8, rel=0.1)
