"""The shaper suggestion follows Klipper's method; check it on a textbook resonance."""
import numpy as np

from tfea.shaper import SHAPERS, max_accel, recommend, shaper_response, smoothing


def resonance(f, fn, zeta):
    r = f / fn
    return 1 / ((1 - r * r) ** 2 + (2 * zeta * r) ** 2)     # power


def test_each_shaper_cancels_its_design_frequency():
    for name, make, _ in SHAPERS:
        A, T = make(50.0, 0.1)
        left = shaper_response(A, T, 0.1, np.array([50.0]))[0]
        assert left < 0.06, name


def test_single_resonance_gets_a_shaper_at_that_frequency():
    f = np.arange(5, 200, 0.5)
    rec = recommend(f, resonance(f, 50.0, 0.05))
    by = {s["name"]: s for s in rec["shapers"]}
    assert abs(by["zv"]["freq"] - 50) < 2
    assert abs(by["mzv"]["freq"] - 50) < 4
    assert rec["best"] in ("zv", "mzv")
    # stronger shapers must run at a higher frequency to limit smoothing, and still allow less
    assert by["ei"]["max_accel"] < by["mzv"]["max_accel"] < by["zv"]["max_accel"]


def test_stiffer_resonance_allows_more_acceleration():
    f = np.arange(5, 200, 0.5)
    lo = recommend(f, resonance(f, 40.0, 0.05))
    hi = recommend(f, resonance(f, 80.0, 0.05))
    acc = lambda rec: next(s["max_accel"] for s in rec["shapers"] if s["name"] == "mzv")
    assert acc(hi) > 2.5 * acc(lo)


def test_max_accel_sits_at_the_smoothing_target():
    A, T = SHAPERS[1][1](60.0, 0.1)
    a = max_accel(A, T)
    assert abs(smoothing(A, T, a) - 0.12) < 1e-3
