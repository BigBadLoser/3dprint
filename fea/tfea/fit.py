"""Fit the printer-side assumptions to a measured resonance test.

What the CAD cannot tell us - how stiff the belts and the rail really are, how
much damping there is, how stiff the printed plastic turned out - is adjusted
until the model's response at the accelerometer matches what Klipper measured.
Only the fast re-solve is needed, so hundreds of trials take seconds.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares

# what may be adjusted: (label, setup keys it scales together, lower, upper multiplier)
KNOBS = {
    "k_belt": ("belt stiffness along the rail", ("k_belt",), 0.1, 10.0),
    "k_belt_y": ("belt stiffness in gantry travel", ("k_belt_y",), 0.1, 10.0),
    "k_rail": ("rail block stiffness", ("k_rail_radial", "k_rail_lateral", "k_rail_roll"), 0.03, 10.0),
    # what resists the toolhead nodding about the X beam, besides the beam's own twisting
    "k_nod": ("beam end and rail block against nodding", ("k_beam_end", "k_rail_roll"), 0.03, 10.0),
    "printed_E": ("stiffness of the printed parts", ("printed_E",), 0.2, 3.0),
    # no further than the quick update can follow from the analysed stiffness
    "joint_stiffness": ("stiffness of the screw joints", ("joint_stiffness",), 0.33, 3.0),
    "damping": ("damping ratio, shaken along the rail", ("damping",), 0.1, 4.0),
    "damping_y": ("damping ratio, shaken in gantry travel", ("damping_y",), 0.1, 4.0),
}
PRIOR = 0.05          # pull towards the starting values, per natural-log unit of change
FLOOR = 0.03          # fraction of the peak below which a curve is treated as flat (noise)


def relative_amplitude(m: dict) -> tuple[np.ndarray, np.ndarray]:
    """(frequency, motion per unit shake up to an unknown factor) from a stored measurement.

    Klipper's test shakes with acceleration proportional to frequency, so the
    measured power is transmissibility squared times frequency squared; a
    calibration_data file has already been divided by frequency once.
    """
    f, psd = np.asarray(m["freq_hz"], dtype=float), np.asarray(m["psd"], dtype=float)
    power = 1.0 if m.get("normalized") else 2.0
    with np.errstate(divide="ignore", invalid="ignore"):
        amp = np.sqrt(np.maximum(psd, 0.0) / np.maximum(f, 1e-9) ** power)
    return f, np.where(f > 0, amp, 0.0)


def excited_to(f: np.ndarray, psd: np.ndarray) -> float:
    """Where the shaking stopped: Klipper sweeps to 133 Hz unless told otherwise,
    and what the file holds beyond that is only noise."""
    for i in np.nonzero(f > 40.0)[0][:-3]:
        if psd[i + 3] < psd[i] / 10.0 and np.median(psd[i + 3:i + 9]) < psd[i] / 10.0:
            return float(f[i]) - 3.0
    return float(f[-1])


def _log_floor(a: np.ndarray) -> np.ndarray:
    return np.log(np.maximum(a, FLOOR * a.max()))


class Problem:
    def __init__(self, rig, measured: dict, f_lo: float = 10.0, f_hi: float = 200.0, knobs=None):
        self.rig = rig
        self.p0 = rig.filled()
        self.knobs = list(knobs or KNOBS)
        self.axes = {}
        for ax in ("x", "y"):
            m = measured.get(ax)
            if not m:
                continue
            f, a = relative_amplitude(m)
            top = min(f_hi, excited_to(f, np.asarray(m["psd"], dtype=float)))
            self.top = min(getattr(self, "top", f_hi), top)
            sel = (f >= f_lo) & (f <= top)
            if sel.sum() < 10 or a[sel].max() <= 0:
                continue
            # thin dense data: 0.5 Hz steps are plenty and keep every trial fast
            step = max(1, int(round(0.5 / max(np.median(np.diff(f[sel])), 1e-6))))
            f, a = f[sel][::step], a[sel][::step]
            lb = _log_floor(a)
            self.axes[ax] = (f, lb - lb.mean())
        if not self.axes:
            raise ValueError("no measured resonance data between %.0f and %.0f Hz to fit to" % (f_lo, f_hi))
        if "y" not in self.axes and "k_belt_y" in self.knobs:
            self.knobs.remove("k_belt_y")       # nothing measured that could pin it down
        if "x" not in self.axes and "k_belt" in self.knobs:
            self.knobs.remove("k_belt")
        for ax, knob in (("x", "damping"), ("y", "damping_y")):
            if ax not in self.axes and knob in self.knobs:
                self.knobs.remove(knob)
        self.lo = np.log([KNOBS[k][2] for k in self.knobs])
        self.hi = np.log([KNOBS[k][3] for k in self.knobs])

    def params(self, x) -> dict:
        p = dict(self.p0)
        for name, v in zip(self.knobs, x):
            for key in KNOBS[name][1]:
                p[key] = p[key] * float(np.exp(v))      # a setting two knobs share takes both factors
        return p

    def curves(self, x) -> dict:
        p = self.params(x)
        red, _ = self.rig.solve(p, detail=False)
        zeta = {"x": p["damping"], "y": p["damping_y"]}
        return {ax: self.rig.response_axis(red, f, zeta[ax], ax) for ax, (f, _) in self.axes.items()}

    def misfit(self, x) -> np.ndarray:
        """Difference in log amplitude, the unknown overall factor of the measurement removed."""
        out = []
        for ax, model in self.curves(x).items():
            la = _log_floor(model)
            out.append((la - la.mean()) - self.axes[ax][1])
        return np.concatenate(out)

    def residual(self, x) -> np.ndarray:
        r = self.misfit(x)
        return np.concatenate([r / np.sqrt(len(r)), PRIOR * np.asarray(x)])


def _search(prob: Problem, starts, progress) -> np.ndarray:
    best = None
    for i, x0 in enumerate(starts):
        progress(f"fitting to the measurement: start {i + 1} of {len(starts)}")
        sol = least_squares(prob.residual, np.clip(x0, prob.lo + 1e-6, prob.hi - 1e-6),
                            bounds=(prob.lo, prob.hi), x_scale=0.3, diff_step=1e-3, max_nfev=200)
        if best is None or sol.cost < best.cost:
            best = sol
    return best.x


def fit(rig, measured: dict, progress=lambda m: None, f_lo: float = 10.0, f_hi: float = 200.0) -> dict:
    """Best-fitting assumptions. Returns old and new values and how well each matches."""
    if rig.sensor_node is None:
        raise ValueError("the model does not know where the accelerometer is: set its position first")
    prob = Problem(rig, measured, f_lo, f_hi)
    n = len(prob.knobs)
    rms = lambda p, x: float(np.sqrt(np.mean(p.misfit(x) ** 2)))
    before = rms(prob, np.zeros(n))
    # The landscape has a dip wherever a model peak lines up with a measured one,
    # so start from several stiffness guesses and keep the best.
    starts = [np.zeros(n)]
    stiff = [i for i, k in enumerate(prob.knobs) if k in ("k_belt", "k_belt_y", "k_rail", "k_nod", "joint_stiffness")]
    for i in stiff:
        for s in (-1.2, -0.6, 0.6, 1.2):
            x = np.zeros(n)
            x[i] = s
            starts.append(x)
    rng = np.random.default_rng(0)
    for _ in range(8):
        x = np.zeros(n)
        x[stiff] = rng.uniform(-1.4, 1.4, len(stiff))
        starts.append(x)
    x = _search(prob, starts, progress)

    # A setting the measurement cannot see (moving it by half changes nothing)
    # stays as it was instead of drifting to an arbitrary value.
    e0 = rms(prob, x)
    blind = []
    for i, name in enumerate(prob.knobs):
        worse = 0.0
        for step in (-0.4, 0.4):
            y = x.copy()
            y[i] = np.clip(y[i] + step, prob.lo[i], prob.hi[i])
            worse = max(worse, rms(prob, y) - e0)
        if worse < 0.02 * e0 + 1e-4:
            blind.append(name)
    if blind and len(blind) < n:
        kept = [k for k in prob.knobs if k not in blind]
        x_kept = np.array([v for k, v in zip(prob.knobs, x) if k not in blind])
        prob = Problem(rig, measured, f_lo, f_hi, kept)
        x = _search(prob, [x_kept, np.zeros(len(kept))], progress)
    elif blind:
        x = np.zeros(n)

    new = prob.params(x)
    changes = []
    for name, v in zip(prob.knobs, x):
        label, keys, lo, hi = KNOBS[name]
        changes.append({"name": name, "label": label, "keys": list(keys),
                        "old": {k: float(prob.p0[k]) for k in keys},
                        "new": {k: float(new[k]) for k in keys},
                        "factor": float(np.exp(v)),
                        "at_limit": bool(v - np.log(lo) < 1e-3 or np.log(hi) - v < 1e-3)})
    return {"axes": sorted(prob.axes), "range_hz": [f_lo, round(prob.top)], "changes": changes,
            "undetermined": [{"name": k, "label": KNOBS[k][0]} for k in blind],
            "params": {k: float(new[k]) for c in changes for k in c["keys"]},
            "error": {"before": before, "after": rms(prob, x)}}
