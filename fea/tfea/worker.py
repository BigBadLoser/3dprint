"""Background jobs for one project directory. Run as: python -m tfea.worker <ingest|refresh|run|fit|cfd_setup|cfd> <dir>

Jobs run in their own process so a crash in the CAD kernel or mesher cannot
take the server down. Progress is reported through <dir>/status.json.
"""
from __future__ import annotations

import base64
import json
import os
import signal
import sys
import time
import traceback

import numpy as np


def _write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


class Status:
    """Progress of a job, written to status.json. Each log line carries the second it was written at."""

    def __init__(self, d: str, job: str):
        self.path = os.path.join(d, "status.json")
        self.job = job
        self.t0 = time.time()
        self.log: list[str] = []
        self.tool_log: str | None = None
        self._tick = False          # the last line is a counter that the next count replaces
        self._last = 0.0

    def __call__(self, message: str, state: str = "running", error: str | None = None, tick: bool = False):
        now = time.time()
        if tick:
            # counters (part 37 of 800) come fast: one line, rewritten at most four times a second
            if self._tick and now - self._last < 0.25:
                return
            if self._tick and self.log:
                self.log.pop()
        self._tick, self._last = tick, now
        self.log.append(f"{now - self.t0:6.1f} s  {message}")
        _write_json(self.path, {"job": self.job, "state": state, "message": message, "error": error,
                                "elapsed_s": round(now - self.t0, 1), "started": self.t0, "updated": now,
                                "log": self.log[-200:], "tool_log": self.tool_log})

    def tick(self, message: str):
        self(message, tick=True)

    def watch(self, path: str | None):
        """The file the program now running (mesher, solver) writes its output to: the UI shows its end."""
        self.tool_log = path


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def _geometry(parts) -> dict:
    return {"parts": [{"id": p.id, "v": _b64(p.verts.astype(np.float32)),
                       "t": _b64(p.tris.astype(np.uint32))} for p in parts]}


def _read_json(path: str, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _profile(d: str) -> dict:
    """Values measured on this printer, shared by every project."""
    return (_read_json(os.path.join(os.path.dirname(d), "profile.json"), {}) or {}).get("params", {})


def _cache(d: str) -> str:
    return os.path.join(os.path.dirname(d), "_meshcache")


def _refresh(d: str, parts, status) -> None:
    from .params import base_key
    from .pipeline import detect_features, resolve, summarize_setup
    setup = _read_json(os.path.join(d, "setup.json"))
    status("detecting screws, rail and nozzle")
    feats = detect_features(parts, setup)
    status("summarising the setup")
    _write_json(os.path.join(d, "summary.json"), summarize_setup(parts, setup, feats, _profile(d)))
    # if only the supports or the damping changed, the results can follow at once
    run = os.path.join(d, "run")
    base = _read_json(os.path.join(run, "base.json"))
    if base and base.get("key") == base_key(setup) and feats["frame"] is not None:
        resolve(parts, setup, run, _cache(d), status, _profile(d), feats)


def main(job: str, d: str) -> None:
    status = Status(d, job)
    # cancelling sends SIGTERM: unwind, so a running solver is stopped with us
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))
    try:
        status("starting: loading the CAD kernel")
        from .cad import load_parts, load_step, save_parts
        from .pipeline import analyze, auto_setup
        cache = os.path.join(d, "parts")
        if job == "ingest":
            src = os.path.join(d, "source.step")
            status(f"reading STEP file ({os.path.getsize(src) / 1e6:.1f} MB)")
            parts = load_step(src, status)
            if not parts:
                raise ValueError("the STEP file contains no solid parts")
            status(f"saving {len(parts)} parts")
            save_parts(parts, cache)
            status("preparing the 3-D view")
            _write_json(os.path.join(d, "geometry.json"), _geometry(parts))
            status(f"classifying {len(parts)} parts")
            _write_json(os.path.join(d, "setup.json"), auto_setup(parts, status))
            _refresh(d, parts, status)
        elif job == "refresh":
            status("loading geometry")
            _refresh(d, load_parts(cache), status)
        elif job == "run":
            status("loading geometry")
            parts = load_parts(cache)
            setup = _read_json(os.path.join(d, "setup.json"))
            analyze(parts, setup, os.path.join(d, "run"), cache_dir=_cache(d), progress=status,
                    profile=_profile(d))
        elif job in ("cfd_setup", "cfd"):
            from .cfd import job as cfd
            from .pipeline import _roles
            status("loading geometry")
            parts = load_parts(cache)
            setup = _read_json(os.path.join(d, "setup.json"))
            summary = _read_json(os.path.join(d, "summary.json"))
            if not setup or not summary:
                raise ValueError("the assembly has not been read yet")
            run = cfd.write_setup if job == "cfd_setup" else cfd.solve
            run(d, parts, _roles(setup), setup, summary["nozzle"], status)
        elif job == "fit":
            from .fit import fit
            from .pipeline import Rig
            status("loading geometry")
            parts = load_parts(cache)
            setup = _read_json(os.path.join(d, "setup.json"))
            measured = _read_json(os.path.join(d, "measured.json"), {})
            if not measured:
                raise ValueError("add a measured resonance CSV first")
            rig = Rig(parts, setup, os.path.join(d, "run"), _cache(d), status, _profile(d))
            out = fit(rig, measured, status)
            out["key"] = rig.meta["key"]
            _write_json(os.path.join(d, "fit.json"), out)
        else:
            raise ValueError(f"unknown job {job}")
        status("done", state="done")
    except Exception as e:   # report everything to the UI
        traceback.print_exc()
        status(str(e), state="error", error=str(e))
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
