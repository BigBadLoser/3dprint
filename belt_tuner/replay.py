#!/usr/bin/env python3
"""Run the belt tuner's analysis over recorded accelerometer data.

  replay.py RUN_DIR [--belts "A,B"] [--gap 3]
      RUN_DIR is a tools/kdata.py recording with an accelerometer stream:
          python3 tools/kdata.py record ~/belts/run1 \\
              --stream beacon/dump_accel --duration 60
      Leave the first seconds quiet. Taps are not told apart from plucks
      here, so the tap step is skipped; a pause longer than --gap seconds
      moves on to the next belt.

  replay.py pluck-YYYYmmdd-HHMMSS.npz
      Clips the plugin saved (save_path in [belt_tuner]): each pluck is
      judged again with the noise and tap spectra of that session.

Use it to see what the judge makes of a real recording, and to try other
settings: --set skip=0.12 --set min_ring=0.03 ...
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import belt_dsp     # noqa: E402


def load_kdata(run):
    meta = json.load(open(os.path.join(run, "meta.json")))
    for spec, s in meta["streams"].items():
        if "accel" in spec or "adxl" in spec or "lis2dw" in spec:
            path = os.path.join(run, s["file"])
            break
    else:
        sys.exit("%s: no accelerometer stream recorded" % run)
    rows = []
    with open(path) as f:
        for line in f:
            prm = json.loads(line).get("params")
            if isinstance(prm, dict):           # Klipper chips: {"data": [...]}
                prm = prm.get("data")
            if not isinstance(prm, list):
                continue
            for r in prm:
                if isinstance(r, dict):         # Beacon batches
                    rows.extend(r.get("data", []))
                elif isinstance(r, (list, tuple)) and len(r) >= 4 and r[1] is not None:
                    rows.append(r[:4])
    if len(rows) < 1000:
        sys.exit("%s: only %d accelerometer samples" % (run, len(rows)))
    a = np.array(rows, dtype=float)
    return a[np.argsort(a[:, 0])]


def describe(r):
    if r["f"] is None:
        return "nothing found (%s)" % r["note"]
    peaks = ", ".join("%.0f" % p["f"] for p in r["peaks"][:4])
    return "%7.2f Hz  snr %6.0f  clarity %.2f  ring %.2fs  %-8s peaks %s%s" % (
        r["f"], r["snr"], r["clarity"], r["ring"],
        "ok" if r["ok"] else "REJECTED", peaks,
        "" if r["ok"] else "   <- " + r["note"])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("source")
    ap.add_argument("--belts", default="A,B")
    ap.add_argument("--gap", type=float, default=3.0)
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    a = ap.parse_args()
    cfg = {"belts": [b.strip() for b in a.belts.split(",")]}
    for kv in a.set:
        k, v = kv.split("=", 1)
        if k == "band":
            cfg[k] = tuple(float(x) for x in v.split(","))
        elif k in belt_dsp.DEFAULTS:
            cfg[k] = type(belt_dsp.DEFAULTS[k])(v)
        else:
            sys.exit("unknown setting %s (have: %s)" % (k, ", ".join(belt_dsp.DEFAULTS)))
    s = belt_dsp.Session(cfg)

    if a.source.endswith(".npz"):
        d = np.load(a.source)
        s.rate = float(d["rate"])
        s._lock()
        s.Pn = d["Pn"] if "Pn" in d else None
        s.Hn = d["Hn"] if "Hn" in d else None
        if s.Pn is not None:
            s.floor = s._floor(s._freqs(), s.Pn)
            s.hum = s._lines(s._freqs(), s.Pn / s.floor)
        pre = int(0.1 * s.rate) + int(s.cfg["skip"] * s.rate)
        for i, phase in enumerate(d["phases"]):
            if str(phase) != "tune":
                continue
            clip = d["clip%03d" % i].astype(float)
            print("clip %3d  %s" % (i, describe(s.analyze(clip[pre:pre + s.win]))))
        return

    data = load_kdata(a.source)
    s.start()
    belts = list(cfg["belts"])
    last_t, seen = None, 0
    for i in range(0, len(data), 256):
        chunk = data[i:i + 256]
        s.feed(chunk[:, 0], chunk[:, 1:4])
        if s.phase == "tap":
            s.command("phase", {"phase": "tune"})
            print("standstill learned after %.1f s; steady lines: %s"
                  % (chunk[-1, 0] - data[0, 0], s.hum or "none"))
        if s.event_id != seen:
            seen = s.event_id
            t = chunk[-1, 0]
            if last_t is not None and t - last_t > a.gap and s.plucks[s.belt]:
                nxt = belts.index(s.belt) + 1
                if nxt < len(belts):
                    # the pluck that ended the pause belongs to the next belt
                    moved = s.plucks[s.belt].pop() if s.last["ok"] else None
                    s.command("select", {"belt": belts[nxt]})
                    if moved:
                        s.plucks[s.belt].append(moved)
            last_t = t
            print("t=%7.2f  %-6s %s" % (t - data[0, 0], s.belt, describe(s.last)))
    if s.Pn is None:
        sys.exit("never found %.0f quiet seconds to learn the standstill hum"
                 % s.cfg["noise_time"])
    print()
    for b in belts:
        r = s.belt_summary(b)
        if r["hz"] is None:
            print("%-6s no accepted plucks" % b)
        else:
            print("%-6s %.1f Hz  +-%.1f  (%d plucks)" % (b, r["hz"], r["spread"] or 0, r["n"]))


if __name__ == "__main__":
    main()
