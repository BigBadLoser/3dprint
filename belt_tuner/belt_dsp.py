# belt_dsp: turn a live accelerometer stream into belt pluck frequencies.
#
# Pure numpy, no Klipper imports, so the same code runs inside Klipper
# (belt_tuner.py), in the desk simulator (dev_server.py), over recordings
# (replay.py) and in the tests.
#
# A session walks through three phases:
#
#   noise  hands off; the standstill spectrum (fans, motor hum) is learned
#          so steady lines can be divided out of every later measurement
#   tap    a few taps on the toolhead; their ringing gives the toolhead's
#          own resonances, which a pluck also excites and which must not be
#          mistaken for the belt
#   tune   every pluck is found, judged and measured; accepted plucks go to
#          the selected belt
#
# A plucked span rings at f = (1/2L) sqrt(T/m), and L follows the axis the
# belt drives. Plucking one belt at a few positions (the "sweep") therefore
# gives a straight line 1/f against position: a note that does not move with
# position is not the belt, the slope is the tension, and the intercept is
# the fixed part of the span, so tension can be shown without a ruler.
#
# The toolhead feels the
# sideways force at f and the tension ripple at 2f, so the estimator works
# on the harmonic family and prefers the lowest member that is really there.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections
import math

import numpy as np

PHASES = ("noise", "tap", "tune")

DEFAULTS = {
    "target": 110.0,        # Hz the belts should reach; a list = one per group
    "tolerance": 0.5,       # Hz, "on target" window
    "band": (50.0, 250.0),  # Hz searched for the belt's note
    "belts": ("A", "B"),
    "groups": None,         # [(name, [belts])]: belts that must match each
                            # other, e.g. the two X and the two Y belts of a
                            # cross gantry. None = all belts are one group
    "window": 0.4,          # s of ringing analysed per pluck
    "skip": 0.06,           # s ignored after the finger lets go
    "thresh": 8.0,          # onset = band power this many times the floor
    "noise_time": 3.0,      # s of hands-off recording
    "taps": 3,              # taps wanted before tuning
    "min_snr": 20.0,        # peak power over background for a valid pluck
    "min_stack": 1.5,       # the same, for five faint plucks read together
                            # (fewer plucks need proportionally more)
    "min_clarity": 0.25,    # share of the ringing that is the note itself
    "min_ring": 0.04,       # s, shorter ringing is a knock, not a string
    "span": 0.0,            # mm free span, 0 = no tension estimate (a
                            # sweep replaces it for that belt)
    "axes": None,           # per group: "x"/"y", the axis that changes the
                            # belts' span, or None
    "mass": 0.0084,         # kg/m (GT2: 6 mm ~0.0084, 9 mm ~0.0126)
}

HOP = 0.03          # s, onset detector step
KEEP = 6.0          # s of samples kept
TAP_WINDOW = 0.25   # s of ringing analysed per tap
TAP_SKIP = 0.004
TAP_WEIGHT = 0.5    # exponent applied to the tap response when whitening
MAX_PLUCKS = 40     # per belt
RECENT = 5          # plucks behind the displayed value
SAME_POS = 0.5      # mm: plucks this close in position belong together
STACK = 5           # plucks read together when one alone is too faint
STACK_MIN = 3
RESTART = 10.0      # a block this much louder than an event's start restarts it
HUM_GUARD = 3.0     # Hz either side of a steady line where no note is read
HUM_BEAT = 10.0     # unless it is this many times the line itself
TRACK = 0.12        # a belt's next note is looked for this close to its last
SWEEP_PEAKS = 4     # candidate notes kept per sweep position
SWEEP_MOVE = 0.03   # a belt note changes at least this much over a sweep
SWEEP_FIT = 0.02   # and follows the 1/L line this closely


def fit_span(points, mass):
    """points: [(position mm, Hz)] of one belt at constant tension.
    Fits 1/f = slope * (position - p0) and returns the span geometry and
    tension, or the reason it does not look like a belt."""
    pts = sorted(points)
    p = np.array([a for a, _ in pts])
    f = np.array([b for _, b in pts])
    out = {"ok": False, "p0": None, "tension": None, "err": None}
    if len(pts) < 2:
        out["note"] = "pluck at one more position"
        return out
    if (f.max() - f.min()) / f.mean() < SWEEP_MOVE:
        out["note"] = ("the note stays at %.0f Hz wherever the axis is: that"
                       " is the printer ringing, not this belt" % f.mean())
        return out
    slope, c = np.polyfit(p, 1.0 / f, 1)
    p0 = -c / slope
    fit = 1.0 / (slope * (p - p0))
    err = float(np.abs(fit - f).max())
    out.update({"p0": round(float(p0), 1), "err": round(err, 2),
                "tension": round(4 * mass / (slope * 1000.0) ** 2, 1)})
    if p.min() - 5 < p0 < p.max() + 5:
        out["note"] = "the notes do not fit one belt span (f and 2f mixed?)"
    elif err > SWEEP_FIT * f.mean() and len(pts) > 2:
        out["note"] = ("the notes are off the expected line by %.1f Hz:"
                       " pluck those positions again" % err)
    else:
        out["ok"] = True
        out["note"] = ("fits a belt span to %.1f Hz" % err if len(pts) > 2
                       else "two positions agree; a third would confirm it")
    return out
MAX_CLIPS = 120
MAX_LOG = 4000      # lines
LOG_VERSION = 1


def psd(seg, nfft):
    """Power spectrum summed over the axes (orientation independent),
    normalised so different window lengths are comparable."""
    seg = seg - seg.mean(axis=0)
    w = np.hanning(len(seg))
    F = np.fft.rfft(seg * w[:, None], n=nfft, axis=0)
    return (F.real ** 2 + F.imag ** 2).sum(axis=1) / (w ** 2).sum()


def _smooth(v, n):
    if n < 2:
        return v
    k = np.ones(n) / n
    return np.convolve(v, k, mode="same")


def fit_sweep(notes, mass):
    """notes: {position mm: [(Hz, strength)]}, every plausible note heard at
    each position. Several things ring when a belt is plucked, and at some
    positions the belt's own note is hidden (under a hum, or too faint).
    The belt is the note that follows the span: every pair of notes at two
    positions proposes a span, and the proposal that the most positions
    agree with wins."""
    pos = sorted(notes)
    out = {"ok": False, "p0": None, "tension": None, "err": None,
           "chosen": [], "chosen_at": {}}
    if len(pos) < 2:
        out["note"] = "pluck at more positions"
        return out
    if all(len(notes[p]) == 1 for p in pos) and len(pos) == 2:
        out.update(fit_span([(p, notes[p][0][0]) for p in pos], mass))
        out["chosen"] = [(p, notes[p][0][0]) for p in pos]
        out["chosen_at"] = dict(out["chosen"])
        return out
    found = []
    for i, pa in enumerate(pos):
        for pb in pos[i + 1:]:
            for fa, _ in notes[pa]:
                for fb, _ in notes[pb]:
                    if abs(fa - fb) < SWEEP_MOVE * fa:
                        continue
                    slope = (1.0 / fb - 1.0 / fa) / (pb - pa)
                    p0 = pa - 1.0 / (fa * slope)
                    if pos[0] - 5 < p0 < pos[-1] + 5:
                        continue
                    line = []
                    for p in pos:
                        want = 1.0 / (slope * (p - p0))
                        hz = min((n[0] for n in notes[p]),
                                 key=lambda v: abs(v - want))
                        if abs(hz - want) <= SWEEP_FIT * want:
                            line.append((p, hz))
                    if len(line) >= 3:
                        fit = fit_span(line, mass)
                        if fit["ok"]:
                            found.append((-len(line), fit["err"], line, fit))
    if not found:
        out["note"] = ("no note follows the span yet: pluck at more"
                       " positions (the belt may be hidden or too faint at some)")
        return out
    found.sort(key=lambda g: g[:2])
    n, err, line, fit = found[0]
    rivals = [g for g in found[1:] if g[0] == n and any(
        abs(dict(g[2]).get(p, hz) - hz) > 0.02 * hz for p, hz in line)]
    fit["chosen"] = line
    fit["chosen_at"] = dict(line)
    if rivals and len(line) < 4:
        fit["ok"] = False
        fit["note"] = ("more than one note fits a span so far: pluck at"
                       " another position to tell them apart")
    elif len(line) < len(pos):
        fit["note"] += "; %d of %d positions agree" % (len(line), len(pos))
    return fit


class Session:
    def __init__(self, cfg=None):
        c = dict(DEFAULTS)
        c.update(cfg or {})
        c["band"] = (float(c["band"][0]), float(c["band"][1]))
        if c["groups"]:
            c["groups"] = [(str(n), tuple(b)) for n, b in c["groups"]]
            c["belts"] = tuple(b for _, bs in c["groups"] for b in bs)
        else:
            c["belts"] = tuple(c["belts"])
            c["groups"] = [("", c["belts"])]
        if len(set(c["belts"])) != len(c["belts"]) or not all(
                bs for _, bs in c["groups"]):
            raise ValueError("belt names must be distinct, groups not empty")
        t = c["target"]
        t = list(t) if isinstance(t, (list, tuple)) else [t]
        if len(t) not in (1, len(c["groups"])):
            raise ValueError("target: one value, or one per belt group")
        self.targets = [float(v) for v in t] * (len(c["groups"]) // len(t))
        self.group_of = {b: i for i, (_, bs) in enumerate(c["groups"])
                         for b in bs}
        ax = list(c["axes"] or [])
        ax += [None] * (len(c["groups"]) - len(ax))
        self.axes = [a.lower() if a else None for a in ax]
        self.position = {}          # axis -> mm, kept current by the host
        self.geometry = {}          # belt -> p0 (mm), survives restarts
        self.cfg = c
        self.log = []
        self.active = False
        self.event_id = 0
        self._reset_stream()
        self._reset_results()

    # ----- lifecycle

    def _reset_stream(self):
        self.rate = None
        self.locked = False         # block sizes fixed once the rate is known
        self.buf = np.zeros((0, 3))
        self.n_end = 0              # samples seen; buf[-1] is sample n_end-1
        self.t_first = self.t_last = None
        self.n_timed = 0
        self.next_block = 0
        self.energies = collections.deque()
        self.level_db = 0.0
        self.pending = None
        self.refractory = 0
        self.noise_from = 0

    def _reset_results(self):
        self.phase = "noise"
        self.Pn = None              # standstill spectrum
        self.floor = None           # its broadband level
        self.tap_sum = None
        self.tap_count = 0
        self.Hn = None              # normalised tap response
        self.hum = []
        self.resonances = []
        self.belt = self.cfg["belts"][0]
        self.plucks = {b: [] for b in self.cfg["belts"]}
        self.last = None
        self.clips = []
        self.sweep = None           # {"belt", "points": {pos: {n, notes}}}
        self.stacks = {}            # (belt, pos) -> recent whitened spectra
        self.track = {}             # belt -> where its note was last read

    def start(self, settle=0.0):
        """settle: seconds to wait before learning the standstill hum (for
        fans that were just switched off to spin down)."""
        self._reset_stream()
        self._reset_results()
        self.settle = settle
        self.active = True
        c = self.cfg
        self.log = []
        self.say("belt_tuner log v%d" % LOG_VERSION)
        self.say("groups " + "; ".join(
            "%s[%s] axis=%s target=%g" % (n or "-", ", ".join(bs), a, t)
            for (n, bs), a, t in zip(c["groups"], self.axes, self.targets)))
        self.say("settings " + " ".join(
            "%s=%s" % (k, c[k]) for k in (
                "band", "tolerance", "window", "skip", "thresh", "noise_time",
                "taps", "min_snr", "min_clarity", "min_ring", "span", "mass")))
        self.say("geometry %s" % (self.geometry or "none"))

    def stop(self):
        if self.active:
            self.say("stop. " + "; ".join(
                "%s %s Hz n=%d" % (b["name"], b["hz"], b["n"])
                for b in map(self.belt_summary, self.cfg["belts"])))
        self.active = False
        self.pending = None

    # ----- log: everything needed to see, from a pasted text, why the
    # judge decided what it did

    def say(self, text):
        t = self.n_end / self.rate if self.rate else 0.0
        if len(self.log) < MAX_LOG:
            self.log.append("%7.2f  %s" % (t, text))

    def _curve(self, f, P, ref):
        """Band spectrum as text: dB over ref in 2 Hz steps."""
        lo, hi = self._band()
        edges = np.searchsorted(f, np.arange(lo, hi + 2.0, 2.0))
        return "f0=%g df=2 dB: " % lo + " ".join(
            "%d" % round(10 * math.log10(float(P[a:max(b, a + 1)].max()) / ref + 1e-12))
            for a, b in zip(edges[:-1], edges[1:]))

    def _envelope(self, onset):
        """Band level after an onset, dB over the standstill floor, one
        value per detector step: shows whether anything keeps ringing."""
        n = min(len(self.energies), (self.n_end - onset) // self.hop + 2)
        e = list(self.energies)
        floor = float(np.percentile(e, 25))
        return " ".join("%d" % round(10 * math.log10(v / floor))
                        for v in e[len(e) - n:])

    # ----- commands from the page

    def command(self, cmd, args=None):
        args = args or {}
        if cmd != "set" or "target" in args:
            self.say("cmd %s %s (belt %s, pos %s)" % (
                cmd, args or "", self.belt,
                self.pos(self.belt) if self.belt in self.group_of else None))
        if cmd == "phase":
            ph = str(args.get("phase", ""))
            if ph not in PHASES:
                raise ValueError("unknown phase %r" % ph)
            self._enter(ph)
        elif cmd == "select":
            b = str(args.get("belt", ""))
            if b not in self.plucks:
                raise ValueError("unknown belt %r" % b)
            if self.sweep and b != self.sweep["belt"]:
                raise ValueError("finish measuring the span of %s first"
                                 % self.sweep["belt"])
            self.belt = b
        elif cmd == "clear":
            b = args.get("belt")
            for name in ([str(b)] if b else list(self.plucks)):
                if name not in self.plucks:
                    raise ValueError("unknown belt %r" % name)
                self.plucks[name] = []
                self.track.pop(name, None)
                for k in [k for k in self.stacks if k[0] == name]:
                    del self.stacks[k]
        elif cmd == "undo":
            if self.sweep:
                # start this position again
                self.sweep["points"].pop(self._pos_key(self.belt), None)
                self.stacks.pop((self.belt, self._pos_key(self.belt)), None)
                self.sweep["fit"] = None
            elif self.plucks[self.belt]:
                self.plucks[self.belt].pop()
        elif cmd == "sweep":
            if self.pos(self.belt) is None:
                raise ValueError("no axis is known to change this belt's span")
            self.sweep = {"belt": self.belt, "points": {}, "fit": None}
            for k in [k for k in self.stacks if k[0] == self.belt]:
                del self.stacks[k]
        elif cmd == "sweep_done":
            if self.sweep:
                fit = self._sweep_fit()
                b = self.sweep["belt"]
                self.say("sweep %s points %s fit %s" % (
                    b, sorted((p, pt["n"], pt["notes"])
                              for p, pt in self.sweep["points"].items()), fit))
                if fit["ok"]:
                    self.geometry[b] = fit["p0"]
                    self.plucks[b] = []
                    # the belt's note is now known at every position
                    p, hz = fit["chosen"][0]
                    self.track[b] = ("k", hz * abs(p - fit["p0"]))
            self.sweep = None
        elif cmd == "set":
            if "target" in args:
                v = float(args["target"])
                lo, hi = self.cfg["band"]
                if not lo <= v <= hi:
                    raise ValueError("target must be within %g-%g Hz" % (lo, hi))
                g = int(args.get("group", self.group_of[self.belt]))
                if not 0 <= g < len(self.targets):
                    raise ValueError("unknown group %r" % g)
                self.targets[g] = v
            if "tolerance" in args:
                v = float(args["tolerance"])
                if not 0.05 <= v <= 20:
                    raise ValueError("tolerance out of range")
                self.cfg["tolerance"] = v
        else:
            raise ValueError("unknown command %r" % cmd)

    def _enter(self, phase):
        self.phase = phase
        self.pending = None
        if phase == "noise":
            self.Pn = None
            self.hum = []
            self.noise_from = self.n_end
        elif phase == "tap":
            self.tap_sum = None
            self.tap_count = 0
            self.Hn = None
            self.resonances = []

    # ----- sample input

    def feed(self, t, xyz):
        """t: sample times (s), xyz: N x 3 accelerations."""
        if not self.active or len(t) == 0:
            return
        t = np.asarray(t, dtype=float)
        xyz = np.asarray(xyz, dtype=float)
        if self.t_last is not None and self.rate:
            gap = t[0] - self.t_last
            if gap > 20.0 / self.rate or gap < -1.0:
                # lost samples: block positions no longer mean anything
                phase = self.phase
                self._reset_stream()
                self._enter(phase)
        if self.t_first is None:
            self.t_first = t[0]
        self.t_last = t[-1]
        self.n_timed += len(t)
        if self.n_timed > 1 and self.t_last > self.t_first:
            self.rate = (self.n_timed - 1) / (self.t_last - self.t_first)
        self.buf = np.concatenate([self.buf, xyz])
        self.n_end += len(xyz)
        if not self.locked:
            if self.n_timed < 400 or self.t_last - self.t_first < 0.4:
                return
            self._lock()
        if len(self.buf) > self.keep:
            self.buf = self.buf[-self.keep:]
        self._detect()
        if self.pending and self.n_end >= self.pending["need"]:
            ev, self.pending = self.pending, None
            self._finish_event(ev)
        if self.phase == "noise":
            self._collect_noise()

    def _lock(self):
        r = self.rate
        self.locked = True
        self.hop = max(8, int(r * HOP))
        self.win = int(r * self.cfg["window"])
        self.nfft = 1 << int(math.ceil(math.log(r / 0.2, 2)))
        self.keep = int(r * max(KEEP, self.cfg["noise_time"] + 2.0))
        # half width (Hz) of a pure note in the analysis window: nothing
        # closer together than this can be told apart
        self.lobe = 2.0 / self.cfg["window"]
        # the band's place in the spectrum is fixed here: the rate estimate
        # keeps improving, and spectra of different plucks must line up
        ff = self._freqs()
        sel = np.flatnonzero((ff >= self._band()[0]) & (ff <= self._band()[1]))
        self.i0, self.i1 = int(sel[0]), int(sel[-1]) + 1
        self.say("accelerometer %.1f Hz, nfft %d" % (r, self.nfft))
        bf = np.fft.rfftfreq(2 * self.hop, 1.0 / r)
        lo, hi = self._band()
        self.block_band = (bf >= lo) & (bf <= hi)
        self.block_win = np.hanning(2 * self.hop)[:, None]
        self.energies = collections.deque(maxlen=int(4.0 / HOP))
        self.next_block = self.n_end // self.hop
        self.noise_from = self.n_end + int(getattr(self, "settle", 0.0) * r)

    def _band(self):
        lo, hi = self.cfg["band"]
        return lo, min(hi, 0.45 * self.rate)

    def _seg(self, a, b):
        """Samples with absolute index a..b."""
        off = self.n_end - len(self.buf)
        return self.buf[max(0, a - off):max(0, b - off)]

    # ----- onset detection

    def _detect(self):
        hop = self.hop
        while (self.next_block + 2) * hop <= self.n_end:
            a = self.next_block * hop
            self.next_block += 1
            w = self._seg(a, a + 2 * hop)
            if len(w) < 2 * hop:
                continue
            w = w - w.mean(axis=0)
            F = np.fft.rfft(w * self.block_win, axis=0)[self.block_band]
            e = float((F.real ** 2 + F.imag ** 2).sum()) + 1e-30
            warm = len(self.energies) >= int(1.0 / HOP)
            floor = float(np.percentile(self.energies, 25)) if self.energies else e
            self.energies.append(e)
            self.level_db = 10 * math.log10(e / floor) if floor > 0 else 0.0
            pend = self.pending
            if pend:
                # A light touch can set an event off just before the real
                # pluck. Once the first rise is over, anything far louder
                # than what started the event is the pluck: start again
                # from there.
                if a - pend["onset"] < 3 * hop:
                    pend["peak"] = max(pend["peak"], e)
                    continue
                if e < RESTART * pend["peak"]:
                    continue
                self.pending = None
            elif (not warm or a < self.refractory
                    or e < self.cfg["thresh"] * floor):
                continue
            mag = (w ** 2).sum(axis=1)
            onset = a + int(np.argmax(mag))
            if self.phase == "noise":
                # someone touched the printer: start the quiet stretch again
                self.noise_from = max(self.noise_from,
                                      onset + int(0.6 * self.rate))
                self.refractory = onset + int(0.6 * self.rate)
                self.say("quiet restarted: %.0f dB over floor"
                         % (10 * math.log10(e / floor)))
                continue
            if self.phase == "tap":
                skip, n = int(TAP_SKIP * self.rate), int(TAP_WINDOW * self.rate)
            else:
                skip, n = int(self.cfg["skip"] * self.rate), self.win
            self.pending = {"onset": onset, "phase": self.phase, "peak": e,
                            "from": onset + skip, "need": onset + skip + n}
            self.refractory = onset + skip + n

    def _collect_noise(self):
        n = int(self.cfg["noise_time"] * self.rate)
        start = max(self.noise_from, 0)
        if self.n_end - start < n:
            return
        seg = self._seg(self.n_end - n, self.n_end)
        step = self.win // 2
        parts = [psd(seg[i:i + self.win], self.nfft)
                 for i in range(0, len(seg) - self.win + 1, step)]
        if not parts:
            return
        self.Pn = np.mean(parts, axis=0)
        f = self._freqs()
        self.floor = self._floor(f, self.Pn)
        self.hum = self._lines(f, self.Pn / self.floor)
        lo, hi = self._band()
        med = float(np.median(self.Pn[(f >= lo) & (f <= hi)]))
        self.say("quiet done: level %.3g, hum %s" % (med, self.hum or "none"))
        self.say("quiet spec " + self._curve(f, self.Pn, med))
        self.phase = "tap" if self.tap_count < self.cfg["taps"] else "tune"
        if self.phase == "tap":
            self._enter("tap")

    @staticmethod
    def _floor(f, P, step=12.0):
        """Broadband level of a spectrum: the median of each stretch of
        `step` Hz, joined up. Narrow lines do not move a median."""
        edges = np.searchsorted(f, np.arange(0.0, f[-1] + step, step))
        mid, val = [], []
        for a, b in zip(edges[:-1], edges[1:]):
            if b > a:
                mid.append(f[(a + b) // 2])
                val.append(float(np.median(P[a:b])))
        return np.interp(f, mid, val) + 1e-30

    def noise_progress(self):
        if self.phase != "noise" or not self.locked:
            return 0.0
        n = self.cfg["noise_time"] * self.rate
        return max(0.0, min(1.0, (self.n_end - self.noise_from) / n))

    def _freqs(self):
        return np.fft.rfftfreq(self.nfft, 1.0 / self.rate)

    def _lines(self, f, P, factor=8.0, n=4):
        """Steady lines that stand well clear of the rest of the band."""
        lo, hi = self._band()
        sel = np.flatnonzero((f >= lo) & (f <= hi))
        med = float(np.median(P[sel]))
        out = []
        for i in sel[np.argsort(-P[sel])]:
            if P[i] < factor * med or len(out) == n:
                break
            if all(abs(f[i] - g) > self.lobe for g in out):
                out.append(float(f[i]))
        return [round(g, 1) for g in sorted(out)]

    # ----- events

    def _finish_event(self, ev):
        seg = self._seg(ev["from"], ev["need"])
        if len(seg) < ev["need"] - ev["from"]:
            return
        self.event_id += 1
        if len(self.clips) < MAX_CLIPS:
            pre = self._seg(ev["onset"] - int(0.1 * self.rate), ev["need"])
            self.clips.append((ev["phase"], pre.astype(np.float32)))
        if ev["phase"] == "tap":
            self._add_tap(seg)
            return
        key = (self.belt, self.pos(self.belt) and self._pos_key(self.belt))
        stack = self.stacks.setdefault(key, [])
        res = self.analyze(seg, stack, None if self.sweep else self._expect())
        stack.append(res.pop("band"))
        del stack[:-(STACK - 1)]
        res["id"] = self.event_id
        res["belt"] = self.belt
        self.last = res
        res["sweep"] = bool(self.sweep)
        self.say("pluck #%d belt=%s pos=%s %s f=%s strength=%s clarity=%s"
                 " ring=%s%s%s | %s" % (
                     self.event_id, self.belt, self.pos(self.belt),
                     "OK" if res["ok"] else "REJECTED", res["f"], res["snr"],
                     res["clarity"], res["ring"],
                     " stacked=%d" % res["stacked"] if res["stacked"] else "",
                     " sweep" if self.sweep else "", res["note"]))
        self.say("  peaks " + " ".join("%.1f:%.2f" % (p["f"], p["a"])
                                       for p in res["peaks"])
                 + " | raw " + " ".join("%.1f:%.0f" % r for r in res["raw"]))
        if "stack_peaks" in res:
            self.say("  together " + " ".join(
                "%.1f:%.1f" % p for p in res["stack_peaks"]))
        self.say("  level " + self._envelope(ev["onset"]))
        if res["spec"]:
            self.say("  spec f0=%d df=1 (0-100 = -30..0 dB): " % res["spec"]["f0"]
                     + " ".join(map(str, res["spec"]["v"])))
        if self.sweep:
            # keep every plausible note at this position; which of them is
            # the belt is decided by what moves with the axis
            if res["ok"] and not res["stacked"]:
                notes = [(res["f"], res["snr"])]
            else:
                n = len(stack)
                need = self.cfg["min_stack"] * math.sqrt(float(STACK) / max(n, 1))
                notes = [p for p in res.get("stack_peaks", [])
                         if n >= STACK_MIN and p[1] >= need]
            pt = self.sweep["points"].setdefault(
                self._pos_key(self.belt), {"n": 0, "notes": []})
            pt["n"] += 1
            if notes:
                pt["notes"] = notes[:SWEEP_PEAKS]
            self.sweep["fit"] = None
            return
        if not res["ok"]:
            return
        lst = self.plucks[self.belt]
        lst.append({"f": res["f"], "snr": res["snr"], "id": self.event_id,
                    "pos": self.pos(self.belt)})
        del lst[:-MAX_PLUCKS]
        self._remember(self.belt, res["f"])

    # ----- following a belt's note

    def _remember(self, belt, hz):
        p = self.pos(belt)
        if belt in self.geometry and p is not None:
            self.track[belt] = ("k", hz * abs(p - self.geometry[belt]))
        else:
            self.track[belt] = ("f", hz, p)

    def _expect(self):
        """Hz the selected belt should be near, from its last reading (and,
        once its span is measured, from where the axis stands now)."""
        t = self.track.get(self.belt)
        p = self.pos(self.belt)
        if not t:
            return None
        if t[0] == "k":
            if self.belt not in self.geometry or p is None:
                return None
            span = abs(p - self.geometry[self.belt])
            return t[1] / span if span > 1 else None
        if t[2] is None or p is None or abs(t[2] - p) <= SAME_POS:
            return t[1]
        return None

    # ----- position and span

    def pos(self, belt):
        """Where the axis that sets this belt's span stands, or None."""
        axis = self.axes[self.group_of[belt]]
        v = self.position.get(axis) if axis else None
        return None if v is None else float(v)

    def _pos_key(self, belt):
        return round(self.pos(belt), 1)

    def _here(self, belt):
        """This belt's plucks taken where the axis stands now; a note from
        another position is a different span and says nothing here."""
        p = self.pos(belt)
        return [q for q in self.plucks[belt]
                if p is None or q.get("pos") is None
                or abs(q["pos"] - p) <= SAME_POS]

    def _sweep_fit(self):
        if self.sweep["fit"] is None:
            self.sweep["fit"] = fit_sweep(
                {p: pt["notes"] for p, pt in self.sweep["points"].items()
                 if pt["notes"]}, self.cfg["mass"])
        return self.sweep["fit"]

    def span(self, belt):
        """Free span (mm) at the current position: measured by a sweep, or
        the configured one."""
        p = self.pos(belt)
        if belt in self.geometry and p is not None:
            return abs(p - self.geometry[belt])
        return self.cfg["span"] or None

    def _add_tap(self, seg):
        P = psd(seg, self.nfft)
        self.tap_sum = P if self.tap_sum is None else self.tap_sum + P
        self.tap_count += 1
        f = self._freqs()
        lo, hi = self._band()
        band = (f >= lo) & (f <= hi)
        H = self.tap_sum / self.tap_count
        if self.Pn is not None:
            H = np.clip(H - self.Pn, 0, None)
        H = _smooth(H, max(1, int(4.0 / f[1])))
        med = float(np.median(H[band]))
        if med > 0:
            # the boost where the toolhead answers weakly is kept small:
            # it lifts noise as much as it lifts a note
            self.Hn = np.clip(H / med, 0.5, 25.0)
            self.resonances = self._lines(f, H, factor=3.0)
            self.say("tap %d: resonances %s" % (self.tap_count, self.resonances))
            if self.tap_count == self.cfg["taps"]:
                self.say("tap spec " + self._curve(f, H, med))
        self.last = {"id": self.event_id, "ok": True, "kind": "tap",
                     "note": "tap %d" % self.tap_count}
        if self.tap_count >= self.cfg["taps"] and self.phase == "tap":
            self.phase = "tune"

    def _whiten(self, seg):
        """Spectrum of a stretch of ringing in units of the standstill
        level, with steady lines subtracted and the toolhead's own response
        evened out. Returns f, raw P, whitened S, level, band slice."""
        f = self._freqs()
        lo, hi = self._band()
        P = psd(seg, self.nfft)
        i0, i1 = self.i0, self.i1
        if self.Pn is not None:
            # Steady lines (fans, motor hum) are subtracted, not divided
            # out: dividing would also flatten a belt note that sits next
            # to one. What remains is measured against the broadband
            # standstill level around each frequency.
            level = self.floor
            S = np.clip(P - 1.5 * self.Pn, 0, None) / level
        else:
            level = np.full(len(P), float(np.median(P[i0:i1])) + 1e-30)
            S = P / level
        if self.Hn is not None:
            S = S / self.Hn ** TAP_WEIGHT
        return f, P, S, level, i0, i1

    def _guard(self):
        return max(HUM_GUARD, 0.75 * self.lobe)

    def _humming(self, fr, P=None, i=None):
        """The hum line a frequency sits on, if any. A hum's power wanders,
        so what is left of it after subtraction looks like a note; only
        something far stronger than the hum itself is believed there."""
        for h in self.hum:
            if abs(h - fr) < self._guard():
                if P is not None and P[i] > HUM_BEAT * self.Pn[i]:
                    return None
                return h
        return None

    def _pick(self, f, S, P, i0, i1, prefer=None):
        """Candidate notes in a whitened spectrum, strongest first, and the
        one taken for the belt. prefer: Hz the belt was last read at."""
        df = f[1]
        Sb = S[i0:i1]
        loc = np.flatnonzero((Sb[1:-1] >= Sb[:-2]) & (Sb[1:-1] > Sb[2:])) + 1 + i0
        loc = [int(i) for i in loc[np.argsort(-S[loc])]
               if not self._humming(f[i], P, i)]
        sep = max(1, int(0.75 * self.lobe / df))
        cands = []
        for i in loc:
            if S[i] < 0.05 * S[loc[0]] or len(cands) == 6:
                break
            if all(abs(i - j) > sep for j in cands):
                cands.append(i)
        if not cands:
            return None, []
        A = np.sqrt(S)
        if prefer:
            near = [i for i in cands if abs(f[i] - prefer) < TRACK * prefer
                    and A[i] >= 0.3 * A[cands[0]]]
            if near:
                return min(near, key=lambda i: abs(f[i] - prefer)), cands

        def amp_at(fr):
            if fr > 0.45 * self.rate:
                return 0.0
            k = int(round(fr / df))
            w = max(1, int(0.015 * fr / df))
            return float(A[k - w:k + w + 1].max())

        score = {i: A[i] + 0.5 * amp_at(2 * f[i]) + 0.33 * amp_at(3 * f[i])
                 for i in cands}
        best = max(cands, key=score.get)
        for i in cands:
            # the fundamental can be the weaker line; take it when it is there
            if (abs(2 * f[i] - f[best]) < max(2.0, 0.03 * f[best])
                    and A[i] >= 0.25 * A[best]):
                best = i
                break
        return best, cands

    @staticmethod
    def _refine(f, V, i):
        a, b, c = np.log(V[i - 1:i + 2] + 1e-30)
        den = a - 2 * b + c
        return float(f[i] + (0.5 * (a - c) / den if den else 0.0) * f[1])

    def analyze(self, seg, stack=None, prefer=None):
        """Judge and measure one stretch of ringing.

        stack: whitened band spectra of the plucks before this one (same
        belt, same position). When this pluck alone is too faint, the
        stack and this one are averaged and read instead: noise and one-off
        knocks differ from pluck to pluck, the belt's note does not.
        """
        cfg = self.cfg
        rate = self.rate
        f, P, S, level, i0, i1 = self._whiten(seg)
        df = f[1]
        lo, hi = self._band()
        sel = np.arange(i0, i1)
        # strongest lines before any hum or tap correction, as multiples of
        # the standstill level: what the accelerometer plainly heard
        raw = []
        for i in sel[np.argsort(-P[sel])]:
            if len(raw) == 5:
                break
            if all(abs(f[i] - g) > self.lobe for g, _ in raw):
                raw.append((float(f[i]), float(P[i] / level[i])))
        res = {"ok": False, "kind": "pluck", "f": None, "snr": 0.0,
               "clarity": 0.0, "ring": 0.0, "peaks": [], "raw": raw,
               "stacked": 0, "band": S[i0:i1].astype(np.float32),
               "spec": self._spec(f, S, i0, i1)}
        best, cands = self._pick(f, S, P, i0, i1, prefer)
        if best is None:
            res["note"] = "nothing in the %g-%g Hz band" % (lo, hi)
        else:
            self._judge(res, seg, f, P, S, i0, best, cands)
        if res["ok"] or not stack or len(stack) + 1 < STACK_MIN:
            return res

        # too faint alone: read the plucks together
        M = np.zeros(len(S))
        # mean with the loudest pluck left out at each frequency: a note
        # must be in the others too, a one-off knock is not
        both = np.sort(np.vstack(list(stack) + [res["band"]]), axis=0)
        M[i0:i1] = both[:-1].mean(axis=0)
        best, cands = self._pick(f, M, None, i0, i1, prefer)
        n = len(stack) + 1
        need = cfg["min_stack"] * math.sqrt(float(STACK) / n)
        res["stack_peaks"] = [(round(self._refine(f, M, i), 1),
                               round(float(M[i]), 1)) for i in cands]
        if best is None or M[best] < need:
            res["note"] += "; %d plucks together show nothing either" % n
            return res
        if S[best] < 1.0:
            # the earlier plucks have this note, this event does not: it
            # was a touch or a bump, and adds nothing
            res["note"] += "; no trace of the %.0f Hz the others show" % f[best]
            return res
        fb = self._refine(f, M, best)
        if [h for h in self.hum if abs(2 * h - fb) < 2 * self._guard()]:
            res["note"] += "; together they show %.0f Hz, the octave of a hum" % fb
            return res
        res.update({
            "ok": True, "f": round(fb, 2), "stacked": n,
            "snr": round(float(M[best]), 1), "clarity": 0.0, "ring": 0.0,
            "peaks": [{"f": round(self._refine(f, M, i), 1),
                       "a": round(float(np.sqrt(M[i] / M[cands[0]])), 2)}
                      for i in cands],
            "spec": self._spec(f, M, i0, i1),
            "note": "%.1f Hz, from %d plucks together" % (fb, n),
        })
        return res

    def _judge(self, res, seg, f, P, S, i0, best, cands):
        """Fill in what one pluck alone shows, and whether it counts."""
        cfg = self.cfg
        rate = self.rate
        df = f[1]
        fb = self._refine(f, P, best)
        half = max(1, int(self.lobe / df))
        top = min(3 * fb + 10.0, 0.45 * rate)
        own = 0.0
        for k in (1, 2, 3):
            c = int(round(k * fb / df))
            if k * fb < top:
                own += float(S[max(i0, c - half):c + half + 1].sum())
        total = float(S[i0:int(top / df)].sum())
        m = len(seg) // 2
        pk = slice(max(1, int(round(fb / df)) - half), int(round(fb / df)) + half + 1)
        p1 = float(psd(seg[:m], self.nfft)[pk].sum())
        p2 = float(psd(seg[m:], self.nfft)[pk].sum())
        if p2 >= p1 or p2 <= 0:
            ring = 9.99 if p2 > 0 else 0.0
        else:
            ring = min(9.99, (len(seg) / rate) / math.log(p1 / p2))
        A = np.sqrt(S)
        res.update({
            "f": round(fb, 2),
            "snr": round(float(S[best]), 1),
            "clarity": round(own / total, 2) if total > 0 else 0.0,
            "ring": round(float(ring), 3),
            "peaks": [{"f": round(self._refine(f, P, i), 1),
                       "a": round(float(A[i] / A[cands[0]]), 2)} for i in cands],
        })
        octave = [h for h in self.hum if abs(2 * h - fb) < 2 * self._guard()]
        if res["snr"] < cfg["min_snr"]:
            res["note"] = "too quiet alone"
        elif res["ring"] < cfg["min_ring"]:
            res["note"] = "died away at once: a knock, not the belt"
        elif res["clarity"] < cfg["min_clarity"]:
            res["note"] = "no clear note: a knock or two things ringing"
        elif octave:
            # the hum would hide this note's fundamental: f or 2f, can't say
            res["note"] = ("a steady %.0f Hz hum (fan?) hides whether this is"
                           " %.0f or %.0f Hz; switch it off"
                           % (octave[0], fb / 2, fb))
        else:
            res["ok"] = True
            res["note"] = "%.1f Hz" % fb
            near = [h for h in self.hum if abs(h - fb) < self.lobe]
            if near:
                # inside the window's main lobe the two cannot be separated
                res["warn"] = ("a steady %.0f Hz hum (fan?) sits on this note"
                               " and can pull the reading" % near[0])

    def _spec(self, f, S, i0, i1):
        """Whitened spectrum of the search band for the page: 1 Hz steps,
        0-100 = -30..0 dB relative to the strongest line."""
        lo = int(math.floor(f[i0]))
        n = int(f[i1 - 1]) - lo
        if n < 2:
            return None
        edges = np.searchsorted(f, lo + np.arange(n + 1))
        top = float(S[i0:i1].max()) + 1e-30
        v = []
        for a, b in zip(edges[:-1], edges[1:]):
            db = 10 * math.log10(float(S[a:max(b, a + 1)].max()) / top + 1e-12)
            v.append(int(round(max(0.0, min(1.0, 1 + db / 30.0)) * 100)))
        return {"f0": lo, "df": 1, "v": v}

    # ----- results

    def belt_summary(self, name):
        cfg = self.cfg
        pl = self._here(name)
        target = self.targets[self.group_of[name]]
        span = self.span(name)
        out = {"name": name, "group": self.group_of[name], "target": target,
               "n": len(pl), "hz": None, "spread": None,
               "delta": None, "state": "empty", "tension": None,
               "pos": self.pos(name),
               "span": round(span, 1) if span else None,
               "measured": name in self.geometry,
               "elsewhere": len(self.plucks[name]) - len(pl),
               "recent": [p["f"] for p in pl[-8:]]}
        if not pl:
            return out
        fs = np.array([p["f"] for p in pl[-RECENT:]])
        hz = float(np.median(fs))
        out["hz"] = round(hz, 2)
        out["delta"] = round(hz - target, 2)
        if len(fs) > 1:
            out["spread"] = round(float(fs.max() - fs.min()) / 2, 2)
        if len(pl) < 3:
            out["state"] = "few"
        elif abs(out["delta"]) <= cfg["tolerance"]:
            out["state"] = "ok"
        else:
            out["state"] = "low" if out["delta"] < 0 else "high"
        if span:
            L = span / 1000.0
            out["tension"] = round(4 * cfg["mass"] * L * L * hz * hz, 1)
        return out

    def sweep_status(self):
        if not self.sweep:
            return None
        b = self.sweep["belt"]
        fit = self._sweep_fit()
        return {"belt": b, "axis": self.axes[self.group_of[b]],
                "pos": self.pos(b),
                "points": [{"pos": p, "n": pt["n"],
                            "hz": fit["chosen_at"].get(p) or (
                                pt["notes"][0][0] if pt["notes"] else None),
                            "notes": [n[0] for n in pt["notes"]]}
                           for p, pt in sorted(self.sweep["points"].items())],
                "fit": fit}

    def status(self):
        cfg = self.cfg
        belts = [self.belt_summary(b) for b in cfg["belts"]]
        groups = [{"name": n, "belts": list(bs), "target": self.targets[i],
                   "axis": self.axes[i],
                   "matched": all(b["state"] == "ok" for b in belts
                                  if b["group"] == i)}
                  for i, (n, bs) in enumerate(cfg["groups"])]
        return {
            "active": self.active,
            "phase": self.phase,
            "rate": round(self.rate) if self.rate else None,
            "samples": self.n_end,
            "level_db": round(self.level_db, 1),
            "noise_ready": self.Pn is not None,
            "noise_progress": round(self.noise_progress(), 2),
            "hum": self.hum,
            "taps": self.tap_count,
            "taps_wanted": cfg["taps"],
            "resonances": self.resonances,
            "belt": self.belt,
            "belts": belts,
            "group": self.group_of[self.belt],
            "groups": groups,
            "matched": all(g["matched"] for g in groups),
            "last": self.last,
            "sweep": self.sweep_status(),
            "target": self.targets[self.group_of[self.belt]],
            "tolerance": cfg["tolerance"],
            "band": list(cfg["band"]),
        }

    def save(self, path):
        """Raw samples around every event, for looking at offline."""
        if not self.clips:
            return False
        data = {"rate": self.rate, "phases": np.array([p for p, _ in self.clips])}
        for i, (_, clip) in enumerate(self.clips):
            data["clip%03d" % i] = clip
        if self.Pn is not None:
            data["Pn"] = self.Pn
        if self.Hn is not None:
            data["Hn"] = self.Hn
        np.savez_compressed(path, **data)
        return True
