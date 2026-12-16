#!/usr/bin/env python3
"""est_differ.py RES.jsonl LOGDIR HELPER SRC [--clang]: the objects of a pchcli.py
--kbuild-rule --helper estimate that compiled with the prelude but are neither
byte-identical nor "equiv" are compiled both ways once more, kept, and judged with the
other object-level checks of elfcmp.py (symorder, loose). What is left needs the
assembly (classify.py for GCC) and is listed. Why a second pass: the estimate run keeps
no objects, and its summary only knows same / equiv / differ."""
import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from elfcmp import loose_equal, strict_equiv, symbol_order_only, undefined_diff  # noqa: E402

res, logdir, helper, src = sys.argv[1:5]
clang = "--clang" in sys.argv[5:]
# KFH_PRELUDE: the header list the estimate was made with, if not the branch's ten
P = os.environ.get("KFH_PRELUDE") or "linux/kernel.h,linux/sched.h,linux/slab.h,linux/module.h,linux/fs.h,linux/mm.h,linux/device.h,linux/sched/signal.h,linux/interrupt.h,linux/uaccess.h"
rows = [json.loads(line) for line in open(res)]
todo = [r["out"] for r in rows if not r.get("inelig") and "pch" in r and r["pch"]["rc"] == 0 and r["base"]["rc"] == 0
        and r["pch"]["sha"] != r["base"]["sha"] and not r["pch"].get("strict")]
print(f"{len(rows)} files in the estimate; {len(todo)} compiled with the prelude and are neither byte-identical nor equiv")
if not todo:
    sys.exit(0)
work = tempfile.mkdtemp(prefix="kfh-estdiffer-", dir=os.environ.get("KFH_TMP"))
try:
    with open(work + "/list", "w") as f:
        f.write("\n".join(todo) + "\n")
    cmd = [sys.executable, os.path.join(here, "pchcli.py"), "--logdir", logdir, "--out", work + "/r.jsonl", "--prelude", P,
           "--kbuild-rule", "--helper", helper, "--src-map", os.path.expanduser("~/kfh/linux/") + "=" + os.path.realpath(src) + "/",
           "--only-file", work + "/list", "--keep-objs", work + "/objs", "--jobs", "4"] + (["--clang"] if clang else [])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    c = collections.Counter()
    rest = []
    for out in todo:
        d = os.path.join(work, "objs", out.replace("/", "__"))
        a, b = d + "/base.o", d + "/pch.o"
        if not (os.path.exists(a) and os.path.exists(b)):
            c["did not compile again"] += 1
            rest.append((out, "no objects"))
        elif strict_equiv(a, b)[0]:
            c["equiv"] += 1
        elif symbol_order_only(a, b)[0]:
            c["symorder"] += 1
        elif loose_equal(a, b)[0]:
            c["loose"] += 1
            extra = undefined_diff(a, b)
            if extra and (extra[0] or extra[1]):
                c["... of them with undefined symbols only one has"] += 1
                rest.append((out, "loose, undefined symbols only one has: " + " ".join(extra[0] + extra[1])[:200]))
        else:
            c["needs the assembly"] += 1
            rest.append((out, strict_equiv(a, b)[1] + " / " + loose_equal(a, b)[1]))
    print("judged again:", dict(c))
    for out, why in rest:
        print("   ", out, "|", why)
finally:
    shutil.rmtree(work, ignore_errors=True)
