#!/bin/bash
# est-any.sh CC LOGDIR SRC HELPER TAG [N]: the estimate of the earlier two-step scripts for
# ANY recorded command list (out/X.cmds made by enum.sh), under the rule of the ten-commit
# branch:
#   1. the rule's yes/no for every recorded compile (nothing compiled but the prelude);
#   2. N sampled files compiled both ways back to back;
#   3. the sampled files that were turned away only because their directory builds with
#      -DDEBUG, measured again with a prelude that is built with -DDEBUG too (the second
#      pair of preludes of the branch, D42), and the totals with those put in.
# CC is clang or gcc (a cross compiler is whatever the recorded commands name). SRC must
# be a tree with the maple tree header change (D43), e.g. ~/kfh/linux-est2, so that the
# pr_fmt shortcut is judged as on the branch. Results: res/TAG-decide.*, res/TAG.*,
# res/TAG-debug.*, res/TAG-merge.txt. Run through kfh-run.
# Why paired timing: load on this machine changes CPU time by tens of percent; back-to-back
# pairs of the same file are what stays comparable.
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
cd "$HOME/kfh"
cc=$1; log=$2; src=$(readlink -f "$3"); helper=$4; tag=$5; n=${6:-1200}
# KFH_PRELUDE: the prelude's header list, if not the ten of the first branches
P=${KFH_PRELUDE:-linux/kernel.h,linux/sched.h,linux/slab.h,linux/module.h,linux/fs.h,linux/mm.h,linux/device.h,linux/sched/signal.h,linux/interrupt.h,linux/uaccess.h}
flag=; [ "$cc" = clang ] && flag=--clang
[ -d "$log" ] || { echo "est-any: no command list $log"; exit 1; }
echo "est-any: $tag ($cc, $log, $(find "$log" -name '*.cmd' | wc -l) recorded compiles) starts $(TZ=${KFH_TZ:-UTC} date '+%H:%M %Z')"
rm -f "res/$tag-decide.jsonl" "res/$tag.jsonl" "res/$tag-debug.jsonl"
# shellcheck disable=SC2086
python3 "$here/pchcli.py" --logdir "$log" --out "res/$tag-decide.jsonl" --prelude $P $flag --kbuild-rule --helper "$helper" \
	--src-map "$HOME/kfh/linux/=$src/" --decide-only --jobs 6 >"res/$tag-decide.log" 2>&1 || { echo "est-any: decide FAILED"; tail -5 "res/$tag-decide.log"; exit 1; }
python3 "$here/decide_sum.py" "res/$tag-decide.jsonl" 25 | tee "res/$tag-decide.txt"
# shellcheck disable=SC2086
python3 "$here/pchcli.py" --logdir "$log" --out "res/$tag.jsonl" --prelude $P $flag --kbuild-rule --helper "$helper" \
	--src-map "$HOME/kfh/linux/=$src/" --sample "$n" --jobs 6 >"res/$tag.log" 2>&1 || { echo "est-any: sample FAILED"; tail -5 "res/$tag.log"; exit 1; }
python3 "$here/pchcli_sum.py" "res/$tag.jsonl" >"res/$tag.sum.txt" 2>&1
head -40 "res/$tag.sum.txt"
python3 - "res/$tag.jsonl" "res/$tag-debug.list" <<'EOP'
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1])]
b = [r["out"] for r in rows if r.get("inelig") == "-D of a name in the prelude: DEBUG"]
open(sys.argv[2], "w").write("".join(x + "\n" for x in b))
print(f"of {len(rows)} sampled files: {len(b)} turned away only for -DDEBUG")
EOP
if [ -s "res/$tag-debug.list" ]; then
	# shellcheck disable=SC2086
	python3 "$here/pchcli.py" --logdir "$log" --out "res/$tag-debug.jsonl" --prelude $P $flag --kbuild-rule --helper "$helper" \
		--src-map "$HOME/kfh/linux/=$src/" --only-file "res/$tag-debug.list" --ref-add=-DDEBUG --jobs 6 >"res/$tag-debug.log" 2>&1 || { echo "est-any: -DDEBUG run FAILED"; tail -5 "res/$tag-debug.log"; }
	python3 "$here/pchcli_sum.py" "res/$tag-debug.jsonl" >"res/$tag-debug.sum.txt" 2>&1
	python3 "$here/est_merge.py" "res/$tag.jsonl" "preludes built with -DDEBUG=res/$tag-debug.jsonl" | tee "res/$tag-merge.txt"
else
	python3 "$here/est_merge.py" "res/$tag.jsonl" | tee "res/$tag-merge.txt"
fi
echo "est-any: $tag ends $(TZ=${KFH_TZ:-UTC} date '+%H:%M %Z')"
