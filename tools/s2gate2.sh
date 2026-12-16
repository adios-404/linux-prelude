#!/bin/bash
# s2gate2.sh SRC BASE_OUT PRE_OUT [JOBS]
#
# Second set of checks for the precompiled prelude, on two finished builds (see s2gate.sh):
#
#  compdb   compile_commands.json is generated from the prelude tree, has the same number
#           of entries as the normal tree's, no entry carries the shell wrapper, and one
#           entry's command runs as it stands (-fsyntax-only)
#  w1       W=1 on two directories (lib/, kernel/time/): both builds succeed and
#           print the same warnings. Identical compiler errors are still failures.
#  extmod   an out-of-tree module with two files (one of them defines pr_fmt) builds
#           against each tree and its objects are the same. (An out-of-tree module does
#           not take the kernel's prelude: its -fmacro-prefix-map differs, which changes
#           __FILE__ inside header code, so the flag comparison rightly turns it away.)
#  clean    "make clean" in the prelude tree removes the precompiled files
set -uo pipefail
src=$(readlink -f "$1"); base=$(readlink -f "$2"); pre=$(readlink -f "$3"); jobs=${4:-6}
here=$(dirname "$(readlink -f "$0")")
. "$(dirname "$(readlink -f "$0")")/s2tc.sh"
arch=${KFH_ARCH:-x86_64}
ident=(ARCH="$arch" KBUILD_BUILD_TIMESTAMP="Thu Jan  1 00:00:00 UTC 2026" KBUILD_BUILD_USER=kfh KBUILD_BUILD_HOST=build)
fails=0
mk() { local o=$1 p=$2; shift 2
	"$here/intree.sh" --make "$o" -C "$src" "${TC[@]}" KBUILD_PRELUDE="$p" "${ident[@]}" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" "$@"; }
verdict() { if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; fails=$((fails + 1)); fi; }

echo "== compdb"
mk "$base" 0 compile_commands.json >"$base.compdb.log" 2>&1; ra=$?
mk "$pre" 1 compile_commands.json >"$pre.compdb.log" 2>&1; rb=$?
# Why through intree.sh: the entries name the common path as their directory, and the
# one that is run must see the prelude tree there.
"$here/intree.sh" "$pre" python3 - "$base/compile_commands.json" "$pre/compile_commands.json" <<'EOP'
import json, subprocess, sys
a, b = (json.load(open(p)) for p in sys.argv[1:3])
bad = [e for e in b if "cc_o_c" in e["command"] or "$@" in e["command"] or "prelude-ok" in e["command"]]
e = next(x for x in b if x["file"].endswith("kernel/pid.c"))
cmd = e["command"].replace(" -c ", " -fsyntax-only ", 1)
rc = subprocess.run(cmd, shell=True, cwd=e["directory"], capture_output=True).returncode
print(f"entries: normal {len(a)}, prelude tree {len(b)}; entries with wrapper text: {len(bad)}; kernel/pid.c entry runs: rc={rc}")
sys.exit(0 if (len(a) == len(b) and not bad and rc == 0) else 1)
EOP
verdict compdb $(( ra != 0 || rb != 0 || $? != 0 )) "see the line above"

echo "== w1"
for d in lib/ kernel/time/; do
	tag=$(echo "$d" | tr -d /)
	rc=0
	for t in "$base:0" "$pre:1"; do
		o=${t%%:*}; p=${t##*:}
		find "$o/$d" -maxdepth 1 -name '*.o' -delete || rc=1
		if ! mk "$o" "$p" -j"$jobs" W=1 "$d" >"$o.w1-$tag.log" 2>&1; then
			rc=1
			echo "  W=1 build of $d failed in $o"
			tail -12 "$o.w1-$tag.log"
		fi
		sed -nE -e '/warning:|error:/p' "$o.w1-$tag.log" | sed -e "s#$o/##g" -e "s#$src/##g" | sort >"$o.w1-$tag.warn" || rc=1
	done
	cmp -s "$base.w1-$tag.warn" "$pre.w1-$tag.warn" || rc=1
	verdict "w1 $d" "$rc" "diagnostics: normal $(wc -l <"$base.w1-$tag.warn"), prelude $(wc -l <"$pre.w1-$tag.warn")"
done
# leave both trees as a plain build again
rc=0
mk "$base" 0 -j"$jobs" >"$base.w1-undo.log" 2>&1 || rc=1
mk "$pre" 1 -j"$jobs" >"$pre.w1-undo.log" 2>&1 || rc=1
verdict w1-undo "$rc" "normal and prelude builds after removing W=1"

echo "== extmod"
rc=0
for t in "$base:0" "$pre:1"; do
	o=${t%%:*}; p=${t##*:}; m=$o.extmod
	rm -rf "$m" && mkdir "$m" || exit 1
	cat >"$m/Kbuild" <<'EOK' || exit 1
obj-m := kfhmod.o
kfhmod-y := main.o util.o
EOK
	cat >"$m/main.c" <<'EOK' || exit 1
#define pr_fmt(fmt) KBUILD_MODNAME ": " fmt
#include <linux/module.h>
#include <linux/slab.h>
int kfh_util(int x);
static int __init kfh_init(void)
{
	void *p = kmalloc(64, GFP_KERNEL);

	pr_info("hello %d\n", kfh_util(3));
	kfree(p);
	return 0;
}
static void __exit kfh_exit(void) { }
module_init(kfh_init);
module_exit(kfh_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("prelude test module");
EOK
	cat >"$m/util.c" <<'EOK' || exit 1
#include <linux/kernel.h>
#include <linux/export.h>
int kfh_util(int x);
int kfh_util(int x) { return clamp(x, 0, 2) + ARRAY_SIZE("abc"); }
EOK
	mk "$o" "$p" M="$m" -j"$jobs" modules >"$m.log" 2>&1 || { echo "  external module build failed in $o"; rc=1; }
	[ -s "$m/kfhmod.ko" ] || rc=1
	for unit in main util; do
		[ -s "$m/$unit.o" ] && [ -s "$m/.$unit.o.cmd" ] && [ -r "$m/.$unit.o.cmd" ] || rc=1
	done
done
took=$(grep -Fl 'include/linux/prelude.h' "$pre.extmod"/.*.o.cmd | wc -l)
# grep returns 1 for no matches and 2 on a read error.
[ "$?" -le 1 ] || rc=1
out=$(python3 "$here/objcmp.py" "$base.extmod" "$pre.extmod" --none-took-ok) || rc=1
echo "$out" | sed 's/^/    /'
grep -Eq '^objcmp: 0 unexplained, 0 not equal but named \([0-9]+ objects, ([2-9]|[1-9][0-9]+) compiled from C, 0 took the prelude\)$' <<< "$out" || rc=1
verdict extmod $(( rc != 0 || took != 0 )) "both modules required, objects that took the prelude: $took (expected 0)"

echo "== clean"
rc=0
rm -rf "$pre.cleantest" || exit 1
if ! cp -al "$pre" "$pre.cleantest" 2>/dev/null; then
	rm -rf "$pre.cleantest"
	cp -a "$pre" "$pre.cleantest" || exit 1
fi
for variant in kernel module kernel-debug module-debug; do
	file="$pre.cleantest/include/generated/prelude-$variant"
	[ -s "$file.pch" ] || [ -s "$file.h.gch" ] || rc=1
done
mk "$pre.cleantest" 1 clean >"$pre.clean.log" 2>&1 || rc=1
left=$(find "$pre.cleantest" -path '*/include/generated/prelude-*' | wc -l) || rc=1
verdict clean $(( rc != 0 || left != 0 )) "prelude files left after make clean: $left"
rm -rf "$pre.cleantest"

echo "s2gate2: $fails check(s) failed"
exit $(( fails != 0 ))
