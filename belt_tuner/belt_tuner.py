# belt_tuner: live belt tuning by plucking, heard through the toolhead
# accelerometer. Klipper / Kalico plugin; the phone page talks to it
# through Moonraker.
#
#   [belt_tuner]
#   #accel_chip:          default: the [resonance_tester] chip
#   #target: 110          Hz the belts should reach; one value, or one
#                         per group: "target: 110, 88"
#   #tolerance: 0.5       Hz
#   #band: 50, 250        Hz searched for the belt's note
#   #belts: A, B          names shown on the page. Belts that must match
#                         each other go on one line, one line per group:
#                             belts:
#                                 X: X front, X rear
#                                 Y: Y left, Y right
#   #sweep_axes:          per group, the axis that changes those belts' free
#                         span: "x, y". Default: the group's name if it
#                         starts with X or Y; y for the single group of a
#                         CoreXY; else none (no span sweep)
#   #sweep_positions: 0.2, 0.35, 0.5, 0.65, 0.8
#                         where along that axis the sweep plucks, as
#                         fractions of its travel
#   #park_position:       x, y[, z] for the Park button (default: bed centre)
#   #park_speed: 100
#   #span: 0              mm of free belt plucked; with it tension is shown
#   #belt_mass: 0.0084    kg/m (GT2 6 mm 0.0084, 9 mm 0.0126)
#   #min_stack: 1.5       where one pluck is too faint, the last few are read
#                         together; their common note must be this strong
#   #min_snr: 20          the pluck judge: a pluck counts when its note is
#   #min_clarity: 0.25    this far above the background, makes up this share
#   #min_ring: 0.04       of the ringing, and rings at least this long (s).
#   #skip: 0.08           s ignored after the finger lets go, then
#   #window: 0.5          s of ringing analysed
#   #onset_threshold: 8   how far above the standstill level an event starts
#   #quiet_fans:          fans to hold off while measuring, by section name,
#                         e.g. "controller_fan ebox_inlet, controller_fan
#                         ebox_exhaust_1". Only [controller_fan] sections.
#                         They resume when measuring stops.
#   #timeout: 600         s without a pluck before measuring stops
#   #save_path:           folder for raw clips of every pluck (off if unset)
#
#   BELT_TUNER_START / BELT_TUNER_STOP   measure / stop measuring
#   BELT_TUNER_PARK                      move to park_position
#   BELT_TUNER_MOVE AXIS=Y POS=120       move one axis (the sweep buttons)
#   BELT_TUNER                           print the current readings
#
# It never heats or extrudes. It moves only on BELT_TUNER_PARK and
# BELT_TUNER_MOVE (the page's Park and sweep position buttons), and
# refuses to start or move during a print.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import importlib.util
import logging
import os
import time

import numpy as np

POLL = 0.1
FAN_SETTLE = 5.0    # s for a fan that was just stopped to spin down


def _load_dsp():
    # belt_dsp.py lives next to the real file (this one is usually a symlink
    # in klippy/extras or klippy/plugins)
    here = os.path.dirname(os.path.realpath(__file__))
    spec = importlib.util.spec_from_file_location(
        "belt_tuner_dsp", os.path.join(here, "belt_dsp.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BeltTuner:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.chip_name = config.get("accel_chip", None)
        self.chip = None
        dsp = _load_dsp()
        band = config.getfloatlist("band", (50.0, 250.0), count=2)
        if not 5 <= band[0] < band[1]:
            raise config.error("belt_tuner: band must be 'low, high' in Hz")
        groups = []
        for line in config.get("belts", "A, B").split("\n"):
            name, sep, rest = line.partition(":")
            if not sep:
                name, rest = "", line
            belts = [b.strip() for b in rest.split(",") if b.strip()]
            if belts:
                groups.append((name.strip(), belts))
        axes = config.get("sweep_axes", None)
        if axes is None:
            # a group named after an axis sweeps that axis; the one pair of
            # a CoreXY sweeps Y (its front spans run along Y)
            kin = config.getsection("printer").get("kinematics", "")
            axes = [n[:1].lower() if n[:1].lower() in ("x", "y") else None
                    for n, _ in groups]
            if axes == [None] and "corexy" in kin:
                axes = ["y"]
        else:
            axes = [a.strip().lower() or None for a in axes.split(",")]
            if len(axes) != len(groups) or any(
                    a not in ("x", "y", None) for a in axes):
                raise config.error(
                    "belt_tuner: sweep_axes is x, y or empty, one per group")
        self.sweep_at = config.getfloatlist(
            "sweep_positions", (0.2, 0.35, 0.5, 0.65, 0.8))
        if len(self.sweep_at) < 2 or any(
                not 0.02 <= v <= 0.98 for v in self.sweep_at):
            raise config.error(
                "belt_tuner: sweep_positions are fractions of travel, 2 or more")
        targets = config.getfloatlist("target", (110.0,))
        if any(not band[0] <= t <= band[1] for t in targets):
            raise config.error("belt_tuner: target must lie inside band")
        try:
            self.session = self._session(dsp, config, band, groups, targets)
            self.session.axes = axes
        except ValueError as e:
            raise config.error("belt_tuner: %s" % e)
        self.park = config.getfloatlist("park_position", None)
        if self.park is not None and len(self.park) not in (2, 3):
            raise config.error("belt_tuner: park_position is x, y[, z]")
        self.park_speed = config.getfloat("park_speed", 100.0, above=0.0)
        self.timeout = config.getfloat("timeout", 600.0, minval=30.0)
        self.save_path = config.get("save_path", None)
        self.quiet_names = [n.strip() for n in
                            config.get("quiet_fans", "").split(",") if n.strip()]
        self.quieted = []           # (fan object, {attribute: value}) to restore
        self.aclient = None
        self.timer = None
        self.error = None
        self.started = self.last_activity = 0.0
        self.last_event = 0

        self.printer.register_event_handler("klippy:connect", self._connect)
        for ev in ("klippy:shutdown", "klippy:disconnect"):
            self.printer.register_event_handler(ev, self._halt)
        self.gcode.register_command("BELT_TUNER_START", self.cmd_START,
                                    desc="Start listening for belt plucks")
        self.gcode.register_command("BELT_TUNER_STOP", self.cmd_STOP,
                                    desc="Stop listening for belt plucks")
        self.gcode.register_command("BELT_TUNER_PARK", self.cmd_PARK,
                                    desc="Move the toolhead to the pluck position")
        self.gcode.register_command("BELT_TUNER_MOVE", self.cmd_MOVE,
                                    desc="Move one axis for the belt span sweep")
        self.gcode.register_command("BELT_TUNER", self.cmd_REPORT,
                                    desc="Report belt pluck readings")
        wh = self.printer.lookup_object("webhooks")
        wh.register_endpoint("belt_tuner/status", self._web_status)
        wh.register_endpoint("belt_tuner/command", self._web_command)
        wh.register_endpoint("belt_tuner/log", self._web_log)
        # next to klippy.log, so Mainsail/Fluidd list it for download
        klog = self.printer.get_start_args().get("log_file")
        self.log_file = (os.path.join(os.path.dirname(klog), "belt_tuner.log")
                         if klog else None)
        self.log_written = 0
        self.kinematics = config.getsection("printer").get("kinematics", "?")

    def _session(self, dsp, config, band, groups, targets):
        D = dsp.DEFAULTS
        return dsp.Session({
            "target": list(targets),
            "tolerance": config.getfloat("tolerance", 0.5, above=0.0),
            "band": band,
            "groups": groups,
            "span": config.getfloat("span", 0.0, minval=0.0),
            "mass": config.getfloat("belt_mass", 0.0084, above=0.0),
            # the pluck judge; defaults live in belt_dsp.py
            "min_snr": config.getfloat("min_snr", D["min_snr"], above=0.0),
            "min_stack": config.getfloat("min_stack", D["min_stack"], above=1.0),
            "min_clarity": config.getfloat("min_clarity", D["min_clarity"],
                                           minval=0.0, maxval=1.0),
            "min_ring": config.getfloat("min_ring", D["min_ring"], minval=0.0),
            "skip": config.getfloat("skip", D["skip"], minval=0.0, maxval=0.5),
            "window": config.getfloat("window", D["window"],
                                      minval=0.2, maxval=2.0),
            "thresh": config.getfloat("onset_threshold", D["thresh"], above=1.0),
        })

    def _connect(self):
        if self.chip_name is not None:
            self._find_chip()
        for name in self.quiet_names:
            fan = self.printer.lookup_object(name, None)
            if not (name.startswith("controller_fan ")
                    and hasattr(fan, "fan_speed") and hasattr(fan, "idle_speed")):
                raise self.printer.config_error(
                    "belt_tuner: quiet_fans takes [controller_fan] sections,"
                    " not '%s'" % name)

    # ----- fans

    def _quiet(self):
        # A controller fan sets its own speed once a second from these
        # values, so zeroing them stops it within a second; putting them
        # back lets it carry on as configured.
        if self.quieted:
            return
        for name in self.quiet_names:
            fan = self.printer.lookup_object(name)
            saved = {a: getattr(fan, a)
                     for a in ("fan_speed", "idle_speed", "standby_speed")
                     if hasattr(fan, a)}
            for a in saved:
                setattr(fan, a, 0.0)
            self.quieted.append((fan, saved))

    def _unquiet(self):
        for fan, saved in self.quieted:
            for a, v in saved.items():
                setattr(fan, a, v)
        self.quieted = []

    def _find_chip(self):
        # Looked up when first needed, not at connect: [resonance_tester]
        # fills in its chips in its own connect handler, which may run
        # after this one.
        name = self.chip_name
        if name is None:
            rt = self.printer.lookup_object("resonance_tester", None)
            chips = getattr(rt, "accel_chips", None) if rt else None
            if not chips:
                raise self.printer.command_error(
                    "belt_tuner: set accel_chip, or configure [resonance_tester]")
            self.chip = chips[0][1]
            return
        self.chip = self.printer.lookup_object(name.strip(), None)
        if not hasattr(self.chip, "start_internal_client"):
            raise self.printer.config_error(
                "belt_tuner: '%s' is not an accelerometer" % name)

    # ----- interlocks

    def _printing(self):
        ps = self.printer.lookup_object("print_stats", None)
        if ps is None:
            return False
        return ps.get_status(self.reactor.monotonic())["state"] == "printing"

    def _machine(self, eventtime):
        th = self.printer.lookup_object("toolhead")
        homed = th.get_status(eventtime).get("homed_axes", "")
        se = self.printer.lookup_object("stepper_enable", None)
        motors = False
        if se is not None:
            st = se.get_status(eventtime).get("steppers", {})
            motors = any(on for n, on in st.items()
                         if n.startswith(("stepper_x", "stepper_y")))
        self._locate()
        return {"homed": "x" in homed and "y" in homed, "motors": motors,
                "printing": self._printing()}

    def _locate(self):
        # commanded position: it is where the toolhead rests between moves
        pos = self.printer.lookup_object("toolhead").get_position()
        self.session.position = {"x": pos[0], "y": pos[1]}

    def _sweep_positions(self, eventtime):
        st = self.printer.lookup_object("toolhead").get_status(eventtime)
        lo, hi = st["axis_minimum"], st["axis_maximum"]
        out = []
        for axis in self.session.axes:
            if axis is None:
                out.append(None)
                continue
            i = "xy".index(axis)
            out.append([round(lo[i] + f * (hi[i] - lo[i]), 1)
                        for f in self.sweep_at])
        return out

    # ----- measuring

    def _start(self):
        if self.aclient is not None:
            return
        if self._printing():
            raise self.printer.command_error("belt_tuner: not during a print")
        self.error = None
        if self.chip is None:
            self._find_chip()
        self.aclient = self.chip.start_internal_client()
        self._quiet()
        self.session.start(settle=FAN_SETTLE if self.quieted else 0.0)
        if self.quieted:
            self.session.say("held off: %s" % ", ".join(self.quiet_names))
        self.log_written = 0
        self.session.say("%s, kinematics %s, chip %s" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), self.kinematics,
            self.chip_name or getattr(self.chip, "name", None)
            or type(self.chip).__name__))
        self.started = self.last_activity = self.reactor.monotonic()
        self.last_event = 0
        self.timer = self.reactor.register_timer(self._poll, self.reactor.NOW)

    def _stop(self, why=None):
        if self.aclient is None:
            return
        # the chip drops the client (and stops streaming) on its next batch
        self.aclient.is_finished = True
        self.aclient = None
        if self.timer is not None:
            self.reactor.unregister_timer(self.timer)
            self.timer = None
        self.session.stop()
        self._unquiet()
        self.error = why
        if why:
            self.session.say("stopped: %s" % why)
        self._save()

    def _halt(self):
        try:
            self._stop()
        except Exception:
            logging.exception("belt_tuner: stop on shutdown")

    def _flush_log(self):
        lines = self.session.log[self.log_written:]
        if not lines or not self.log_file:
            return
        try:
            fresh = self.log_written == 0
            if fresh and os.path.exists(self.log_file) \
                    and os.path.getsize(self.log_file) > 2000000:
                os.replace(self.log_file, self.log_file + ".1")
            with open(self.log_file, "a") as f:
                f.write(("\n" if fresh else "") + "\n".join(lines) + "\n")
            self.log_written += len(lines)
        except OSError:
            logging.exception("belt_tuner: writing %s", self.log_file)
            self.log_file = None

    def _save(self):
        self._flush_log()
        if not self.save_path:
            return
        try:
            folder = os.path.expanduser(self.save_path)
            os.makedirs(folder, exist_ok=True)
            name = time.strftime("pluck-%Y%m%d-%H%M%S.npz")
            self.session.save(os.path.join(folder, name))
        except Exception:
            logging.exception("belt_tuner: saving clips")

    def _poll(self, eventtime):
        try:
            return self._poll_inner(eventtime)
        except Exception:
            logging.exception("belt_tuner: analysis failed")
            self._stop("internal error, see klippy.log")
            return self.reactor.NEVER

    def _poll_inner(self, eventtime):
        ac = self.aclient
        if ac is None:
            return self.reactor.NEVER
        msgs = list(ac.msgs)
        del ac.msgs[:len(msgs)]
        rows = [r for m in msgs for r in m["data"]]
        self._locate()
        if rows:
            a = np.asarray(rows, dtype=float)
            self.session.feed(a[:, 0], a[:, 1:4])
        s = self.session
        self._flush_log()
        if s.event_id != self.last_event:
            self.last_event = s.event_id
            self.last_activity = eventtime
        if not s.n_end and eventtime - self.started > 3.0:
            self._stop("no data from the accelerometer")
        elif self._printing():
            self._stop("stopped: a print started")
        elif eventtime - self.last_activity > self.timeout:
            self._stop("stopped after %d s without a pluck" % self.timeout)
        if self.aclient is None:
            return self.reactor.NEVER
        return eventtime + POLL

    def _move(self, axis, value):
        if self._printing():
            raise self.printer.command_error("belt_tuner: not during a print")
        th = self.printer.lookup_object("toolhead")
        st = th.get_status(self.reactor.monotonic())
        if axis not in ("x", "y"):
            raise self.printer.command_error("belt_tuner: AXIS is X or Y")
        if axis not in st["homed_axes"]:
            raise self.printer.command_error(
                "belt_tuner: home %s first" % axis.upper())
        i = "xy".index(axis)
        if not st["axis_minimum"][i] <= value <= st["axis_maximum"][i]:
            raise self.printer.command_error(
                "belt_tuner: %s=%.1f is outside the axis" % (axis.upper(), value))
        pos = [None, None, None]
        pos[i] = value
        th.manual_move(pos, self.park_speed)
        th.wait_moves()
        self._locate()

    def _park(self):
        if self._printing():
            raise self.printer.command_error("belt_tuner: not during a print")
        th = self.printer.lookup_object("toolhead")
        now = self.reactor.monotonic()
        st = th.get_status(now)
        if "x" not in st["homed_axes"] or "y" not in st["homed_axes"]:
            raise self.printer.command_error("belt_tuner: home X and Y first")
        if self.park is not None:
            pos = list(self.park) + [None] * (3 - len(self.park))
        else:
            lo, hi = st["axis_minimum"], st["axis_maximum"]
            pos = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, None]
        if pos[2] is not None and "z" not in st["homed_axes"]:
            raise self.printer.command_error("belt_tuner: home Z first")
        th.manual_move(pos, self.park_speed)
        th.wait_moves()
        self._locate()

    # ----- g-code

    def cmd_START(self, gcmd):
        self._start()
        gcmd.respond_info("belt_tuner: listening. Keep hands off for %d s,"
                          " then follow the page." % self.session.cfg["noise_time"])

    def cmd_STOP(self, gcmd):
        self._stop()
        self.cmd_REPORT(gcmd)

    def cmd_PARK(self, gcmd):
        self._park()

    def cmd_MOVE(self, gcmd):
        self._move(gcmd.get("AXIS").lower(), gcmd.get_float("POS"))

    def cmd_REPORT(self, gcmd):
        st = self.session.status()
        lines = ["belt_tuner: %s, target %s Hz"
                 % ("listening (%s)" % st["phase"] if st["active"] else "stopped",
                    " / ".join("%.1f" % g["target"] for g in st["groups"]))]
        for b in st["belts"]:
            if b["hz"] is None:
                lines.append("  %s: no plucks" % b["name"])
                continue
            line = "  %s: %.1f Hz (%+.1f), %d plucks" % (
                b["name"], b["hz"], b["delta"], b["n"])
            if b["tension"] is not None:
                line += ", ~%.0f N on a %.0f mm span" % (b["tension"], b["span"])
            lines.append(line)
        gcmd.respond_info("\n".join(lines))

    # ----- web

    def _web_status(self, web_request):
        now = self.reactor.monotonic()
        machine = self._machine(now)        # also brings the position up to date
        st = self.session.status()
        st["machine"] = machine
        st["sweep_positions"] = self._sweep_positions(now)
        st["error"] = self.error
        st["quiet_fans"] = len(self.quieted)
        web_request.send(st)

    def _web_log(self, web_request):
        web_request.send({"log": "\n".join(self.session.log),
                          "file": self.log_file})

    def _web_command(self, web_request):
        cmd = web_request.get_str("cmd")
        args = web_request.get_dict("args", {})
        try:
            if cmd in ("start", "stop", "park"):
                # through the g-code queue, so it waits its turn behind
                # whatever the printer is doing
                if cmd != "stop" and self._printing():
                    raise ValueError("not during a print")
                self.gcode.run_script("BELT_TUNER_" + cmd.upper())
            elif cmd == "move":
                if self._printing():
                    raise ValueError("not during a print")
                axis = self.session.axes[self.session.group_of[self.session.belt]]
                if axis is None:
                    raise ValueError("no sweep axis for this belt")
                self.gcode.run_script("BELT_TUNER_MOVE AXIS=%s POS=%.3f"
                                      % (axis.upper(), float(args["pos"])))
                self.last_activity = self.reactor.monotonic()
            else:
                self.session.command(cmd, args)
                self.last_activity = self.reactor.monotonic()
        except ValueError as e:
            raise web_request.error(str(e))
        self._web_status(web_request)

    def get_status(self, eventtime):
        s = self.session
        return {"active": s.active, "phase": s.phase,
                "targets": list(s.targets),
                "belts": {b: s.belt_summary(b)["hz"] for b in s.cfg["belts"]}}


def load_config(config):
    return BeltTuner(config)
