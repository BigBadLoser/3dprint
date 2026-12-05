"""Beam section properties and the springs the gantry gives the rail block."""
import numpy as np
import pytest

from tfea.gantry import belt_stiffness, gantry_springs, motor_stiffness, section_from_grid, torsion_stiffness


def grid(mask, value):
    return np.where(mask, value, 0.0)


def test_solid_square_torsion_constant():
    h, a = 0.1, 10.0
    m = np.ones((100, 100), dtype=bool)
    J = torsion_stiffness(np.pad(grid(m, 1.0), 1), h)
    assert abs(J / a ** 4 - 0.1406) < 0.003


def test_closed_tube_follows_bredt():
    h, a, t = 0.1, 20.0, 1.0
    m = np.ones((200, 200), dtype=bool)
    m[10:-10, 10:-10] = False
    J = torsion_stiffness(np.pad(grid(m, 1.0), 1), h)
    mid = a - t
    bredt = 4 * (mid * mid) ** 2 * t / (4 * mid)
    assert abs(J / bredt - 1) < 0.06            # Bredt is the thin-wall limit


def test_slitting_a_tube_destroys_its_torsion_stiffness():
    h = 0.1
    m = np.ones((200, 200), dtype=bool)
    m[10:-10, 10:-10] = False
    closed = torsion_stiffness(np.pad(grid(m, 1.0), 1), h)
    m[95:105, :10] = False                       # a T-slot-like opening
    slit = torsion_stiffness(np.pad(grid(m, 1.0), 1), h)
    assert slit < closed / 20


def test_rectangle_bending_and_mass():
    h = 0.25
    m = np.ones((80, 40), dtype=bool)            # 20 x 10 mm
    s = section_from_grid(grid(m, 70000.0), grid(m, 26000.0), grid(m, 2.7), h)
    assert abs(s.EI_u / (70000 * 10 * 20 ** 3 / 12) - 1) < 1e-3
    assert abs(s.EI_v / (70000 * 20 * 10 ** 3 / 12) - 1) < 1e-3
    assert abs(s.mass_per_mm - 2.7e-3 * 200) < 1e-6


def test_midspan_springs_match_the_textbook():
    k = gantry_springs(EI_travel=2e9, EI_up=7e8, GJ=2e8, span=400.0, position=200.0, k_belt_y=1e12)
    assert abs(k["k_up"] - 48 * 7e8 / 400 ** 3) < 1e-6
    assert abs(k["k_travel"] / (48 * 2e9 / 400 ** 3) - 1) < 1e-6
    assert abs(k["k_twist"] - 4 * 2e8 / 400) < 1e-6
    assert abs(k["k_tilt_travel"] - 12 * 7e8 / 400) < 1e-6


def test_wider_belt_is_stiffer_but_the_motor_caps_it():
    (x6, y6), (x9, y9) = belt_stiffness(6, 370), belt_stiffness(9, 370)
    assert 90 < y6 < 130 and 1.3 < y9 / y6 < 1.5
    assert 0.85 < x6 / y6 < 0.97           # the gantry racks a little when the toolhead is pulled along the rail
    free = belt_stiffness(6, 370, k_rack=0.0)
    assert free[1] == pytest.approx(y6) and 0.7 < free[0] / y6 < 0.85    # more if only the belts resist it


def test_motor_stiffness_follows_torque_and_current():
    full = motor_stiffness(0.45, 2.0, 2.0)
    assert full == pytest.approx(50 * 0.45 * 1000 / (40 / (2 * np.pi)) ** 2)
    assert motor_stiffness(0.45, 2.0, 1.0) == pytest.approx(full / 2)
    soft, stiff = belt_stiffness(9, 380, k_motor=200.0), belt_stiffness(9, 380, k_motor=600.0)
    assert soft[0] < stiff[0] and soft[1] < stiff[1]


def test_four_motors_hold_both_directions_alike():
    x2, y2 = belt_stiffness(9, 370)
    x4, y4 = belt_stiffness(9, 370, motors=4)
    assert x4 == pytest.approx(y4) and y4 > 1.3 * y2


def test_beam_ends_that_give_soften_only_the_twist():
    stiff = gantry_springs(EI_travel=2e9, EI_up=7e8, GJ=2e8, span=400.0, position=200.0, k_belt_y=100.0)
    soft = gantry_springs(EI_travel=2e9, EI_up=7e8, GJ=2e8, span=400.0, position=200.0, k_belt_y=100.0, k_end=1e6)
    assert soft["k_twist"] == pytest.approx(1e6)       # each side: half the beam and its end, equally stiff
    assert all(soft[k] == stiff[k] for k in stiff if k != "k_twist")

