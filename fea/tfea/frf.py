"""Frequency response from modal results."""
from __future__ import annotations

import numpy as np


def transmissibility(f_hz, mode_hz, phi_out, gamma, zeta: float) -> np.ndarray:
    """Output motion per unit base motion, by modal superposition.

    The whole support (rail and belt anchor) is shaken in one direction; `gamma`
    are the modal participation factors for that direction and `phi_out` the
    mass-normalised mode shape components at the output point, taken in the same
    direction. Returns the complex ratio of absolute output motion to base motion,
    which is the same for displacement and acceleration.
    """
    w = 2 * np.pi * np.asarray(f_hz, dtype=float)[:, None]
    wn = 2 * np.pi * np.asarray(mode_hz, dtype=float)[None, :]
    q = np.asarray(gamma)[None, :] * w ** 2 / (wn ** 2 - w ** 2 + 2j * zeta * wn * w)
    return 1.0 + (q * np.asarray(phi_out)[None, :]).sum(axis=1)
