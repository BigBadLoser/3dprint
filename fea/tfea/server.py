"""Local web workbench. Run as: python -m tfea.server [--port 8765] [--data DIR]"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

from .params import PROFILE_PARAMS, base_key, cfd_key, full_key

WEB = os.path.join(os.path.dirname(__file__), "web")
DATA = os.path.expanduser(os.environ.get("TFEA_DATA", "~/.tfea"))
JOBS: dict[str, subprocess.Popen] = {}
_ID = re.compile(r"^[0-9a-f]{12}$")
MAX_UPLOAD = 512 * 1024 * 1024


def _dir(pid: str) -> str:
    if not _ID.match(pid):
        raise KeyError(pid)
    d = os.path.join(DATA, pid)
    if not os.path.isdir(d):
        raise KeyError(pid)
    return d


def _read(path: str, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _status(pid: str) -> dict:
    d = _dir(pid)
    st = _read(os.path.join(d, "status.json"), {"state": "idle", "message": ""})
    proc = JOBS.get(pid)
    if st.get("state") == "running" and (proc is None or proc.poll() is not None):
        # the worker died without reporting (crash in native code, or server restart)
        st = {**st, "state": "error", "error": "the job stopped unexpectedly", "message": "the job stopped unexpectedly"}
    if st.get("state") == "running" and st.get("started"):
        # the clock runs between messages too, and a long silence is shown as such
        now = time.time()
        st["elapsed_s"] = round(now - st["started"], 1)
        st["quiet_s"] = round(now - st.get("updated", st["started"]), 1)
    st["console"] = _console(d, st.pop("tool_log", None) if st.get("state") == "running" else None)
    st.pop("tool_log", None)
    return st


def _tail(path: str, start: int = 0, most: int = 20000) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(min(max(start, size - most), size))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [ln[:300] for ln in text.splitlines() if ln.strip()]


def _console(d: str, tool_log: str | None, lines: int = 60) -> list[str]:
    """The end of what the current (or last) job printed, and of the log of the program it is running now."""
    out = _tail(os.path.join(d, "worker.log"), LOG_START.get(os.path.basename(d), 0))
    # only a log inside the project: the path comes from a file in the project folder
    if tool_log and os.path.realpath(tool_log).startswith(os.path.realpath(d) + os.sep):
        out += [f"--- {os.path.basename(tool_log)} ---"] + _tail(tool_log)
    return out[-lines:]


LOG_START: dict[str, int] = {}      # project -> where its current job's output starts in worker.log


def _start(pid: str, job: str) -> None:
    d = _dir(pid)
    proc = JOBS.get(pid)
    if proc is not None and proc.poll() is None:
        raise RuntimeError("a job is already running for this project")
    with open(os.path.join(d, "status.json"), "w") as f:
        json.dump({"job": job, "state": "running", "message": "starting", "elapsed_s": 0, "log": []}, f)
    log = open(os.path.join(d, "worker.log"), "a")
    LOG_START[pid] = os.path.getsize(os.path.join(d, "worker.log"))
    # its own process group, so cancelling also stops the solvers it started
    JOBS[pid] = subprocess.Popen([sys.executable, "-m", "tfea.worker", job, d], stdout=log, stderr=log,
                                 cwd=os.path.dirname(os.path.dirname(__file__)), start_new_session=True)


def _stop(proc: subprocess.Popen) -> None:
    """End a job and everything it started (mpirun, the solver ranks)."""
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(wait)
            os.killpg(proc.pid, 0)          # children may outlive the worker for a moment
        except subprocess.TimeoutExpired:
            continue
        except ProcessLookupError:
            return
        time.sleep(1)


def _cfd(d: str) -> dict:
    """What airflow work the project has, and whether it still matches the setup."""
    rep = _read(os.path.join(d, "cfd", "cfd.json"))
    solved = _read(os.path.join(d, "cfd", "solved.json"))
    setup = _read(os.path.join(d, "setup.json")) or {}
    return {"report": rep is not None, "results": solved is not None,
            "report_stale": bool(rep) and rep.get("key") != cfd_key(setup),
            "results_stale": bool(solved) and solved.get("key") != cfd_key(setup, solve=True)}


def _profile() -> dict:
    return (_read(os.path.join(DATA, "profile.json"), {}) or {}).get("params", {})


def _stale(d: str, res: dict | None):
    """False, or what it takes to bring the results up to date: "fast" (seconds) or "full"."""
    if res is None:
        return False
    setup = _read(os.path.join(d, "setup.json"))
    if not setup or res.get("key") == full_key(setup, _profile()):
        return False
    return "fast" if res.get("base_key") == base_key(setup) else "full"


def _project(pid: str) -> dict:
    d = _dir(pid)
    meta = _read(os.path.join(d, "meta.json"), {})
    res = _read(os.path.join(d, "run", "results.json"))
    return {"id": pid, **meta, "status": _status(pid),
            "has_results": res is not None, "cfd": _cfd(d),
            "stale": _stale(d, res),
            "headline": None if res is None else {
                "mass_g": res["mass_g"], "modes_hz": [m["freq_hz"] for m in res["modes"][:6]]}}


def _mesh_payload(d: str) -> dict:
    z = np.load(os.path.join(d, "run", "modes.npz"))
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
    return {"nodes": b64(z["nodes"].astype(np.float32)), "tris": b64(z["tris"].astype(np.uint32)),
            "tri_body": b64(z["tri_body"].astype(np.int32)), "n_modes": int(z["shapes"].shape[0])}


def _parse_resonance_csv(data: bytes) -> dict:
    """A resonance test saved by Klipper (TEST_RESONANCES / SHAPER_CALIBRATE)."""
    from .shaper import recommend
    lines = [ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
    lines = [ln for ln in lines if not ln.startswith("#")]
    if not lines:
        raise ValueError("the file is empty")
    head = [h.strip().lower() for h in lines[0].split(",")]
    if "freq" not in head:
        raise ValueError("this does not look like a Klipper resonance CSV (no 'freq' column)")
    col = next((head.index(c) for c in ("psd_xyz", "psd_x", "psd_y", "psd_z") if c in head), None)
    if col is None:
        raise ValueError("this does not look like a Klipper resonance CSV (no 'psd_' columns)")
    fi, rows = head.index("freq"), []
    for ln in lines[1:]:
        cells = ln.split(",")
        try:
            rows.append((float(cells[fi]), float(cells[col])))
        except (ValueError, IndexError):
            continue
    if len(rows) < 10:
        raise ValueError("no usable rows in that CSV")
    freq, psd = np.array(rows).T
    # SHAPER_CALIBRATE saves its data already divided by frequency (and with a
    # column per shaper); TEST_RESONANCES saves the raw power.
    normalized = any(h.startswith(("zv", "mzv", "ei", "2hump", "3hump")) for h in head)
    weighed = psd if normalized else psd / (freq + 0.1)
    return {"freq_hz": freq.round(2).tolist(), "psd": psd.tolist(), "normalized": normalized,
            "shaper": recommend(freq, weighed)}


def _with_amplitude(measured: dict) -> dict:
    """Adds what the UI overlays on the model's curve: motion per unit shake, up to a factor."""
    from .fit import relative_amplitude
    return {ax: {**m, "amp": relative_amplitude(m)[1].tolist()} for ax, m in measured.items()}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj).encode())

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length", 0))
        if n > MAX_UPLOAD:
            raise ValueError("upload too large")
        return self.rfile.read(n)

    def _route(self, method: str):
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        try:
            if not parts or parts[0] != "api":
                return self._static(url.path)
            if parts[1:] == ["projects"]:
                if method == "GET":
                    ids = [p for p in os.listdir(DATA) if _ID.match(p)] if os.path.isdir(DATA) else []
                    out = sorted((_project(p) for p in ids), key=lambda p: -p.get("created", 0))
                    return self._json(out)
                if method == "POST":
                    name = parse_qs(url.query).get("name", ["assembly.step"])[0]
                    data = self._body()
                    if not data.lstrip().startswith(b"ISO-10303-21"):
                        return self._json({"error": "that is not a STEP file (.step / .stp)"}, 400)
                    pid = uuid.uuid4().hex[:12]
                    d = os.path.join(DATA, pid)
                    os.makedirs(d)
                    with open(os.path.join(d, "source.step"), "wb") as f:
                        f.write(data)
                    with open(os.path.join(d, "meta.json"), "w") as f:
                        json.dump({"name": os.path.basename(name), "created": time.time()}, f)
                    _start(pid, "ingest")
                    return self._json(_project(pid))
            if parts[1:] == ["profile"]:
                # what has been measured on this printer; fills the gaps in every project
                path = os.path.join(DATA, "profile.json")
                if method == "PUT":
                    body = json.loads(self._body())
                    prof = {k: float(v) for k, v in body.get("params", {}).items()
                            if k in PROFILE_PARAMS and v is not None}
                    os.makedirs(DATA, exist_ok=True)
                    with open(path, "w") as f:
                        json.dump({"params": prof, "source": str(body.get("source", ""))[:200],
                                   "saved": time.time()}, f)
                elif method == "DELETE" and os.path.exists(path):
                    os.remove(path)
                return self._json(_read(path, {}) or {})
            if len(parts) >= 3 and parts[1] == "projects":
                pid, rest = parts[2], parts[3:]
                d = _dir(pid)
                if not rest:
                    if method == "DELETE":
                        proc = JOBS.pop(pid, None)
                        if proc is not None and proc.poll() is None:
                            _stop(proc)
                        shutil.rmtree(d)
                        return self._json({"ok": True})
                    if method == "PATCH":
                        meta = _read(os.path.join(d, "meta.json"), {})
                        meta["name"] = str(json.loads(self._body())["name"])[:120]
                        with open(os.path.join(d, "meta.json"), "w") as f:
                            json.dump(meta, f)
                    return self._json(_project(pid))
                if rest == ["summary"]:
                    return self._json({"summary": _read(os.path.join(d, "summary.json")),
                                       "setup": _read(os.path.join(d, "setup.json"))})
                if rest == ["geometry"]:
                    with open(os.path.join(d, "geometry.json"), "rb") as f:
                        return self._send(200, f.read())
                if rest == ["setup"] and method == "PUT":
                    setup = json.loads(self._body())
                    if not isinstance(setup.get("roles"), dict) or not isinstance(setup.get("params"), dict):
                        return self._json({"error": "malformed setup"}, 400)
                    with open(os.path.join(d, "setup.json"), "w") as f:
                        json.dump(setup, f)
                    _start(pid, "refresh")
                    return self._json(_project(pid))
                if rest == ["run"] and method == "POST":
                    _start(pid, "run")
                    return self._json(_project(pid))
                if rest == ["results"]:
                    res = _read(os.path.join(d, "run", "results.json"))
                    if not res:
                        return self._json({"error": "no results yet"}, 404)
                    res["measured"] = _with_amplitude(_read(os.path.join(d, "measured.json"), {}))
                    res["stale"] = _stale(d, res)
                    return self._json(res)
                if rest == ["measured"] and method in ("POST", "DELETE"):
                    axis = parse_qs(url.query).get("axis", [""])[0]
                    if axis not in ("x", "y"):
                        return self._json({"error": "axis must be x or y"}, 400)
                    measured = _read(os.path.join(d, "measured.json"), {})
                    measured.pop(axis, None)
                    if method == "POST":
                        measured[axis] = _parse_resonance_csv(self._body())
                    with open(os.path.join(d, "measured.json"), "w") as f:
                        json.dump(measured, f)
                    return self._json(_with_amplitude(measured))
                if rest == ["fit"]:
                    if method == "POST":
                        _start(pid, "fit")
                        return self._json(_project(pid))
                    if method == "DELETE":
                        if os.path.exists(os.path.join(d, "fit.json")):
                            os.remove(os.path.join(d, "fit.json"))
                        return self._json({"ok": True})
                    return self._json(_read(os.path.join(d, "fit.json")))
                if rest == ["update"] and method == "POST":
                    # bring results up to date after a change that needs no new mesh
                    _start(pid, "refresh")
                    return self._json(_project(pid))
                if rest == ["cancel"] and method == "POST":
                    proc = JOBS.get(pid)
                    if proc is None or proc.poll() is not None:
                        return self._json({"error": "nothing is running for this project"}, 400)
                    _stop(proc)
                    st = _read(os.path.join(d, "status.json"), {})
                    with open(os.path.join(d, "status.json"), "w") as f:
                        json.dump({**st, "state": "error", "message": "cancelled", "error": "cancelled"}, f)
                    return self._json(_project(pid))
                if rest == ["cfd", "setup"] and method == "POST":
                    # domain, fans and outlets only: seconds, to check before solving
                    _start(pid, "cfd_setup")
                    return self._json(_project(pid))
                if rest == ["cfd", "run"] and method == "POST":
                    _start(pid, "cfd")
                    return self._json(_project(pid))
                if rest == ["cfd", "report"]:
                    rep = _read(os.path.join(d, "cfd", "cfd.json"))
                    if not rep:
                        return self._json({"error": "no airflow setup yet"}, 404)
                    rep["stale"] = _cfd(d)["report_stale"]
                    return self._json(rep)
                if rest == ["cfd", "results"]:
                    from .cfd.job import operating
                    from .cfd.setup import _no_nan
                    solved = _read(os.path.join(d, "cfd", "solved.json"))
                    rep = _read(os.path.join(d, "cfd", "cfd.json"))
                    if not solved or not rep:
                        return self._json({"error": "no airflow results yet"}, 404)
                    try:
                        # fan type and speed are applied here, so changing them needs no new solve
                        out = operating(solved, rep, _read(os.path.join(d, "setup.json")) or {})
                    except (KeyError, IndexError, ValueError, StopIteration):
                        return self._json({"error": "the airflow results no longer match the setup: run again"}, 409)
                    out["stale"] = _cfd(d)["results_stale"]
                    return self._json(_no_nan(out))
                if rest == ["cfd", "streams"]:
                    # the air's paths at the last solved flow (the operating point), CAD coordinates
                    lines = _read(os.path.join(d, "cfd", "streams.json"))
                    if not lines:
                        return self._json({"error": "no airflow paths yet: run the airflow"}, 404)
                    return self._json(lines)
                if rest == ["mesh"]:
                    return self._json(_mesh_payload(d))
                if len(rest) == 2 and rest[0] == "mode":
                    z = np.load(os.path.join(d, "run", "modes.npz"))
                    return self._send(200, z["shapes"][int(rest[1])].astype(np.float32).tobytes(),
                                      "application/octet-stream")
            self._json({"error": "not found"}, 404)
        except KeyError:
            self._json({"error": "no such project"}, 404)
        except (RuntimeError, ValueError, IndexError, OSError) as e:
            self._json({"error": str(e)}, 400)

    def _static(self, path: str):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.realpath(os.path.join(WEB, rel))
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(full):
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_PATCH(self):
        self._route("PATCH")

    def do_DELETE(self):
        self._route("DELETE")


def main():
    global DATA
    ap = argparse.ArgumentParser(description="Toolhead FEA workbench")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--data", default=DATA, help="where projects are stored")
    args = ap.parse_args()
    DATA = os.path.abspath(os.path.expanduser(args.data))
    os.makedirs(DATA, exist_ok=True)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Toolhead FEA workbench: http://{args.host}:{args.port}  (projects in {DATA})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
