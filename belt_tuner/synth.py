# synth: a made-up toolhead accelerometer for the tests and the desk
# simulator. Standstill noise with a fan line, taps that ring the toolhead's
# own resonance, and plucks that ring at the belt's note and its octave
# (plus a little of the toolhead, as a real pluck does).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import numpy as np


class Printer:
    def __init__(self, rate=3200.0, hum=95.0, resonance=132.0, seed=1):
        self.rate = rate
        self.hum = hum
        self.resonance = resonance
        self.rng = np.random.default_rng(seed)
        self.n = 0
        self.tones = []     # (start sample, freq, amplitude, tau, direction)
        self.bursts = []    # (start sample, amplitude, tau): broadband thumps
        self.hums = [(hum, 2.0)]

    def _ring(self, freq, amp, tau, direction=None):
        d = np.array(direction if direction is not None
                     else self.rng.normal(size=3), dtype=float)
        self.tones.append((self.n, freq, amp, tau, d / np.linalg.norm(d)))

    def tap(self, amp=40.0):
        self._ring(self.resonance, amp, 0.05)
        self._ring(self.resonance * 2.9, amp * 0.6, 0.02)

    def knock(self, amp=20.0):
        self._ring(self.resonance, amp, 0.04)
        self._ring(71.0, amp * 0.5, 0.03)

    def pluck(self, hz, amp=6.0, octave=0.8, tau=0.25):
        hz *= 1 + self.rng.normal() * 0.001
        self._ring(hz, amp, tau)
        self._ring(2 * hz, amp * octave, tau * 0.7)
        self._ring(self.resonance, amp * 2.0, 0.04)

    def faint_pluck(self, hz, other=None, amp=1.6, tau=0.13):
        """A pluck as a far-away accelerometer hears it: a broadband thump
        that is gone in a tenth of a second, the toolhead ringing briefly,
        and the belt's note barely above the noise. other: a second faint
        note that does not belong to the belt."""
        self.bursts.append((self.n, 60.0, 0.03))
        self._ring(self.resonance, 12.0, 0.04)
        self._ring(hz * (1 + self.rng.normal() * 0.001), amp, tau)
        if other:
            self._ring(other, amp, tau)

    def read(self, seconds):
        """Next stretch of samples: (times, N x 3)."""
        m = int(round(seconds * self.rate))
        idx = self.n + np.arange(m)
        t = idx / self.rate
        x = self.rng.normal(scale=1.0, size=(m, 3))
        for hz, amp in self.hums:
            x[:, 0] += amp * np.sin(2 * np.pi * hz * t)
        for start, amp, tau in self.bursts:
            dt = (idx - start) / self.rate
            live = dt >= 0
            x[live] += (amp * np.exp(-dt[live] / tau))[:, None] \
                * self.rng.normal(size=(int(live.sum()), 3))
        self.bursts = [b for b in self.bursts
                       if (idx[-1] - b[0]) / self.rate < 10 * b[2]]
        keep = []
        for start, freq, amp, tau, d in self.tones:
            dt = (idx - start) / self.rate
            live = dt >= 0
            if live.any():
                y = amp * np.exp(-dt[live] / tau) * np.sin(2 * np.pi * freq * dt[live])
                x[live] += y[:, None] * d
            if (idx[-1] - start) / self.rate < 8 * tau:
                keep.append((start, freq, amp, tau, d))
        self.tones = keep
        self.n += m
        return t, x
