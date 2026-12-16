#!/bin/bash
# s2full.sh SRC TAG CONFIG [JOBS]
#
# The whole stage 2 check for one configuration, start to finish, so the machine is never
# idle between steps: a clean normal build, a clean build with the prelude (timed one after
# the other, nothing else running), object comparison, the two kernels compared before the
# final link, boot test, the cost in extra rebuilds, then the rebuild-correctness tests and
# the second set of checks. Everything lands in res/s2-TAG-*.txt. KFH_ARCH selects the
# architecture (default x86_64).
set -euo pipefail
here=$(dirname "$(readlink -f "$0")")
cd "$HOME/kfh"
src=$1; tag=$2; config=$3; jobs=${4:-6}
[[ $tag =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || { echo "invalid tag" >&2; exit 2; }
fails=0
failed() { echo "FAIL $1: see res/s2-$tag-$1.txt"; fails=$((fails+1)); }
b=out/$tag-base; p=out/$tag-prel
# KFH_RESUME=1: a chain that stopped before its second build (disk floor) goes on from its
# finished first build folder instead of building it again.
if [ -n "${KFH_RESUME:-}" ] && [ -f "$b/.config" ] && grep -q "rusage build: rc=0" "res/s2-$tag-build-base.txt" 2>/dev/null; then
	echo "s2full: resuming with the finished first build folder $b"; rm -rf "$p" "$p".* "res/s2-$tag-STOPPED.txt"
else
	rm -rf "$b" "$p" "$b".* "$p".*
	"$here/s2build.sh" "$src" "$b" "$config" 0 "$jobs" >"res/s2-$tag-build-base.txt" 2>&1
fi
# Why this check: an arm64 build folder with debug info is 8 GB, and two of them took the
# disk down to 3 GB free on 12 Dec 2026. The second build must leave the floor untouched.
floor_kb=$(( ${KFH_DISK_FLOOR_GB:-12} * 1024 * 1024 ))
need_kb=$(du -sk "$b" | cut -f1)
free_kb=$(df -k --output=avail "$HOME" | tail -1)
if [ $(( free_kb - need_kb - need_kb / 8 )) -lt "$floor_kb" ]; then
	echo "s2full: STOP: the first build folder is $(( need_kb / 1024 )) MB and $(( free_kb / 1024 )) MB are free; a second one would go under the ${KFH_DISK_FLOOR_GB:-12} GB floor" | tee "res/s2-$tag-STOPPED.txt"
	exit 3
fi
KFH_SEED_FROM="$HOME/kfh/$b" KFH_KEEP_GOING=1 "$here/s2build.sh" "$src" "$p" "$config" 1 "$jobs" >"res/s2-$tag-build-pre.txt" 2>&1
procs=()
if [ -n "${KFH_OBJ_PROCS:-}" ]; then procs=(--procs "$KFH_OBJ_PROCS"); fi
python3 "$here/objcmp.py" "$b" "$p" --list 400 ${procs[@]+"${procs[@]}"} >"res/s2-$tag-objcmp.txt" 2>&1 &&
	grep -q '^objcmp: 0 unexplained, 0 not equal but named ' "res/s2-$tag-objcmp.txt" || failed objcmp
# GCC: for every object that took the prelude and is not equal (differ, shuffle): is it the
# precompiling, or the prelude's declarations standing in front? Each is compiled a third
# time with the prelude as plain text (threeway.py), while the trees are still there.
if [ "${KFH_CC:-clang}" = gcc ]; then
	sed -n -E 's/^ +(differ|shuffle:) (\S+) \(took the prelude\).*/\2/p' "res/s2-$tag-objcmp.txt" | sort -u >"res/s2-$tag-threeway.list"
	if [ -s "res/s2-$tag-threeway.list" ]; then xargs python3 "$here/threeway.py" "$b" "$p" <"res/s2-$tag-threeway.list" >"res/s2-$tag-threeway.txt" 2>&1 || failed threeway; fi
fi
# Why: the folders are deleted at the end; with the pairs kept, a later change to the
# comparison tools can be tried on these objects without building again (rejudge.py).
python3 "$here/savepairs.py" "$b" "$p" "res/s2-$tag-pairs.tar" >"res/s2-$tag-pairs.txt" 2>&1
python3 "$here/seccmp.py" "$b/vmlinux.o" "$p/vmlinux.o" >"res/s2-$tag-vmlinux_o.txt" 2>&1 || failed vmlinux_o
# the same two files, with merged strings compared as strings (not a gate: with GCC the
# code of "reorder" objects differs here by nature, and the tool says so)
if ! python3 "$here/vmocmp.py" "$b/vmlinux.o" "$p/vmlinux.o" >"res/s2-$tag-vmocmp.txt" 2>&1; then
	if grep -q '^vmocmp: DIFFER ' "res/s2-$tag-vmocmp.txt"; then
		echo "Linked objects differ. Read res/s2-$tag-vmocmp.txt before interpreting results."
	else
		failed vmocmp
	fi
fi
"$here/s2boot.sh" "$b" "$p" >"res/s2-$tag-boot.txt" 2>&1 || failed boot
python3 "$here/overdep.py" "$b" "$p" >"res/s2-$tag-overdep.txt" 2>&1 || failed overdep
find "$p/include/generated/" -maxdepth 1 -name 'prelude-*' -exec basename {} \; | sort >"res/s2-$tag-files.txt" || failed files
test -s "res/s2-$tag-files.txt" || failed files
"$here/s2gate.sh" "$src" "$b" "$p" "$jobs" >"res/s2-$tag-gate.txt" 2>&1 || failed gate
"$here/s2gate2.sh" "$src" "$b" "$p" "$jobs" >"res/s2-$tag-gate2.txt" 2>&1 || failed gate2
# the finished trees are deleted unless KFH_KEEP_TREES is set: the results are in res/
if [ -z "${KFH_KEEP_TREES:-}" ]; then
	rm -rf "$HOME/kfh/$b" "$HOME/kfh/$p"
	rmdir "$HOME/kfh/out/$tag-tree" 2>/dev/null || true
fi
echo "s2full: done, $fails failed"
exit $(( fails != 0 ))
