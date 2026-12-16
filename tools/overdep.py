#!/usr/bin/env python3
"""overdep.py BASE_OUT PRE_OUT: what the prelude costs in rebuilds after a header change.

An object that takes the prelude depends on every header the prelude read, also on those
its source never included. So touching such a header recompiles every prelude object,
where a normal build recompiles only the objects that really include it.

For every header the prelude read (from PRE_OUT's .prelude-kernel.pch.cmd, or
.prelude-kernel.h.gch.cmd for GCC), this counts
which share of the prelude-taking objects already depend on it in the normal build
(BASE_OUT's .cmd files). 100% means the prelude adds no rebuilds for that header.
"""
import os
import re
import sys

base, pre = sys.argv[1], sys.argv[2]
DEP = re.compile(r"^\s+(?:\$\(wildcard )?([^\s\\)]+)\)?\s*\\?$")


def deps_of(cmd_path, root):
    out = set()
    try:
        with open(cmd_path, errors="replace") as f:
            for line in f:
                if line.startswith(("savedcmd_", "source_", "deps_")) or not line.strip():
                    continue
                m = DEP.match(line)
                if m and "include/config/" not in m.group(1):
                    out.add(os.path.normpath(os.path.join(root, m.group(1))))
    except OSError:
        pass
    return out


def norm(paths):
    """Generated headers live in each tree's own directory: compare them by tail."""
    res = set()
    for p in paths:
        for root in (os.path.abspath(base), os.path.abspath(pre)):
            if p.startswith(root + "/"):
                p = "OBJ/" + p[len(root) + 1:]
        res.add(p)
    return res


# Clang: prelude-kernel.pch; GCC: prelude-kernel.h.gch
closure = set()
for cmd_name in (".prelude-kernel.pch.cmd", ".prelude-kernel.h.gch.cmd"):
    closure |= norm(deps_of(os.path.join(pre, "include/generated", cmd_name), os.path.abspath(pre)))
if not closure:
    sys.exit("overdep: no dependency list of the prelude found in " + pre)
closure = {h for h in closure if h.endswith(".h")}
objs = []
for root, _, files in os.walk(pre):
    for name in files:
        if name.startswith(".") and name.endswith(".o.cmd"):
            p = os.path.join(root, name)
            with open(p, errors="replace") as f:
                text = f.read()
            if "include/linux/prelude.h" in text:
                objs.append(os.path.relpath(p, pre))
count = dict.fromkeys(closure, 0)
have = 0
per_obj = []
for rel in objs:
    d = norm(deps_of(os.path.join(base, rel), os.path.abspath(base)))
    if not d:
        continue
    have += 1
    hit = d & closure
    per_obj.append(len(hit) / len(closure))
    for h in hit:
        count[h] += 1
share = {h: n / have for h, n in count.items()}
vals = sorted(share.values())
print(f"{len(closure)} headers in the prelude; {have} objects take it")
print(f"an average prelude object already depends on {sum(per_obj) / len(per_obj):.1%} of them in a normal build")
print(f"touching one of these headers at random recompiles {sum(vals) / len(vals):.1%} of the prelude objects in a normal build, 100% with the prelude")
for lim in (0.99, 0.9, 0.5, 0.1):
    print(f"  headers that fewer than {lim:.0%} of these objects include today: {sum(1 for v in vals if v < lim)}")
print("least shared:")
for h, v in sorted(share.items(), key=lambda kv: kv[1])[:15]:
    print(f"  {v:6.1%}  {h}")
