"""Local web workbench. Run as: python -m tfea.server [--port 8765] [--data DIR]"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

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
    return st


def _start(pid: str, job: str) -> None:
    d = _dir(pid)
    proc = JOBS.get(pid)
    if proc is not None and proc.poll() is None:
        raise RuntimeError("a job is already running for this project")
    with open(os.path.join(d, "status.json"), "w") as f:
        json.dump({"job": job, "state": "running", "message": "starting", "elapsed_s": 0, "log": []}, f)
    log = open(os.path.join(d, "worker.log"), "a")
    JOBS[pid] = subprocess.Popen([sys.executable, "-m", "tfea.worker", job, d], stdout=log, stderr=log,
                                 cwd=os.path.dirname(os.path.dirname(__file__)))


def _project(pid: str) -> dict:
    d = _dir(pid)
    meta = _read(os.path.join(d, "meta.json"), {})
    res = _read(os.path.join(d, "run", "results.json"))
    return {"id": pid, **meta, "status": _status(pid),
            "has_results": res is not None,
            "headline": None if res is None else {
                "mass_g": res["mass_g"], "modes_hz": [m["freq_hz"] for m in res["modes"][:6]]}}


def _mesh_payload(d: str) -> dict:
    z = np.load(os.path.join(d, "run", "modes.npz"))
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()
    return {"nodes": b64(z["nodes"].astype(np.float32)), "tris": b64(z["tris"].astype(np.uint32)),
            "tri_body": b64(z["tri_body"].astype(np.int32)), "n_modes": int(z["shapes"].shape[0])}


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
            if len(parts) >= 3 and parts[1] == "projects":
                pid, rest = parts[2], parts[3:]
                d = _dir(pid)
                if not rest:
                    if method == "DELETE":
                        proc = JOBS.pop(pid, None)
                        if proc is not None and proc.poll() is None:
                            proc.kill()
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
                    return self._json(res) if res else self._json({"error": "no results yet"}, 404)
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
