import numpy as np
import pytest

from tfea.cfd.fans import CFM, DEFAULT_FAN, FANS, LPM, fan_dp, fit_system, operating_point, parallel, scale_fan


def test_default_5015_curve_end_points():
    c = FANS[DEFAULT_FAN]["curve"]
    assert c[0, 1] == pytest.approx(0.866 * 249.0889)       # shut-off pressure, Pa
    assert c[-1, 0] == pytest.approx(4.59 * CFM)            # free delivery
    assert c[-1, 1] == 0.0
    assert np.all(np.diff(c[:, 1]) < 0)
    assert "Delta" in FANS[DEFAULT_FAN]["source"]


def test_fit_recovers_a_quadratic_duct():
    q = np.array([0.5, 1.0, 1.5]) * 1e-3
    a, b = 2e4, 3e7
    assert fit_system(q, a * q + b * q * q) == pytest.approx((a, b), rel=1e-6)


def test_operating_point_on_a_linear_fan():
    # fan: 200 Pa at 0, nothing at 2e-3 m^3/s; duct: dp = 1e5 Q -> Q = 2e-3 / 2 * ... exactly 1e-3, 100 Pa
    fan = np.array([[0.0, 200.0], [2e-3, 0.0]])
    q, p = operating_point(fan, 1e5, 0.0)
    assert q == pytest.approx(1e-3, rel=1e-6) and p == pytest.approx(100.0, rel=1e-6)


def test_operating_point_quadratic_duct_on_5015():
    fan = FANS[DEFAULT_FAN]["curve"]
    q, p = operating_point(fan, 0.0, 5e7)
    assert p == pytest.approx(fan_dp(fan, q), rel=1e-6)
    assert 0 < q / LPM < 4.59 * CFM / LPM


def test_two_fans_in_parallel_double_the_flow():
    fan = FANS[DEFAULT_FAN]["curve"]
    two = parallel(fan, fan)
    assert fan_dp(two, 2 * 1e-3) == pytest.approx(fan_dp(fan, 1e-3), rel=0.02)


def test_fan_laws():
    fan = FANS[DEFAULT_FAN]["curve"]
    half = scale_fan(fan, 0.5)
    assert half[0, 1] == pytest.approx(fan[0, 1] / 4) and half[-1, 0] == pytest.approx(fan[-1, 0] / 2)
