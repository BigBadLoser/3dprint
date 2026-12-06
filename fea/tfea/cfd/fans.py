"""Fan curves, the duct's pressure-drop curve, and where they meet.

Units here are SI as the solver uses them: flow in m^3/s, pressure in Pa.
`LPM` converts to litres per minute for display.
"""
from __future__ import annotations

import numpy as np

CFM = 4.719474e-4          # m^3/s per cubic foot per minute
INH2O = 249.0889           # Pa per inch of water
LPM = 1.0 / 60000.0        # m^3/s per litre per minute
RHO_AIR = 1.18             # kg/m^3 at 25 C
NU_AIR = 1.55e-5           # m^2/s at 25 C


def _curve(q_max: float, p_max: float, shape: float = 1.6, n: int = 11) -> np.ndarray:
    """(Q, dp) points from free delivery and shut-off, for fans whose sheet gives no curve.

    dp = p_max (1 - (Q / q_max)^shape): flat near shut-off and falling
    steeply towards free delivery, which is how small centrifugal blowers'
    published curves look. The shape is an assumption; the end points are data.
    """
    q = np.linspace(0, q_max, n)
    return np.column_stack([q, p_max * (1 - (q / q_max) ** shape)])


# name -> {"curve": (n,2) [m^3/s, Pa], "source": str}
FANS: dict[str, dict] = {
    "5015 blower": {
        "curve": _curve(4.59 * CFM, 0.866 * INH2O),
        "source": "Delta BFB0524HH (51x51x15 mm, 24 V, 6500 rpm): 4.59 CFM free delivery, 0.866 inH2O "
                  "(216 Pa) shut-off, from distributor listings of the Delta data sheet. Curve between the "
                  "two assumed (dp = p0 (1 - (Q/Q0)^1.6)). Unbranded 5015s vary widely: enter the curve of "
                  "the fan you use if you have it.",
    },
    "4010 blower": {
        "curve": _curve(3.0 * CFM, 0.564 * INH2O),
        "source": "Delta BFB0412HHA (40x40x10 mm, 12 V, 8500 rpm): 3.0 CFM free delivery, 0.564 inH2O "
                  "(140.5 Pa) shut-off, from the table in Delta's BFB 40x40x10 data sheet as distributors "
                  "list it. Curve between the two assumed, as for the 5015.",
    },
}
DEFAULT_FAN = "5015 blower"


def fan_dp(curve: np.ndarray, q) -> np.ndarray:
    """Fan pressure rise at flow q (linear between the curve's points, zero past free delivery)."""
    c = np.asarray(curve, dtype=float)
    return np.interp(q, c[:, 0], c[:, 1], right=0.0)


def scale_fan(curve: np.ndarray, speed: float) -> np.ndarray:
    """The curve at a fraction of full speed (fan laws: Q ~ n, dp ~ n^2).

    A PWM-driven fan at 60 % is roughly this at speed 0.6; at low duty the
    real fan departs from the laws.
    """
    c = np.asarray(curve, dtype=float)
    return np.column_stack([c[:, 0] * speed, c[:, 1] * speed ** 2])


def parallel(*curves: np.ndarray) -> np.ndarray:
    """Fans blowing into one duct: their flows add at equal pressure."""
    p = np.linspace(0, max(c[:, 1].max() for c in curves), 41)
    q = sum(np.interp(p, c[::-1, 1], c[::-1, 0]) for c in curves)
    return np.column_stack([q, p])[::-1]


def fit_system(q, dp) -> tuple[float, float]:
    """Duct pressure drop dp = a Q + b Q^2 through the origin, from solved points.

    The linear term is viscous loss, the square term the jets' dynamic
    pressure and turbulent loss. Least squares with both kept non-negative.
    """
    q, dp = np.asarray(q, dtype=float), np.asarray(dp, dtype=float)
    A = np.column_stack([q, q ** 2])
    (a, b), *_ = np.linalg.lstsq(A, dp, rcond=None)
    if a < 0:
        a, b = 0.0, float((q ** 2 @ dp) / (q ** 4).sum())
    elif b < 0:
        a, b = float((q @ dp) / (q ** 2).sum()), 0.0
    return float(a), float(b)


def operating_point(curve: np.ndarray, a: float, b: float) -> tuple[float, float]:
    """Flow and pressure where the fan curve meets the duct curve dp = a Q + b Q^2.

    The fan curve falls and the duct curve rises, so there is one crossing;
    found by bisection on the difference.
    """
    c = np.asarray(curve, dtype=float)
    lo, hi = 0.0, float(c[:, 0].max())
    f = lambda q: fan_dp(c, q) - (a * q + b * q * q)
    if f(hi) > 0:                     # the duct takes the fan's free delivery
        return hi, a * hi + b * hi * hi
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
    q = 0.5 * (lo + hi)
    return q, a * q + b * q * q


def system_curve_table(a: float, b: float, q_max: float, n: int = 21) -> list[list[float]]:
    q = np.linspace(0, q_max, n)
    return np.column_stack([q, a * q + b * q * q]).tolist()
