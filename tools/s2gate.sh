#!/bin/bash
# s2gate.sh SRC BASE_OUT PRE_OUT [JOBS]
#
# Rebuild-correctness tests for the precompiled prelude. BASE_OUT is a finished normal
# build of SRC, PRE_OUT a finished build with KBUILD_PRELUDE=1 (both from s2build.sh).
# Each step changes something, rebuilds both trees, and compares which objects each
# tree recompiled and whether the objects still match. Prints PASS/FAIL per step.
#
#  noop    nothing changed: neither tree recompiles anything
#  hdr-in  touch a header inside the prelude (linux/kernel.h): the prelude is rebuilt,
#          and everything the normal tree recompiles is recompiled in the prelude tree too
#  hdr-out touch a header outside the prelude (linux/input.h): same objects in both
#  config  flip an option that only a few files use (PRINTK_TIME): autoconf.h
#          changes, the prelude is rebuilt, and both trees recompile the same objects
#  define  put "#define DEBUG" on top of a source file that took the prelude: it must
#          stop taking it, and its object must match the normal tree's
#  single  make kernel/pid.o, kernel/pid.i and kernel/pid.s work in the prelude tree, and
#          the .i is the full preprocessed text
#
# After every step the objects of the two trees are compared (objcmp.py).
set -uo pipefail
src=$(readlink -f "$1"); base=$(readlink -f "$2"); pre=$(readlink -f "$3"); jobs=${4:-6}
here=$(dirname "$(readlink -f "$0")")
# Why fixed: the build time, user and host end up inside the kernel image; fixed values
# keep two builds comparable and keep the machine's name out of every log.
arch=${KFH_ARCH:-x86_64}
ident=(ARCH="$arch" KBUILD_BUILD_TIMESTAMP="Thu Jan  1 00:00:00 UTC 2026" KBUILD_BUILD_USER=kfh KBUILD_BUILD_HOST=build)
. "$(dirname "$(readlink -f "$0")")/s2tc.sh"
fails=0

mk() { # mk OUT PRELUDE args...
	local o=$1 p=$2; shift 2
	"$here/intree.sh" --make "$o" -C "$src" "${TC[@]}" KBUILD_PRELUDE="$p" "${ident[@]}" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" "$@"
}
both() { # both STEP: rebuild both trees, leave the recompiled objects in $base.$1.cc / $pre.$1.cc
	local step=$1 rc=0
	mk "$base" 0 -j"$jobs" >"$base.$step.log" 2>&1 || rc=1
	mk "$pre" 1 -j"$jobs" >"$pre.$step.log" 2>&1 || rc=1
	for o in "$base" "$pre"; do
		grep -E '^  CC( \[M\])? ' "$o.$step.log" | awk '{print $NF}' | sort >"$o.$step.cc"
	done
	[ $rc = 0 ] || { echo "  build failed in step $step"; grep -m3 -A6 'error' "$base.$step.log" "$pre.$step.log" | cut -c1-240; }
	return $rc
}
objs() { python3 "$here/objcmp.py" "$base" "$pre" --list 10 ${KFH_OBJ_PROCS:+--procs $KFH_OBJ_PROCS}; }
verdict() { # verdict STEP ok(0/1) text
	if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; fails=$((fails + 1)); fi
}
objs_ok() { # objs_ok STEP: objcmp.py must end with "objcmp: 0 unexplained, ..." (a crashed run has no such line)
	local out status=0; out=$(objs) || status=$?
	echo "$out" | sed 's/^/    /'
	[ "$status" = 0 ] && grep -q "^objcmp: 0 unexplained, 0 not equal but named " <<<"$out"
	verdict "$1 objects" "$?" "status=$status $(grep '^objcmp:' <<<"$out" | tr '\n' ' ')"
}
count() { wc -l <"$1"; }

echo "== noop"
both noop; rc=$?
verdict noop $(( rc != 0 || $(count "$base.noop.cc") != 0 || $(count "$pre.noop.cc") != 0 )) "recompiled: normal $(count "$base.noop.cc"), prelude $(count "$pre.noop.cc")"

echo "== hdr-out (touch include/linux/input.h)"
touch "$src/include/linux/input.h" || exit 1
both hdrout; rc=$?
cmp -s "$base.hdrout.cc" "$pre.hdrout.cc"; same=$?
verdict hdr-out $(( rc != 0 || same != 0 || $(count "$base.hdrout.cc") == 0 )) "recompiled: normal $(count "$base.hdrout.cc"), prelude $(count "$pre.hdrout.cc"), same list: $([ $same = 0 ] && echo yes || echo no); PCH rebuilt: $(grep -c ' PCH ' "$pre.hdrout.log")"
objs_ok hdr-out

# flip it: off if it is on, on if it is off, so that something always changes
if grep -q '^CONFIG_PRINTK_TIME=y' "$base/.config"; then how=-d; else how=-e; fi
echo "== config (PRINTK_TIME $how)"
for o in "$base" "$pre"; do "$src/scripts/config" --file "$o/.config" $how PRINTK_TIME || exit 1; done
both config; rc=$?
cmp -s "$base.config.cc" "$pre.config.cc"; same=$?
verdict config $(( rc != 0 || same != 0 || $(count "$base.config.cc") == 0 )) "recompiled: normal $(count "$base.config.cc") ($(head -3 "$base.config.cc" | tr '\n' ' ')), prelude $(count "$pre.config.cc"), same list: $([ $same = 0 ] && echo yes || echo no); PCH rebuilt: $(grep -c ' PCH ' "$pre.config.log")"
objs_ok config

echo "== define (#define DEBUG on top of kernel/pid.c)"
grep -q 'include/linux/prelude.h' "$pre/kernel/.pid.o.cmd"; took_before=$?
# Replace by rename. Truncating pid.c would also change any hard-linked checkout.
pidfile="$src/kernel/pid.c"
saved=$(mktemp -d "$src/kernel/.s2gate.XXXXXX") || exit 1
restore() {
	if [ -e "$saved/original" ]; then mv -f "$saved/original" "$pidfile" || return 1; fi
	rm -rf "$saved"
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
{ echo '#define DEBUG'; cat "$pidfile"; } >"$saved/debug" || exit 1
ln "$pidfile" "$saved/original" && mv "$saved/debug" "$pidfile" || exit 1
both define; rc=$?
grep -q 'include/linux/prelude.h' "$pre/kernel/.pid.o.cmd"; took_after=$?
verdict define $(( rc != 0 || took_before != 0 || took_after != 1 )) "kernel/pid.o took the prelude before: $([ $took_before = 0 ] && echo yes || echo no); after: $([ $took_after = 0 ] && echo yes || echo no)"
objs_ok define
restore || exit 1
trap - EXIT HUP INT TERM
touch "$pidfile" || exit 1
both undefine; rc=$?
grep -q 'include/linux/prelude.h' "$pre/kernel/.pid.o.cmd"; took_again=$?
verdict define-undo $(( rc != 0 || took_again != 0 )) "kernel/pid.o takes the prelude again: $([ $took_again = 0 ] && echo yes || echo no)"

echo "== single (make kernel/pid.o kernel/pid.i kernel/pid.s in the prelude tree)"
rm -f "$pre/kernel/pid.i" "$pre/kernel/pid.s"
mk "$pre" 1 kernel/pid.o kernel/pid.i kernel/pid.s >"$pre.single.log" 2>&1; rc=$?
mk "$base" 0 kernel/pid.i >"$base.single.log" 2>&1 || rc=1
[ -s "$pre/kernel/pid.s" ] || rc=1
ia=$(wc -c <"$base/kernel/pid.i" 2>/dev/null || echo 0); ib=$(wc -c <"$pre/kernel/pid.i" 2>/dev/null || echo -1)
verdict single $(( rc != 0 || ia != ib || ia == 0 )) "rc=$rc; pid.i bytes: normal $ia, prelude tree $ib; pid.s lines: $(wc -l <"$pre/kernel/pid.s" 2>/dev/null)"

# KFH_GATE_NO_HDRIN=1: leave out the step that rebuilds nearly everything in both trees
# (on arm64 it is 80 minutes of a chain). For chains whose dependency handling is the
# same code as a chain that ran the step; the result says that it was left out.
if [ -n "${KFH_GATE_NO_HDRIN:-}" ]; then
echo "== hdr-in: LEFT OUT (KFH_GATE_NO_HDRIN)"
both noop2; rc=$?
verdict noop-after $(( rc != 0 || $(count "$base.noop2.cc") != 0 || $(count "$pre.noop2.cc") != 0 )) "recompiled: normal $(count "$base.noop2.cc"), prelude $(count "$pre.noop2.cc")"
echo "s2gate: $fails step(s) failed (hdr-in left out)"
exit $(( fails != 0 ))
fi
echo "== hdr-in (touch include/linux/kernel.h): rebuilds nearly everything, kept for last"
touch "$src/include/linux/kernel.h" || exit 1
both hdrin; rc=$?
missing=$(comm -23 "$base.hdrin.cc" "$pre.hdrin.cc" | wc -l) || rc=1
verdict hdr-in $(( rc != 0 || missing != 0 || $(grep -c ' PCH ' "$pre.hdrin.log") == 0 )) "recompiled: normal $(count "$base.hdrin.cc"), prelude $(count "$pre.hdrin.cc"); recompiled by normal but not by prelude: $missing; PCH rebuilt: $(grep -c ' PCH ' "$pre.hdrin.log")"
objs_ok hdr-in
both noop2; rc=$?
verdict noop-after $(( rc != 0 || $(count "$base.noop2.cc") != 0 || $(count "$pre.noop2.cc") != 0 )) "recompiled: normal $(count "$base.noop2.cc"), prelude $(count "$pre.noop2.cc")"

echo "s2gate: $fails step(s) failed"
exit $(( fails != 0 ))
