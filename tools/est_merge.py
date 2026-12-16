#!/usr/bin/env python3
"""est_merge.py BASE.jsonl [LABEL=EXTRA.jsonl ...]: totals of a pchcli.py --kbuild-rule
estimate, and what they become when the rows of EXTRA runs (the same files, measured
again under a changed rule) replace the base rows. Each EXTRA is applied alone and then
all together. Per line: files that take the prelude, and compile CPU of ALL files with
failed attempts paid for (a file that is turned away, or whose attempt fails, costs its
normal compile; a failed attempt is paid on top), with a 95% bootstrap range."""
import json
import random
import sys


def load(path):
    return {r["out"]: r for r in (json.loads(line) for line in open(path))}


def cpu(v):
    return v["user"] + v["sys"]


def total(rows):
    pairs = []
    took = 0
    for r in rows.values():
        if r["create"]["rc"] != 0 or r["base"]["rc"] != 0:
            continue
        b = cpu(r["base"])
        if r.get("inelig") or "pch" not in r:
            pairs.append((b, b))
        elif r["pch"]["rc"] == 0:
            pairs.append((b, cpu(r["pch"])))
            took += 1
        else:
            pairs.append((b, b + cpu(r["pch"])))
    rnd = random.Random(1)
    vals = []
    for _ in range(2000):
        s = [pairs[rnd.randrange(len(pairs))] for _ in pairs]
        vals.append(sum(y for _, y in s) / sum(x for x, _ in s) - 1)
    vals.sort()
    return len(pairs), took, sum(y for _, y in pairs) / sum(x for x, _ in pairs) - 1, vals[50], vals[1949]


base = load(sys.argv[1])
extras = [(a.split("=", 1)[0], load(a.split("=", 1)[1])) for a in sys.argv[2:]]


def show(label, rows):
    n, took, d, lo, hi = total(rows)
    print(f"{label:34} {took:5} of {n} files take the prelude ({took / n:.1%}); compile CPU of all files {d:+.1%} (95% range {lo:+.1%} to {hi:+.1%})")


show("as the rule is", base)
merged = dict(base)
for label, extra in extras:
    rows = dict(base)
    used = {k: v for k, v in extra.items() if k in base and not v.get("inelig")}
    rows.update(used)
    merged.update(used)
    show(f"with {label} ({len(used)} files)", rows)
if len(extras) > 1:
    show("with all of them", merged)
