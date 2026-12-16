#!/usr/bin/env python3
"""replay.py: re-run recorded kernel compile commands in three modes and time each.

For every recorded C compile (see ccwrap) this runs, one after the other in the same worker:
  E  preprocess only (-E)            -> CPU time, and how much text the compiler is fed
  S  parse + type-check (-fsyntax-only) -> the "front end" cost, no code generated
  C  the full compile (-c)           -> what the real build pays
and writes one JSON line per file. From these: C - S is code generation, S is the cost of
reading and understanding the text, and the E output says how much of that text came from
headers and how much from the .c file itself.

Why the three modes run back to back per file: machine load and CPU heat then hit all three
alike, so their ratios stay honest even on a shared machine.
Why CPU time (user+sys of the compiler and its children) and not wall time: wall time on a
shared, throttling machine is noise; CPU time is what a faster machine would divide by cores.

Resumable: files already in the output are skipped.
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

LINEMARK = re.compile(rb'^# (\d+) "((?:[^"\\]|\\.)*)"')


def load_cmds(logdir):
    """One entry per distinct output file; the newest record wins."""
    by_out = {}
    for name in os.listdir(logdir):
        if not name.endswith(".cmd"):
            continue
        path = os.path.join(logdir, name)
        with open(path, "rb") as f:
            parts = f.read().split(b"\0")
        if parts and parts[-1] == b"":
            parts.pop()
        parts = [p.decode("utf-8", "surrogateescape") for p in parts]
        cwd, argv = parts[0], parts[1:]
        out = argv[argv.index("-o") + 1]
        src = argv[-1]
        key = os.path.normpath(os.path.join(cwd, out))
        mtime = os.path.getmtime(path)
        if key not in by_out or by_out[key]["mtime"] < mtime:
            by_out[key] = {"cwd": cwd, "argv": argv, "out": out, "src": src, "mtime": mtime}
    return [by_out[k] for k in sorted(by_out)]


def variant(argv, mode, tmpbase, extra):
    """The recorded command, changed for one mode. Outputs go to tmpbase.*"""
    res = []
    skip = False
    for a in argv[:-1]:
        if skip:
            skip = False
            continue
        if a == "-o":
            skip = True
            continue
        if a.startswith("-Wp,-MMD,"):
            # Why kept: writing the dependency file is part of every real compile.
            res.append("-Wp,-MMD," + tmpbase + ".d")
            continue
        if a == "-c":
            if mode == "E":
                res.append("-E")
            elif mode == "S":
                res.append("-fsyntax-only")
            else:
                res.append("-c")
            continue
        res.append(a)
    res.extend(extra)
    if mode == "E":
        res += ["-o", tmpbase + ".i"]
    elif mode in ("C", "T", "R"):
        res += ["-o", tmpbase + ".o"]
    if mode == "T":
        res += ["-ftime-trace=" + tmpbase + ".json", "-ftime-trace-granularity=" + str(TRACE_GRANULARITY_US)]
    elif mode == "R":
        res.append("-ftime-report")
    res.append(argv[-1])
    return res


def run_timed(argv, cwd, keep_err=False):
    t0 = time.monotonic()
    p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err = p.stderr.read()
    _, status, ru = os.wait4(p.pid, 0)
    p.returncode = os.waitstatus_to_exitcode(status)
    wall = time.monotonic() - t0
    return {
        "rc": p.returncode,
        "user": ru.ru_utime,
        "sys": ru.ru_stime,
        "wall": wall,
        "rss_kb": ru.ru_maxrss,
        "err": err.decode("utf-8", "replace") if keep_err else (err[-400:].decode("utf-8", "replace") if p.returncode else ""),
    }


TEXT_TOTALS = {}
TEXT_LOCK = threading.Lock()


def text_stats(ipath, src):
    """Count the preprocessed text: non-blank lines and bytes, split into the .c file
    itself and everything it included, plus how many distinct files were read.
    Also adds each file's own lines to TEXT_TOTALS (per header: how many compiles read
    it, and how many lines and bytes of its own text they were fed in total)."""
    main = os.path.normpath(src)
    per = {}
    cur = None
    with open(ipath, "rb") as f:
        for line in f:
            if line.startswith(b"# "):
                m = LINEMARK.match(line)
                if m:
                    name = m.group(2)
                    if name.startswith(b"<"):
                        cur = None
                    else:
                        name = os.path.normpath(name.decode("utf-8", "replace"))
                        cur = per.get(name)
                        if cur is None:
                            cur = per[name] = [0, 0]
                    continue
            if cur is None or not line.strip():
                continue
            cur[0] += 1
            cur[1] += len(line)
    own = per.pop(main, [0, 0])
    with TEXT_LOCK:
        for name, v in per.items():
            d = TEXT_TOTALS.setdefault(name, [0, 0, 0])
            d[0] += 1
            d[1] += v[0]
            d[2] += v[1]
    return {
        "lines_main": own[0],
        "lines_hdr": sum(v[0] for v in per.values()),
        "bytes_main": own[1],
        "bytes_hdr": sum(v[1] for v in per.values()),
        "files": len(per),
    }


# Clang drops trace events shorter than this many microseconds. Set by --trace-granularity.
TRACE_GRANULARITY_US = 500
TRACE_TOTALS = {}
TRACE_LOCK = threading.Lock()


def trace_stats(jpath):
    """Read one Clang -ftime-trace file. Returns the compile's own split (header time,
    front end, back end, total; microseconds) and per-header inclusive/exclusive times.
    "Source" events are nested like the includes; a header's exclusive time is its own
    event minus the events of what it includes."""
    with open(jpath) as f:
        ev = json.load(f)["traceEvents"]
    tot = {}
    src = []
    for e in ev:
        if e.get("ph") != "X":
            continue
        name = e["name"]
        if name.startswith("Total "):
            tot[name[6:]] = e["dur"]
        elif name == "Source":
            src.append((e["ts"], e["dur"], e["args"]["detail"]))
    src.sort(key=lambda t: (t[0], -t[1]))
    stack = []  # [end, name, dur, children_dur]
    per = {}
    top = 0

    def close(item):
        d = per.setdefault(item[1], [0, 0, 0])
        d[0] += item[2]
        d[1] += item[2] - item[3]
        d[2] += 1

    for ts, dur, name in src:
        while stack and stack[-1][0] <= ts:
            close(stack.pop())
        if stack:
            stack[-1][3] += dur
        else:
            top += dur
        stack.append([ts + dur, os.path.normpath(name), dur, 0])
    while stack:
        close(stack.pop())
    return {
        "hdr_us": top,
        "frontend_us": tot.get("Frontend", 0),
        "backend_us": tot.get("Backend", 0),
        "total_us": tot.get("ExecuteCompiler", 0),
        "n_source_events": len(src),
    }, per


def report_stats(err):
    """Pick the lines out of GCC's -ftime-report. GCC 15 prints wall seconds only
    (columns: wall, GGC memory), so these are wall times inside the compiler."""
    out = {}
    for line in err.splitlines():
        m = re.match(r"\s*([A-Za-z][A-Za-z .]*?)\s*:\s*([0-9.]+)\s", line)
        if m:
            out[m.group(1).strip()] = float(m.group(2))
    return out


def do_one(entry, modes, tmpdir, extra):
    tmpbase = os.path.join(tmpdir, hashlib.sha1(entry["out"].encode()).hexdigest()[:16])
    rec = {"out": entry["out"], "src": entry["src"]}
    for mode in modes:
        r = run_timed(variant(entry["argv"], mode, tmpbase, extra), entry["cwd"], keep_err=(mode == "R"))
        if mode == "T" and r["rc"] == 0:
            st, per = trace_stats(tmpbase + ".json")
            r.update(st)
            with TRACE_LOCK:
                for name, v in per.items():
                    d = TRACE_TOTALS.setdefault(name, [0, 0, 0])
                    d[0] += v[0]
                    d[1] += v[1]
                    d[2] += v[2]
        if mode == "R":
            r["phases"] = report_stats(r["err"])
            r["err"] = "" if r["rc"] == 0 else r["err"][-400:]
        if mode == "E" and r["rc"] == 0:
            r.update(text_stats(tmpbase + ".i", entry["src"]))
        if mode == "C" and r["rc"] == 0:
            r["obj_bytes"] = os.path.getsize(tmpbase + ".o")
        rec[mode] = r
    for ext in (".i", ".o", ".d", ".json"):
        try:
            os.unlink(tmpbase + ext)
        except FileNotFoundError:
            pass
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--sample", type=int, default=0, help="random sample size (0 = all)")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--modes", default="E,S,C")
    ap.add_argument("--extra", default="", help="extra compiler flags, space separated")
    ap.add_argument("--only", default="", help="regex on the output path")
    ap.add_argument("--hash-sample", type=float, default=0, help="keep this fraction of files, chosen by a hash of the path")
    ap.add_argument("--trace-out", default="", help="mode T: write per-header totals here")
    ap.add_argument("--text-out", default="", help="mode E: write per-header text totals here")
    ap.add_argument("--trace-granularity", type=int, default=500, help="mode T: microseconds")
    args = ap.parse_args()

    global TRACE_GRANULARITY_US
    TRACE_GRANULARITY_US = args.trace_granularity
    entries = load_cmds(args.logdir)
    total = len(entries)
    if args.only:
        rx = re.compile(args.only)
        entries = [e for e in entries if rx.search(e["out"])]
    if args.hash_sample:
        # Why by hash of the path: two different kernel trees then get the same files
        # picked (wherever both have the file), so they can be compared file by file.
        cut = int(args.hash_sample * 2**32)
        entries = [e for e in entries if int(hashlib.sha1(e["out"].encode()).hexdigest()[:8], 16) < cut]
    if args.sample and args.sample < len(entries):
        # Why sorted first and a fixed seed: the same sample comes out on every run and
        # on every machine, so the numbers can be reproduced.
        entries = random.Random(args.seed).sample(entries, args.sample)
    done = set()
    if os.path.exists(args.out):
        with open(args.out) as f:
            for line in f:
                try:
                    done.add(json.loads(line)["out"])
                except (ValueError, KeyError):
                    pass
    todo = [e for e in entries if e["out"] not in done]
    print(f"replay: {total} recorded, {len(entries)} selected, {len(done)} already done, {len(todo)} to run", flush=True)
    modes = args.modes.split(",")
    extra = args.extra.split()
    tmpdir = tempfile.mkdtemp(prefix="kfh-replay-", dir=os.environ.get("KFH_TMP"))
    lock = threading.Lock()
    n = 0
    t0 = time.monotonic()
    try:
        with open(args.out, "a") as out, ThreadPoolExecutor(args.jobs) as pool:
            for rec in pool.map(lambda e: do_one(e, modes, tmpdir, extra), todo):
                with lock:
                    out.write(json.dumps(rec) + "\n")
                    out.flush()
                    n += 1
                    if n % 200 == 0:
                        print(f"replay: {n}/{len(todo)} in {time.monotonic() - t0:.0f}s", flush=True)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if args.text_out:
        with open(args.text_out, "w") as f:
            json.dump({"files": n, "headers": TEXT_TOTALS}, f)
    if args.trace_out:
        with open(args.trace_out, "w") as f:
            json.dump({"files": n, "headers": TRACE_TOTALS}, f)
    print(f"replay: finished {n} in {time.monotonic() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
