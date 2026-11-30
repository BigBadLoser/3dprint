#!/usr/bin/env python3
"""Desk simulator: the belt tuner page and analysis without a printer.

    python3 belt_tuner/dev_server.py [--printer k3|trident] [--port 8125]
    open http://localhost:8125/server/belt_tuner

A made-up accelerometer (synth.py) feeds the real analysis (belt_dsp.py)
in real time, behind the same URLs Moonraker exposes on a printer. The
page shows extra buttons to tap the toolhead, pluck a belt or knock the
frame; each simulated belt has its own "true" frequency that the
tighten/loosen buttons move.
"""
import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
import sys                              # noqa: E402
sys.path.insert(0, HERE)
import belt_dsp                         # noqa: E402
import synth                            # noqa: E402


# Each simulated belt has a tension (N) and a free span that grows with
# its axis: span = position + offset mm. Its note follows from both.
PRINTERS = {
    # cross gantry, one belt per side, opposite belts carry one rail
    "k3": {
        "groups": [("X", ["X front", "X rear"]), ("Y", ["Y left", "Y right"])],
        "axes": ["x", "y"], "target": [110.0, 80.0], "mass": 0.0126,
        "tension": {"X front": 19.7, "X rear": 23.2,
                    "Y left": 12.56, "Y right": 15.12},
        "offset": {"X front": 40.0, "X rear": 40.0,
                   "Y left": 55.0, "Y right": 55.0},
    },
    # CoreXY: two belts, plucked on the front spans that run along Y
    "trident": {
        "groups": [("", ["A", "B"])],
        "axes": ["y"], "target": [110.0], "mass": 0.0084,
        "tension": {"A": 10.7, "B": 12.6},
        "offset": {"A": 25.0, "B": 25.0},
    },
}
TRAVEL = 300.0


class Sim:
    def __init__(self, kind="k3", faint=False):
        self.faint = faint
        self.lock = threading.Lock()
        self.kind = PRINTERS[kind]
        self.session = belt_dsp.Session(
            {k: self.kind[k] for k in ("groups", "axes", "target", "mass")})
        self.session.position = {"x": TRAVEL / 2, "y": TRAVEL / 2}
        self.printer = self._printer(1)
        self.true = dict(self.kind["tension"])
        self.homed = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        t0 = time.monotonic()
        fed = 0.0
        while True:
            time.sleep(0.05)
            with self.lock:
                due = time.monotonic() - t0 - fed
                fed += due
                t, x = self.printer.read(due)
                self.session.feed(t, x)

    def status(self):
        st = self.session.status()
        st["machine"] = {"homed": self.homed, "motors": self.homed,
                         "printing": False}
        st["error"] = None
        st["sweep_positions"] = [[round(f * TRAVEL, 1) for f in (0.2, 0.35, 0.5, 0.65, 0.8)]
                                 for _ in self.kind["groups"]]
        st["dev"] = {"true": {b: round(self.note(b), 1) for b in self.true}}
        return st

    def _printer(self, seed):
        if not self.faint:
            return synth.Printer(seed=seed)
        # what the K3's Beacon hears: three steady hums, and plucks that
        # arrive as a thump with the note barely above the noise, next to
        # another faint note that is not the belt
        p = synth.Printer(rate=3300.0, resonance=146.0, seed=seed)
        p.hums = [(170.8, 1.0), (195.8, 1.6), (299.9, 1.2)]
        return p

    def note(self, belt):
        s = self.session
        span = (s.pos(belt) + self.kind["offset"][belt]) / 1000.0
        return (self.true[belt] / self.kind["mass"]) ** 0.5 / (2 * span)

    def command(self, cmd, args):
        s = self.session
        if cmd == "start":
            self.printer = self._printer(int(time.time()))
            self.true = dict(self.kind["tension"])
            s.start()
        elif cmd == "stop":
            s.stop()
        elif cmd == "park":
            self.homed = True
            s.position = {"x": TRAVEL / 2, "y": TRAVEL / 2}
        elif cmd == "move":
            s.position[s.axes[s.group_of[s.belt]]] = float(args["pos"])
        elif cmd == "dev_tap":
            self.printer.tap()
        elif cmd == "dev_knock":
            self.printer.knock()
        elif cmd == "dev_pluck":
            if self.faint:
                self.printer.faint_pluck(self.note(s.belt), other=130.0)
            else:
                self.printer.pluck(self.note(s.belt))
        elif cmd == "dev_turn":
            # tension goes with the square of the note
            k = 1 + float(args["hz"]) / self.note(s.belt)
            self.true[s.belt] = self.true[s.belt] * k * k
        else:
            s.command(cmd, args)


class Handler(BaseHTTPRequestHandler):
    sim = None

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _status(self):
        self._send(200, json.dumps({"result": self.sim.status()}))

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/server/belt_tuner"):
            with open(os.path.join(HERE, "web", "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=UTF-8")
        elif path == "/printer/belt_tuner/status":
            with self.sim.lock:
                self._status()
        elif path == "/printer/belt_tuner/log":
            with self.sim.lock:
                self._send(200, json.dumps({"result": {
                    "log": "\n".join(self.sim.session.log), "file": None}}))
        else:
            self._send(404, json.dumps({"error": {"message": "not found"}}))

    def do_POST(self):
        if self.path != "/printer/belt_tuner/command":
            return self._send(404, json.dumps({"error": {"message": "not found"}}))
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
            with self.sim.lock:
                self.sim.command(req.get("cmd"), req.get("args") or {})
                self._status()
        except (ValueError, KeyError, TypeError) as e:
            self._send(400, json.dumps({"error": {"message": str(e)}}))

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--port", type=int, default=8125)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--printer", choices=sorted(PRINTERS), default="k3",
                    help="belt layout to simulate")
    ap.add_argument("--faint", action="store_true",
                    help="plucks barely reach the accelerometer (as on the K3)")
    a = ap.parse_args()
    Handler.sim = Sim(a.printer, a.faint)
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("belt tuner simulator: http://%s:%d/server/belt_tuner" % (a.bind, a.port))
    srv.serve_forever()


if __name__ == "__main__":
    main()
