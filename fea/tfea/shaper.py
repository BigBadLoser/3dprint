"""Input shaper recommendation from a frequency response.

This follows the method of Klipper's shaper calibration (shaper_defs.py and
shaper_calibrate.py, GPL-3.0): for each shaper type, pick the frequency that
best trades leftover vibration against smoothing, then pick the type. The
numbers are therefore directly comparable with what `SHAPER_CALIBRATE`
prints for a measured resonance test.
"""
from __future__ import annotations

import math

import numpy as np

SHAPER_DAMPING = 0.1                 # damping ratio the shaper is designed for
TEST_DAMPING = (0.075, 0.1, 0.15)    # robustness: the worst of these counts
VIBRATION_REDUCTION = 20.0
TARGET_SMOOTHING = 0.12
SCV = 5.0                            # square corner velocity, mm/s
MAX_FREQ = 200.0


def _zv(f, z):
    df = math.sqrt(1 - z * z)
    K = math.exp(-z * math.pi / df)
    td = 1 / (f * df)
    return [1, K], [0, .5 * td]


def _mzv(f, z):
    df = math.sqrt(1 - z * z)
    K = math.exp(-.75 * z * math.pi / df)
    td = 1 / (f * df)
    a1 = 1 - 1 / math.sqrt(2)
    return [a1, (math.sqrt(2) - 1) * K, a1 * K * K], [0, .375 * td, .75 * td]


def _ei(f, z, v=0.05):
    df = math.sqrt(1 - z * z)
    K = math.exp(-z * math.pi / df)
    td = 1 / (f * df)
    a1 = .25 * (1 + v)
    return [a1, .5 * (1 - v) * K, a1 * K * K], [0, .5 * td, td]


def _ei2(f, z, v=0.05):
    df = math.sqrt(1 - z * z)
    K = math.exp(-z * math.pi / df)
    td = 1 / (f * df)
    V2 = v * v
    X = (V2 * (math.sqrt(1 - V2) + 1)) ** (1 / 3)
    a1 = (3 * X * X + 2 * X + 3 * V2) / (16 * X)
    a2 = (.5 - a1) * K
    return [a1, a2, a2 * K, a1 * K ** 3], [0, .5 * td, td, 1.5 * td]


def _ei3(f, z, v=0.05):
    df = math.sqrt(1 - z * z)
    K = math.exp(-z * math.pi / df)
    td = 1 / (f * df)
    K2 = K * K
    a1 = 0.0625 * (1 + 3 * v + 2 * math.sqrt(2 * (v + 1) * v))
    a2 = 0.25 * (1 - v) * K
    a3 = (0.5 * (1 + v) - 2 * a1) * K2
    return [a1, a2, a3, a2 * K2, a1 * K2 * K2], [0, .5 * td, td, 1.5 * td, 2 * td]


# name, pulse generator, lowest frequency worth trying
SHAPERS = (("zv", _zv, 21.0), ("mzv", _mzv, 23.0), ("ei", _ei, 29.0),
           ("2hump_ei", _ei2, 39.0), ("3hump_ei", _ei3, 48.0))


def shaper_response(A, T, damping: float, freqs: np.ndarray) -> np.ndarray:
    """Fraction of vibration amplitude left by the shaper at each frequency."""
    A, T = np.asarray(A, float), np.asarray(T, float)
    omega = 2 * np.pi * freqs
    decay = damping * omega
    omega_d = omega * math.sqrt(1 - damping ** 2)
    W = A * np.exp(np.outer(-decay, T[-1] - T))
    S = (W * np.sin(np.outer(omega_d, T))).sum(axis=1)
    C = (W * np.cos(np.outer(omega_d, T))).sum(axis=1)
    return np.sqrt(S * S + C * C) / A.sum()


def remaining_vibration(A, T, damping: float, freqs: np.ndarray, psd: np.ndarray) -> float:
    vals = shaper_response(A, T, damping, freqs)
    threshold = psd.max() / VIBRATION_REDUCTION
    total = np.maximum(psd - threshold, 0).sum()
    return float(np.maximum(vals * psd - threshold, 0).sum() / total) if total > 0 else 0.0


def smoothing(A, T, accel: float = 5000.0, scv: float = SCV) -> float:
    """How much the shaper rounds corners (mm) at the given acceleration."""
    A, T = np.asarray(A, float), np.asarray(T, float)
    ts = (A * T).sum() / A.sum()
    late = T >= ts
    dt = T[late] - ts
    o90 = (A[late] * (scv + .5 * accel * dt) * dt).sum() / A.sum() * math.sqrt(2)
    o180 = (A[late] * .5 * accel * dt * dt).sum() / A.sum()
    return float(max(o90, o180))


def max_accel(A, T, scv: float = SCV) -> float:
    """Highest acceleration that keeps smoothing under Klipper's target."""
    lo, hi = 1.0, 1.0
    while smoothing(A, T, hi, scv) <= TARGET_SMOOTHING and hi < 1e7:
        lo, hi = hi, hi * 2
    while hi - lo > 1.0:
        mid = .5 * (lo + hi)
        lo, hi = (mid, hi) if smoothing(A, T, mid, scv) <= TARGET_SMOOTHING else (lo, mid)
    return lo


def fit(name: str, make, f_min: float, freqs: np.ndarray, psd: np.ndarray) -> dict:
    results = []
    for f in np.arange(f_min, MAX_FREQ, 0.2)[::-1]:
        A, T = make(f, SHAPER_DAMPING)
        vib = max(remaining_vibration(A, T, z, freqs, psd) for z in TEST_DAMPING)
        sm = smoothing(A, T)
        results.append({"name": name, "freq": float(f), "vibration": vib, "smoothing": sm,
                        "score": sm * (vib ** 1.5 + vib * .2 + .01), "pulses": (A, T)})
    best = None
    for r in results:          # high frequency first: later ones win ties on vibration
        if best is None or best["vibration"] > r["vibration"]:
            best = r
    chosen = best
    for r in reversed(results):
        if r["vibration"] < best["vibration"] * 1.1 and r["score"] < chosen["score"]:
            chosen = r
    A, T = chosen.pop("pulses")
    chosen["max_accel"] = round(max_accel(A, T) / 100.0) * 100.0
    return {k: v for k, v in chosen.items()}


def recommend(freqs, psd) -> dict:
    """Best shaper for a response. `psd` is power (amplitude squared) per frequency."""
    freqs, psd = np.asarray(freqs, float), np.asarray(psd, float)
    keep = (freqs <= MAX_FREQ) & (freqs > 0)
    freqs, psd = freqs[keep], psd[keep]
    fits = [fit(name, make, f_min, freqs, psd) for name, make, f_min in SHAPERS]
    best = None
    for s in fits:
        if best is None or s["score"] * 1.2 < best["score"] or (
                s["score"] * 1.05 < best["score"] and s["smoothing"] * 1.1 < best["smoothing"]):
            best = s
    return {"best": best["name"], "shapers": fits}
