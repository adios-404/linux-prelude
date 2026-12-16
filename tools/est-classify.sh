#!/bin/bash
# est-classify.sh RES.jsonl LOGDIR HELPER SRC OUT.txt [JOBS]: every object of a GCC
# estimate (pchcli.py --kbuild-rule --helper) that compiled with the prelude and is
# neither byte-identical nor "equiv" is compiled three ways again (normal, prelude as
# text, precompiled) and judged by its assembly (classify.py). One line per object in
# OUT.txt, then the counts. Run through kfh-run.
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
cd "$HOME/kfh"
res=$1; log=$2; helper=$3; src=$(readlink -f "$4"); out=$5; jobs=${6:-5}
# KFH_CLASSIFY_MAX=N: judge only the first N objects of a seeded shuffle (a sample)
# KFH_PRELUDE: the header list the estimate was made with, if not the branch's ten
P=${KFH_PRELUDE:-linux/kernel.h,linux/sched.h,linux/slab.h,linux/module.h,linux/fs.h,linux/mm.h,linux/device.h,linux/sched/signal.h,linux/interrupt.h,linux/uaccess.h}
python3 - "$res" "$out.list" <<'EOP'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1])]
todo = [r["out"] for r in rows if not r.get("inelig") and "pch" in r and r["pch"]["rc"] == 0 and r["base"]["rc"] == 0
        and r["pch"]["sha"] != r["base"]["sha"] and not r["pch"].get("strict")]
import os, random
n = int(os.environ.get("KFH_CLASSIFY_MAX", "0"))
if n and len(todo) > n:
    random.Random(20261213).shuffle(todo)
    print(f"est-classify: a sample of {n} of the {len(todo)} objects that are neither byte-identical nor equiv")
    todo = todo[:n]
open(sys.argv[2], "w").write("\n".join(todo) + "\n")
print(f"est-classify: {len(todo)} objects to judge by their assembly")
EOP
xargs -a "$out.list" -P "$jobs" -n 4 python3 "$here/classify.py" --logdir "$log" --prelude "$P" --helper "$helper" \
	--src-map "$HOME/kfh/linux/=$src/" >"$out" 2>"$out.err" || echo "est-classify: a classify.py run FAILED (see $out.err)"
python3 - "$out" "$out.list" <<'EOP'
import collections, re, sys
c, t = collections.Counter(), collections.Counter()
bad = []
want = {x for x in open(sys.argv[2]).read().split() if x}
got = {line.split(":")[0] for line in open(sys.argv[1]) if ":" in line}
if want - got:
    # a crashed run drops its objects: they must not vanish from the count
    print(f"est-classify: {len(want - got)} of {len(want)} objects have NO verdict:", " ".join(sorted(want - got)[:8]))
for line in open(sys.argv[1]):
    m = re.match(r"(\S+): normal/precompiled: (.*?); normal/text: (.*?); text/precompiled: (.*)$", line.strip())
    if not m:
        c["no verdict"] += 1
        bad.append(line.strip()[:200])
        continue
    v = m.group(2).split(" (")[0]
    c[v] += 1
    t[m.group(4).split(" (")[0]] += 1
    if v not in ("reorder", "equiv", "same", "nodebug", "loose", "reorder-nodebug", "reorder-strlen", "reorder-strlen-nodebug", "reorder-str", "reorder-str-strlen",
                 "reorder-pad", "reorder-pad-nodebug", "reorder-strlen-pad", "reorder-strlen-pad-nodebug"):
        bad.append(line.strip()[:260])
print("normal against precompiled:", dict(c))
print("text prelude against precompiled:", dict(t))
for x in bad:
    print("   ", x)
EOP
