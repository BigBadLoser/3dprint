"""The Klipper plugin against a stand-in printer: enough of the reactor,
webhooks, g-code and accelerometer interfaces to run a whole session."""
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import belt_tuner    # noqa: E402
import synth         # noqa: E402


class Error(Exception):
    pass


class Reactor:
    NOW, NEVER = 0.0, 9e15

    def __init__(self):
        self.now = 100.0
        self.timers = []

    def monotonic(self):
        return self.now

    def register_timer(self, cb, when):
        t = [cb, when]
        self.timers.append(t)
        return t

    def unregister_timer(self, t):
        self.timers.remove(t)

    def run(self, seconds, step=0.1, each=None):
        end = self.now + seconds
        while self.now < end:
            self.now += step
            if each:
                each(step)
            for t in list(self.timers):
                if t in self.timers and t[1] <= self.now:
                    t[1] = t[0](self.now)


class Chip:
    """Batches of [time, x, y, z] rows, the way Klipper's and Beacon's
    internal accelerometer clients collect them."""
    def __init__(self):
        self.sim = synth.Printer()
        self.clients = []

    def start_internal_client(self):
        c = types.SimpleNamespace(msgs=[], is_finished=False)
        self.clients.append(c)
        return c

    def produce(self, seconds):
        t, x = self.sim.read(seconds)
        rows = [[a, b[0], b[1], b[2]] for a, b in zip(t.tolist(), x.tolist())]
        self.clients = [c for c in self.clients if not c.is_finished]
        for c in self.clients:
            c.msgs.append({"data": rows})


class Config:
    error = Error

    def __init__(self, printer, opts):
        self.printer, self.opts = printer, opts

    def get_printer(self):
        return self.printer

    def getsection(self, name):
        return Config(self.printer, {"kinematics": self.opts.get("kinematics", "cartesian")})

    def get(self, k, default=None):
        return self.opts.get(k, default)

    def getfloat(self, k, default=None, **kw):
        return float(self.opts.get(k, default))

    def getfloatlist(self, k, default=None, count=None):
        v = self.opts.get(k)
        return default if v is None else tuple(float(x) for x in v.split(","))


class WebRequest:
    error = Error

    def __init__(self, params=None):
        self.params, self.result = params or {}, None

    def get_str(self, k):
        return self.params[k]

    def get_dict(self, k, default=None):
        return self.params.get(k, default)

    def send(self, data):
        self.result = data


class Printer:
    config_error = command_error = Error
    extra = {}

    def __init__(self, **opts):
        self.reactor = Reactor()
        self.logdir = tempfile.mkdtemp()
        self.chip = Chip()
        self.state = "standby"
        self.homed = "xyz"
        self.moves = []
        self.commands, self.endpoints, self.events = {}, {}, {}
        p = self
        self.objects = {
            "gcode": types.SimpleNamespace(
                register_command=lambda n, f, desc=None: p.commands.__setitem__(n, f),
                run_script=lambda s: p.script(s)),
            "webhooks": types.SimpleNamespace(
                register_endpoint=lambda n, f: p.endpoints.__setitem__(n, f)),
            "print_stats": types.SimpleNamespace(
                get_status=lambda t: {"state": p.state}),
            "stepper_enable": types.SimpleNamespace(
                get_status=lambda t: {"steppers": {"stepper_x": True, "extruder": False}}),
            "toolhead": types.SimpleNamespace(
                get_status=lambda t: {"homed_axes": p.homed,
                                      "axis_minimum": (0, 0, 0), "axis_maximum": (300, 300, 250)},
                manual_move=lambda pos, speed: p.moves.append((pos, speed)),
                get_position=lambda: p.position(),
                wait_moves=lambda: None),
            # like the real one, it knows its chips only after its connect
            "resonance_tester": types.SimpleNamespace(),
        }
        self.objects.update(self.extra)
        self.said = []
        self.tuner = belt_tuner.load_config(Config(self, opts))
        self.events["klippy:connect"]()
        self.objects["resonance_tester"].accel_chips = [("xy", self.chip)]

    def position(self):
        pos = [150.0, 150.0, 10.0, 0.0]
        for target, _ in self.moves:
            pos[:3] = [v if t is None else t for t, v in zip(target, pos)]
        return pos

    def gcmd(self, params=None):
        return types.SimpleNamespace(
            respond_info=self.said.append, get=lambda k: params[k],
            get_float=lambda k: float(params[k]))

    def script(self, s):
        words = s.split()
        self.commands[words[0]](self.gcmd(dict(w.split("=") for w in words[1:])))

    def get_start_args(self):
        return {"log_file": os.path.join(self.logdir, "klippy.log")}

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=Error):
        if name in self.objects:
            return self.objects[name]
        if default is Error:
            raise Error(name)
        return default

    def register_event_handler(self, ev, cb):
        self.events[ev] = cb

    def web(self, cmd=None, args=None):
        r = WebRequest({"cmd": cmd, "args": args or {}})
        self.endpoints["belt_tuner/command" if cmd else "belt_tuner/status"](r)
        return r.result

    def run(self, seconds):
        self.reactor.run(seconds, each=self.chip.produce)


class TestPlugin(unittest.TestCase):
    def test_whole_session(self):
        p = Printer(span="150", belt_mass="0.0126")
        st = p.web()
        self.assertFalse(st["active"])
        self.assertEqual(st["machine"], {"homed": True, "motors": True, "printing": False})
        self.assertTrue(p.web("start")["active"])
        p.run(5.0)
        self.assertEqual(p.web()["phase"], "tap")
        for _ in range(3):
            p.chip.sim.tap()
            p.run(1.0)
        self.assertEqual(p.web()["phase"], "tune")
        for name in ("A", "B"):
            p.web("select", {"belt": name})
            for _ in range(3):
                p.chip.sim.pluck(110.0)
                p.run(1.2)
        st = p.web()
        self.assertTrue(st["matched"], st["belts"])
        self.assertLess(len(p.chip.clients[0].msgs), 3)      # drained as it goes
        self.assertAlmostEqual(p.tuner.get_status(0)["belts"]["A"], 110.0, delta=0.4)
        p.web("stop")
        self.assertIn("A: 110", p.said[-1])
        p.chip.produce(0.1)
        self.assertEqual(p.chip.clients, [])                 # chip released
        self.assertEqual(p.reactor.timers, [])
        self.assertTrue(p.web()["belts"][0]["n"])            # readings survive stop

    def test_four_belts_in_two_groups(self):
        p = Printer(belts="\n  X: X front, X rear\n  Y: Y left, Y right",
                    target="110, 88")
        st = p.web()
        self.assertEqual([g["name"] for g in st["groups"]], ["X", "Y"])
        self.assertEqual([b["target"] for b in st["belts"]], [110, 110, 88, 88])
        p.web("start")
        p.run(5.0)
        p.web("phase", {"phase": "tune"})
        for name, hz in (("X front", 110.0), ("X rear", 110.2),
                         ("Y left", 88.1), ("Y right", 80.0)):
            p.web("select", {"belt": name})
            for _ in range(3):
                p.chip.sim.pluck(hz)
                p.run(1.2)
        st = p.web()
        self.assertEqual([g["matched"] for g in st["groups"]], [True, False])
        self.assertFalse(st["matched"])
        self.assertEqual(st["belts"][3]["state"], "low")
        self.assertEqual(st["target"], 88)                  # the selected group's
        st = p.web("set", {"target": 80})                   # moves Y only
        self.assertEqual([g["target"] for g in st["groups"]], [110, 80])
        self.assertEqual(st["belts"][3]["state"], "ok")
        self.assertIn("110.0 / 80.0", (p.web("stop"), p.said[-1])[1])
        with self.assertRaises(Error):
            Printer(belts="A, A")
        with self.assertRaises(Error):
            Printer(belts="\n  A, B\n  C, D", target="110, 96, 80")

    def test_sweep_moves_only_the_belt_axis(self):
        p = Printer(belts="\n  X: X front, X rear\n  Y: Y left, Y right")
        st = p.web()
        self.assertEqual(st["sweep_positions"], [[60.0, 105.0, 150.0, 195.0, 240.0]] * 2)
        self.assertEqual([g["axis"] for g in st["groups"]], ["x", "y"])
        p.web("start")
        p.web("select", {"belt": "Y left"})
        p.web("sweep")
        st = p.web("move", {"pos": 210.0})
        self.assertEqual(p.moves, [([None, 210.0, None], 100.0)])
        self.assertEqual(st["sweep"]["pos"], 210.0)
        with self.assertRaises(Error):
            p.web("move", {"pos": 400.0})                   # off the axis
        p.state = "printing"
        with self.assertRaises(Error):
            p.web("move", {"pos": 100.0})
        self.assertEqual(len(p.moves), 1)
        self.assertEqual(Printer().web()["sweep_positions"], [None])

    def test_corexy_defaults(self):
        # nothing configured but [belt_tuner]: belts A and B, swept along Y
        p = Printer(kinematics="corexy")
        st = p.web()
        self.assertEqual([b["name"] for b in st["belts"]], ["A", "B"])
        self.assertEqual([g["axis"] for g in st["groups"]], ["y"])
        p.web("start")
        p.web("sweep")
        p.web("move", {"pos": 90.0})
        self.assertEqual(p.moves, [([None, 90.0, None], 100.0)])
        # explicit settings win over the kinematics
        p = Printer(kinematics="corexy", sweep_axes="x")
        self.assertEqual(p.web()["groups"][0]["axis"], "x")
        p = Printer(kinematics="corexy", belts="Upper, Lower", sweep_axes="")
        self.assertEqual(p.web()["groups"][0]["axis"], None)
        with self.assertRaises(Error):
            Printer().web("move", {"pos": 100.0})

    def test_refuses_during_print(self):
        p = Printer()
        p.state = "printing"
        with self.assertRaises(Error):
            p.web("start")
        with self.assertRaises(Error):
            p.web("park")
        self.assertEqual(p.moves, [])
        p.state = "standby"
        p.web("start")
        p.run(1.0)
        p.state = "printing"
        p.run(0.5)
        st = p.web()
        self.assertFalse(st["active"])
        self.assertIn("print", st["error"])

    def test_park(self):
        p = Printer()
        p.web("park")
        self.assertEqual(p.moves, [([150.0, 150.0, None], 100.0)])
        p = Printer(park_position="120, 20, 30", park_speed="50")
        p.web("park")
        self.assertEqual(p.moves, [([120.0, 20.0, 30.0], 50.0)])
        p.homed = ""
        with self.assertRaises(Error):
            p.web("park")

    def test_timeout_and_dead_accelerometer(self):
        p = Printer(timeout="30")
        p.web("start")
        p.run(35.0)
        st = p.web()
        self.assertFalse(st["active"])
        self.assertIn("without a pluck", st["error"])
        p.web("start")
        p.reactor.run(4.0)                                   # no samples at all
        self.assertIn("no data", p.web()["error"])

    def test_named_chip_and_missing_chip(self):
        with self.assertRaises(Error):              # named, but no such object
            Printer(accel_chip="beacon")
        p = Printer()
        p.objects["beacon"] = p.chip
        p.tuner.chip_name = "beacon"
        p.web("start")
        self.assertTrue(p.web()["active"])
        p = Printer()
        del p.objects["resonance_tester"]
        with self.assertRaises(Error):
            p.web("start")

    def test_judge_settings_from_config(self):
        p = Printer(min_snr="5", skip="0.12", onset_threshold="4")
        c = p.tuner.session.cfg
        self.assertEqual((c["min_snr"], c["skip"], c["thresh"]), (5.0, 0.12, 4.0))
        self.assertEqual(c["min_ring"], 0.04)

    def test_log_tells_the_story(self):
        p = Printer(belts="\n  X: X front, X rear\n  Y: Y left, Y right")
        p.web("start")
        p.run(5.0)
        p.web("phase", {"phase": "tune"})
        p.chip.sim.pluck(110.0)
        p.run(1.2)
        p.chip.sim.knock()
        p.run(1.2)
        r = WebRequest()
        p.endpoints["belt_tuner/log"](r)
        log = r.result["log"]
        for want in ("belt_tuner log v1", "kinematics cartesian",
                     "X[X front, X rear] axis=x", "min_snr=20", "accelerometer 3200",
                     "quiet done", "quiet spec f0=50", "pluck #1 belt=X front pos=150.0 OK",
                     "REJECTED", "  level ", "  spec f0=50", " | raw "):
            self.assertIn(want, log)
        p.web("stop")
        text = open(r.result["file"]).read()
        self.assertIn("pluck #1", text)
        self.assertIn("stop. X front", text)
        self.assertEqual(text.count("belt_tuner log v1"), 1)
        p.web("start")                              # a second session appends
        p.run(0.5)
        p.web("stop")
        self.assertEqual(open(r.result["file"]).read().count("belt_tuner log v1"), 2)

    def test_quiet_fans_are_held_off_and_given_back(self):
        fan = types.SimpleNamespace(fan_speed=0.4, idle_speed=0.4, standby_speed=0.1)
        Printer.extra = {"controller_fan ebox": fan, "fan": types.SimpleNamespace()}
        try:
            p = Printer(quiet_fans="controller_fan ebox")
            p.web("start")
            self.assertEqual((fan.fan_speed, fan.idle_speed, fan.standby_speed), (0, 0, 0))
            self.assertEqual(p.web()["quiet_fans"], 1)
            p.run(6.0)
            self.assertEqual(p.web()["phase"], "noise")     # waiting for spin-down
            p.run(3.0)
            self.assertEqual(p.web()["phase"], "tap")
            p.web("stop")
            self.assertEqual((fan.fan_speed, fan.idle_speed, fan.standby_speed), (0.4, 0.4, 0.1))
            p.web("start")
            p.events["klippy:shutdown"]()                   # also on a shutdown
            self.assertEqual(fan.fan_speed, 0.4)
            p.web("start")
            p.state = "printing"                            # and when a print starts
            p.run(0.5)
            self.assertEqual(fan.fan_speed, 0.4)
            for bad in ("fan", "controller_fan nope"):
                with self.assertRaises(Error):
                    Printer(quiet_fans=bad)
        finally:
            Printer.extra = {}

    def test_shutdown_stops(self):
        p = Printer()
        p.web("start")
        p.run(1.0)
        p.events["klippy:shutdown"]()
        self.assertFalse(p.web()["active"])

    def test_bad_command_is_a_web_error(self):
        p = Printer()
        with self.assertRaises(Error):
            p.web("select", {"belt": "nope"})


if __name__ == "__main__":
    unittest.main()
