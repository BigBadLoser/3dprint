#!/usr/bin/env python3
"""Desk simulator: the belt tuner page and analysis without a printer.

    python3 belt_tuner/dev_server.py [--port 8125]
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


TRUE = {"X front": 104.0, "X rear": 113.0, "Y left": 82.0, "Y right": 91.0}
GROUPS = [("X", ["X front", "X rear"]), ("Y", ["Y left", "Y right"])]


class Sim:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = belt_dsp.Session(
            {"groups": GROUPS, "target": [110.0, 88.0],
             "span": 150.0, "mass": 0.0126})
        self.printer = synth.Printer()
        self.true = dict(TRUE)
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
        st["dev"] = {"true": self.true}
        return st

    def command(self, cmd, args):
        s = self.session
        if cmd == "start":
            self.printer = synth.Printer(seed=int(time.time()))
            self.true = dict(TRUE)
            s.start()
        elif cmd == "stop":
            s.stop()
        elif cmd == "park":
            self.homed = True
        elif cmd == "dev_tap":
            self.printer.tap()
        elif cmd == "dev_knock":
            self.printer.knock()
        elif cmd == "dev_pluck":
            self.printer.pluck(self.true[s.belt])
        elif cmd == "dev_turn":
            self.true[s.belt] = round(self.true[s.belt] + float(args["hz"]), 2)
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
    a = ap.parse_args()
    Handler.sim = Sim()
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("belt tuner simulator: http://%s:%d/server/belt_tuner" % (a.bind, a.port))
    srv.serve_forever()


if __name__ == "__main__":
    main()
