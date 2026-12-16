#!/usr/bin/env python3
"""decide_sum.py RES.jsonl: summary of a "pchcli.py --kbuild-rule --helper ... --decide-only"
run: for how many recorded compiles the build's rule says yes, and why not for the rest."""
import collections
import json
import re
import sys

rows = [json.loads(line) for line in open(sys.argv[1])]
bad = [r for r in rows if r["create"]["rc"] != 0]
yes = [r for r in rows if not r.get("inelig") and r["create"]["rc"] == 0]
print(f"{len(rows)} recorded compiles; the rule says yes for {len(yes)} ({len(yes) / max(len(rows), 1):.1%}); precompiling failed for {len(bad)}")
why = collections.Counter()
detail = collections.Counter()
for r in rows:
    w = r.get("inelig")
    if not w:
        continue
    kind = "flags" if w.startswith("flags") else w.split(":")[0] + (": " + re.sub(r"^(\S+ \S+).*", r"\1", w.split(": ", 1)[1]) if w.startswith("helper: ") and ": " in w else "")
    why[kind] += 1
    detail[w[:110]] += 1
for k, n in why.most_common(12):
    print(f"  no x{n}: {k}")
print("most frequent reasons in full:")
for k, n in detail.most_common(int(sys.argv[2]) if len(sys.argv) > 2 else 15):
    print(f"    x{n} {k}")
