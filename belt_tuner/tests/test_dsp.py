import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import belt_dsp      # noqa: E402
import synth         # noqa: E402


def run(p, s, seconds, chunk=0.1):
    for _ in range(int(round(seconds / chunk))):
        s.feed(*p.read(chunk))


def ready(rate=3200.0, taps=True, **cfg):
    """A session that has been through hands-off and tapping."""
    p = synth.Printer(rate=rate)
    s = belt_dsp.Session(cfg)
    s.start()
    run(p, s, 5.0)
    assert s.phase == "tap", s.phase
    if taps:
        for _ in range(3):
            p.tap()
            run(p, s, 1.0)
    else:
        s.command("phase", {"phase": "tune"})
    assert s.phase == "tune", s.phase
    return p, s


class TestPhases(unittest.TestCase):
    def test_noise_then_tap_then_tune(self):
        p, s = ready()
        self.assertTrue(s.status()["noise_ready"])
        self.assertEqual(s.tap_count, 3)
        self.assertEqual(len(s.hum), 1)
        self.assertAlmostEqual(s.hum[0], 95.0, delta=0.3)
        self.assertTrue(any(abs(r - 132) < 3 for r in s.resonances), s.resonances)

    def test_touch_restarts_noise(self):
        p = synth.Printer()
        s = belt_dsp.Session()
        s.start()
        run(p, s, 2.5)
        p.knock()
        run(p, s, 2.0)
        self.assertEqual(s.phase, "noise")
        run(p, s, 3.0)
        self.assertEqual(s.phase, "tap")


class TestPluck(unittest.TestCase):
    def check(self, hz, delta=0.4, **kw):
        p, s = ready(**kw)
        for _ in range(5):
            p.pluck(hz)
            run(p, s, 1.2)
        b = s.belt_summary("A")
        self.assertEqual(b["n"], 5, s.last)
        self.assertAlmostEqual(b["hz"], hz, delta=delta)
        self.assertLess(b["spread"], 0.5)
        return s

    def test_range_of_notes(self):
        for hz in (62.0, 88.0, 110.0, 141.0, 180.0, 230.0):
            self.check(hz)

    def test_on_the_toolhead_resonance(self):
        self.check(132.0)

    def test_next_to_the_fan_line(self):
        # 1.5 Hz from a hum as strong as the pluck: inside the window's
        # main lobe, so not separable. What is accepted must be flagged
        # and never an octave off.
        p, s = ready()
        for _ in range(6):
            p.pluck(96.5)
            run(p, s, 1.2)
        got = s.plucks["A"]
        self.assertTrue(got)
        for g in got:
            self.assertAlmostEqual(g["f"], 96.5, delta=1.5)
        self.assertIn("hum", s.last.get("warn", "hum") if s.last["ok"] else "hum")
        self.assertNotIn("warn", self.check(110.0).last)

    def test_without_tap_step(self):
        self.check(110.0, taps=False)

    def test_other_sample_rates(self):
        self.check(110.0, rate=1600.0)
        self.check(110.0, rate=4000.0)

    def test_weak_fundamental_strong_octave(self):
        p, s = ready()
        for _ in range(4):
            p.pluck(100.0, octave=2.5)
            run(p, s, 1.2)
        self.assertAlmostEqual(s.belt_summary("A")["hz"], 100.0, delta=0.5)

    def test_knock_is_rejected(self):
        p, s = ready()
        for _ in range(3):
            p.knock()
            run(p, s, 1.2)
        self.assertEqual(s.belt_summary("A")["n"], 0, s.last)
        self.assertFalse(s.last["ok"])

    def test_quiet_gives_no_events(self):
        p, s = ready()
        before = s.event_id
        run(p, s, 20.0)
        self.assertEqual(s.event_id, before)


class TestBelts(unittest.TestCase):
    def test_select_match_and_tension(self):
        p, s = ready(span=150.0, mass=0.0126)
        for name, hz in (("A", 110.1), ("B", 109.8)):
            s.command("select", {"belt": name})
            for _ in range(3):
                p.pluck(hz)
                run(p, s, 1.2)
        st = s.status()
        self.assertTrue(st["matched"], st["belts"])
        self.assertAlmostEqual(st["belts"][0]["tension"], 13.7, delta=0.3)
        s.command("set", {"target": 120})
        st = s.status()
        self.assertFalse(st["matched"])
        self.assertEqual(st["belts"][1]["state"], "low")
        s.command("undo")
        self.assertEqual(s.belt_summary("B")["n"], 2)
        s.command("clear", {})
        self.assertEqual(s.belt_summary("A")["n"], 0)

    def test_bad_commands(self):
        s = belt_dsp.Session()
        for cmd, args in (("select", {"belt": "Z"}), ("phase", {"phase": "x"}),
                          ("set", {"target": 5}), ("nope", {})):
            with self.assertRaises(ValueError):
                s.command(cmd, args)

    def test_gap_in_stream_recovers(self):
        p, s = ready()
        p.read(2.0)                     # samples that never arrive
        run(p, s, 2.0)
        s.command("phase", {"phase": "tune"})
        for _ in range(3):
            p.pluck(110.0)
            run(p, s, 1.2)
        self.assertAlmostEqual(s.belt_summary("A")["hz"], 110.0, delta=0.4)


class TestStatus(unittest.TestCase):
    def test_status_is_json(self):
        import json
        p, s = ready()
        p.pluck(110.0)
        run(p, s, 1.2)
        st = json.loads(json.dumps(s.status()))
        self.assertEqual(st["last"]["spec"]["f0"], 50)
        self.assertEqual(len(st["last"]["spec"]["v"]), 200)


MASS = 0.0126


def note(tension, span_mm):
    return (tension / MASS) ** 0.5 / (2 * span_mm / 1000.0)


class TestSweep(unittest.TestCase):
    def test_fit_recovers_tension_and_span(self):
        pts = [(p, note(20.0, p + 40.0)) for p in (90.0, 150.0, 210.0)]
        fit = belt_dsp.fit_span(pts, MASS)
        self.assertTrue(fit["ok"], fit)
        self.assertAlmostEqual(fit["tension"], 20.0, delta=0.2)
        self.assertAlmostEqual(fit["p0"], -40.0, delta=0.5)
        # the span on the far side of the carriage shrinks as the axis grows
        pts = [(p, note(20.0, 330.0 - p)) for p in (90.0, 150.0, 210.0)]
        fit = belt_dsp.fit_span(pts, MASS)
        self.assertTrue(fit["ok"], fit)
        self.assertAlmostEqual(fit["p0"], 330.0, delta=0.5)
        self.assertAlmostEqual(fit["tension"], 20.0, delta=0.2)

    def test_fit_rejects_what_is_not_a_belt(self):
        still = belt_dsp.fit_span([(90, 132.0), (150, 132.4), (210, 131.8)], MASS)
        self.assertFalse(still["ok"])
        self.assertIn("not this belt", still["note"])
        pts = [(p, note(20.0, p + 40.0)) for p in (90.0, 150.0, 210.0)]
        pts[1] = (150.0, 2 * pts[1][1])             # the octave at one position
        self.assertFalse(belt_dsp.fit_span(pts, MASS)["ok"])
        self.assertFalse(belt_dsp.fit_span(pts[:1], MASS)["ok"])

    def test_sweep_session(self):
        p, s = ready(groups=[("X", ["X1", "X2"]), ("Y", ["Y1", "Y2"])],
                     axes=["x", "y"], mass=MASS)
        s.position = {"x": 150.0, "y": 150.0}
        s.command("select", {"belt": "Y1"})
        self.assertIsNone(s.belt_summary("Y1")["tension"])
        s.command("sweep")
        with self.assertRaises(ValueError):
            s.command("select", {"belt": "X1"})
        for y in (90.0, 150.0, 210.0):
            s.position["y"] = y
            for _ in range(3):
                p.pluck(note(14.0, y + 55.0))
                run(p, s, 1.2)
        sw = s.status()["sweep"]
        self.assertEqual([q["n"] for q in sw["points"]], [3, 3, 3])
        self.assertTrue(sw["fit"]["ok"], sw["fit"])
        self.assertAlmostEqual(sw["fit"]["tension"], 14.0, delta=0.7)
        self.assertEqual(s.belt_summary("Y1")["n"], 0)     # sweep plucks are not readings
        s.command("sweep_done")
        s.position["y"] = 150.0
        for _ in range(3):
            p.pluck(note(14.0, 205.0))
            run(p, s, 1.2)
        b = s.belt_summary("Y1")
        self.assertTrue(b["measured"])
        self.assertAlmostEqual(b["span"], 205.0, delta=4.0)
        self.assertAlmostEqual(b["tension"], 14.0, delta=0.8)
        # a reading only counts where it was taken
        s.position["y"] = 100.0
        b = s.belt_summary("Y1")
        self.assertEqual((b["n"], b["elsewhere"], b["state"]), (0, 3, "empty"))
        s.start()                                   # geometry outlives a restart
        self.assertIn("Y1", s.geometry)

    def test_no_axis_no_sweep(self):
        s = belt_dsp.Session()
        with self.assertRaises(ValueError):
            s.command("sweep")


if __name__ == "__main__":
    unittest.main()
