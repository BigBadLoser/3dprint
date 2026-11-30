# Belt tuner

Pluck a belt like a guitar string; the toolhead accelerometer hears it and a
page on your phone shows the note. Turn the tensioner, pluck again, until
the belts that must match sit on the same target frequency. The belt layout
is configuration, not code: a CoreXY pair works out of the box, a four-belt
cross gantry takes three lines (see Printer layouts). Nothing to print or buy: it uses
the accelerometer already there for input shaping (Beacon, ADXL345, LIS2DW).

Inspired by [Chordata](https://github.com/HydrateFrequently/Chordata); this
is an independent implementation.

A span of length L, tension T and mass per length m rings at
`f = (1/2L) sqrt(T/m)`, so two belts plucked on equal spans have equal
tension when their notes match. Belts on different spans (the X pair and
the Y pair of a cross gantry) are only comparable within their pair.

## How a session goes

1. **Park.** Home, then put the toolhead where the belts of a pair have the
   same free span; the default is the centre of X and Y, set `park_position`
   for your usual pluck spot (the Park button moves to `park_position`). Motors must stay on:
   they are what holds the far end of the belt.
2. **Quiet** (3 s, hands off). The standstill spectrum is learned, so fan and
   motor hum can be subtracted from every pluck. Steady lines are listed; a
   fan humming right at the belt's note is best switched off.
3. **Tap** the toolhead three times. Its own resonances (the ones input
   shaping deals with) ring on every pluck too; knowing them keeps them from
   being read as the belt.
4. **Tune.** Select a belt, pluck the middle of its span. Each pluck is
   either measured or rejected with a reason (too quiet, a knock, no clear
   note). A belt's reading is the median of its last five plucks, with the
   scatter shown as ±Hz. Three plucks within tolerance of the target on
   both belts of a group and the group shows as matched.

## Span sweep: is it the belt, and how tight is it

The note depends on the free span, and on most printers the span follows an
axis: the front spans of a CoreXY grow with Y, and each side belt of a cross
gantry grows with the axis it drives. Where the tuner knows that axis for a
group of belts (see Printer layouts), it uses it:

1. Select a belt and press **Measure span**.
2. Press each position button (the printer moves that one axis) and pluck
   three times at each (five where the signal is faint).
3. The tuner fits the line 1/f against position.

A note that stays put wherever the axis stands is the printer ringing, not
the belt, and is refused. A note that follows the line gives the belt's
tension in newtons from the slope and the fixed part of the span from the
intercept, so nothing has to be measured with a ruler; only `belt_mass`
must be right. It does not matter which side of the carriage you pluck: the
fit finds out whether that span grows or shrinks with the axis. Once a span
is measured, every later reading of that belt shows tension, at any
position, until Klipper restarts.

Readings only count at the position they were taken: move the axis and a
belt's card empties rather than compare notes from two different spans.
The two belts of a pair always have equal spans (their carriages hold the
same rail), so matching a pair in Hz works at any position.

Where along the span you pluck does not change the note, only its overtones:
pluck near the middle and gently. Mid-span plucks carry the least of the
octave, which is what the judge is most easily fooled by.

## Faint signals

On some printers the belt is a long way from the accelerometer (on the K3
the belts run along the frame and the Beacon sits on the toolhead). A pluck
then arrives as a short thump with the note barely above the noise, and no
single pluck can be read. The tuner handles this without being told:

- When a pluck alone is too faint, the last three to five plucks of that
  belt at that position are read together. Noise and one-off knocks differ
  from pluck to pluck; the belt's note is in all of them. The page says
  "read from N plucks together". **After turning the tensioner press Clear
  belt**, or the old note lingers in the next few readings.
- No note is read within a few Hz of a steady hum line unless it is far
  stronger than the hum: what is left of a hum after subtraction looks just
  like a faint note.
- Several things can ring faintly at once. The span sweep keeps every
  plausible note at each position and picks the set that follows the span;
  with faint signals give it five plucks at each of the five positions.
  After a sweep, the tuner follows that belt's note and ignores the others.

What helps most is physical: park the toolhead right next to the belt being
plucked (for a side belt, the other axis at that end), silence fans that
show up as hum lines (`quiet_fans` holds electronics-bay fans off for the
length of a session; they resume on Stop, on timeout, on shutdown and when
a print starts), and shorten `window` to about twice the time the note
actually rings (the log's `ring=` values; `window: 0.3` on the K3).

## Install

On the printer's host:

    cd ~/3dprint && git pull
    belt_tuner/install.sh

Then add `[belt_tuner]` to `printer.cfg` and `[belt_tuner_web]` to
`moonraker.conf`, restart Klipper and Moonraker, and open
`http://<printer>/server/belt_tuner`.

The installer only makes two symlinks (into `klippy/plugins` on Kalico,
`klippy/extras` on Klipper, and into Moonraker's components) and prints the
config lines; `install.sh --uninstall` removes them. Klipper's Python needs
numpy, as input shaping already does.

The page uses Moonraker without a login, so the phone must be a trusted
client (the usual LAN setup).

## Settings

    [belt_tuner]
    #accel_chip:          default: the [resonance_tester] chip
    #target: 110          Hz; one value, or one per group ("110, 88").
    #                     Also adjustable per group on the page
    #tolerance: 0.5       Hz
    #band: 50, 250        Hz searched for the belt's note
    #belts: A, B          names shown on the page; belts that must match
    #                     each other share a line, see below
    #sweep_axes:          per group, the axis that changes the span ("x, y");
    #                     default: from group names starting X or Y, or y
    #                     for the single group of a CoreXY
    #sweep_positions: 0.2, 0.35, 0.5, 0.65, 0.8   fractions of its travel
    #park_position:       x, y[, z]; default is the centre of X and Y
    #park_speed: 100
    #span: 0              mm of free belt plucked; with it tension is shown in N
    #belt_mass: 0.0084    kg/m (GT2 6 mm 0.0084, 9 mm 0.0126)
    #min_stack: 1.5       faint plucks read together: how strong their
    #                     common note must be
    #min_snr: 20          the pluck judge: how far the note must stand above
    #min_clarity: 0.25    the background, what share of the ringing it must
    #min_ring: 0.04       be, and how long (s) it must ring
    #skip: 0.08           s ignored after the finger lets go
    #window: 0.5          s of ringing analysed
    #onset_threshold: 8   how far above standstill an event starts
    #quiet_fans:          [controller_fan] sections to hold off while
    #                     measuring, e.g. "controller_fan ebox_inlet"
    #timeout: 600         s without a pluck before measuring stops
    #save_path:           folder for raw clips of every pluck (off if unset)

## Printer layouts

Nothing in the tuner knows a particular printer. A layout is three things:
which belts there are, which of them must match each other (a group, one
line of `belts:`), and which axis changes a group's free span (`sweep_axes`,
needed only for the span sweep).

**CoreXY (Trident, V2.4, ...).** Two belts, one pair, plucked on the front
spans that run along Y. This is what a bare `[belt_tuner]` gives on
`kinematics: corexy`, so nothing more is needed. Written out it is:

    [belt_tuner]
    belts: A, B
    sweep_axes: y
    park_position: 150, 120     # wherever your usual pluck spot is

**Cross gantry (Annex K3).** One belt along each side of the frame; the two
opposite belts carry one cross rail and form a pair. A group named after an
axis sweeps that axis, so `sweep_axes` can be left out:

    [belt_tuner]
    belts:
        X: X front, X rear
        Y: Y left, Y right
    target: 110, 88

**Anything else.** List the belts; put belts that should match on one line.
If the plucked span does not change with X or Y (a bed-slinger's Y belt
under the bed, a Z belt), leave `sweep_axes` empty for that group: tuning
by note still works, only the sweep and the ruler-free tension are off (set
`span` to get tension from a measured length instead).

G-code: `BELT_TUNER_START`, `BELT_TUNER_STOP`, `BELT_TUNER_PARK`,
`BELT_TUNER_MOVE AXIS=Y POS=120`,
`BELT_TUNER` (print the readings). `printer.belt_tuner` exposes `active`,
`phase`, `targets` and `belts` (name to Hz) to macros.

Safety: it never heats or extrudes, moves only when Park or a sweep position
button is pressed (one axis, inside its limits), refuses to start or move
during a print, and stops by itself when a print starts,
on shutdown, or after `timeout`. Note that Klipper's own `[idle_timeout]`
will switch the motors off under you; the page warns when they are off.

## Without a printer

    python3 belt_tuner/dev_server.py --printer k3        # or trident
    # then open http://localhost:8125/server/belt_tuner
    python3 -m unittest discover -s belt_tuner/tests

The simulator feeds a made-up accelerometer (fan hum, a toolhead resonance,
belts you can "tighten", laid out as the K3's four or a Trident's two) through the real analysis, behind the same URLs
Moonraker serves, with extra buttons to tap, pluck and knock.

## When the readings look wrong

Send the session log. The card at the bottom of the page has Copy, Save file
and Show; the same text is appended to `belt_tuner.log` next to `klippy.log`,
so Mainsail and Fluidd list it for download. It is plain text and holds the
settings and belt layout in use, the standstill spectrum and hum lines, the
tap response, and for every pluck the verdict with its numbers, the strongest
lines before and after correction, how the vibration level decayed, and the
spectrum the judge looked at. That is enough to see why a pluck was rejected
and to set the thresholds without access to the printer.

For the raw samples themselves, record what the accelerometer heard:

    python3 tools/kdata.py record ~/belts/run1 --stream beacon/dump_accel --duration 60
    ~/klippy-env/bin/python belt_tuner/replay.py ~/belts/run1 --belts "X front,X rear,Y left,Y right"

or set `save_path` and replay the clips of a live session
(`replay.py pluck-*.npz`). Every pluck prints its frequency, strength,
clarity, ring time and strongest peaks; `--set skip=0.12` and friends try
other thresholds (names in `belt_dsp.py` `DEFAULTS`).

## Status

The analysis, the plugin and the page are tested against synthetic signals
and a stand-in printer only. **Not yet run on a real printer.** The earlier
offline attempt on the K3 (`tools/belt_pluck.py`, see
`docs/data-inventory.md`) gave plucks scattered 140–300 Hz; the hum
subtraction, tap step, knock rejection and the f-versus-2f handling here are
aimed at exactly that, but only real recordings will show whether they are
enough. The thresholds in `DEFAULTS` are first guesses.

## Files

- `belt_dsp.py`: the analysis and session logic (numpy only)
- `belt_tuner.py`: Klipper/Kalico plugin: accelerometer in, web endpoints, interlocks
- `moonraker/belt_tuner_web.py`: serves the page
- `web/index.html`: the page (single file, no dependencies)
- `dev_server.py`, `synth.py`: desk simulator
- `replay.py`: analysis over recordings
- `tests/`: `test_dsp.py`, `test_plugin.py`
