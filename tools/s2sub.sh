#!/bin/bash
# s2sub.sh SRC TAG CONFIG JOBS DIR...
#
# A small version of s2full.sh for when disk or time is short: configures two trees
# (out/TAG-base normal, out/TAG-pre with the prelude), builds only the given directories
# in each (make DIR/ ...), and compares the objects. Then the cheap rebuild tests on the
# same trees: nothing changed, a header outside the prelude touched, a header inside it
# touched (first asking for one object only: the stale-prelude test). KFH_CC / KFH_ARCH / KFH_CONFIG_SET as in s2build.sh. Results on stdout.
# Why: a full defconfig pair is 2 GB on x86 and 6 GB on arm64; a few directories are
# enough to find out whether a change to the build rules works at all.
set -uo pipefail
[ "$#" -ge 5 ] || { echo "usage: s2sub.sh SRC TAG CONFIG JOBS DIR..." >&2; exit 2; }
here=$(dirname "$(readlink -f "$0")")
cd "$HOME/kfh" || exit 1
src=$(readlink -f "$1"); tag=$2; config=$3; jobs=$4; shift 4
[[ $tag =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || exit 2
dirs=("$@")
for header in input.h kernel.h; do
	[ -f "$src/include/linux/$header" ] || exit 1
done
# shellcheck source=s2tc.sh
. "$here/s2tc.sh"
arch=${KFH_ARCH:-x86_64}
ident=(ARCH="$arch" KBUILD_BUILD_TIMESTAMP="Thu Jan  1 00:00:00 UTC 2026" KBUILD_BUILD_USER=kfh KBUILD_BUILD_HOST=build)
b=$HOME/kfh/out/$tag-base; p=$HOME/kfh/out/$tag-prel
mk() { local o=$1 pre=$2; shift 2
	"$here/intree.sh" --make "$o" -C "$src" "${TC[@]}" KBUILD_PRELUDE="$pre" "${ident[@]}" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" "$@"; }
echo "s2sub: $ccver; $arch $config; ${dirs[*]}; both trees built as $("$here/intree.sh" --path "$b")"
rm -rf "$b" "$p" "$b".* "$p".* || exit 1
for t in "$b:0" "$p:1"; do
	o=${t%%:*}; pre=${t##*:}
	mkdir -p "$o" || exit 1
	# Configuration targets can include multiple fragments.
	# shellcheck disable=SC2086
	mk "$o" "$pre" $config >"$o.config.log" 2>&1 || exit 1
	if [ -n "${KFH_CONFIG_SET:-}" ]; then
		# shellcheck disable=SC2086
		"$src/scripts/config" --file "$o/.config" $KFH_CONFIG_SET || exit 1
		mk "$o" "$pre" olddefconfig >>"$o.config.log" 2>&1 || exit 1
	fi
	# Why: with CONFIG_RANDSTRUCT (Clang's allmodconfig has it) every tree makes its own
	# random seed for the layout of structures, and then no object of two trees can
	# match. The second tree gets the first one's seed before it prepares. Seen 12 Dec
	# 2026: 266 objects differed in .text, most of them not even taking the prelude.
	if [ "$o" = "$p" ] && [ -f "$b/scripts/basic/randstruct.seed" ]; then
		# the same rule writes the seed and include/generated/randstruct_hash.h: both, or
		# make takes the copied seed as done and the header is never made
		mkdir -p "$p/scripts/basic" "$p/include/generated" || exit 1
		cp -p "$b/scripts/basic/randstruct.seed" "$b/scripts/basic/.randstruct.seed.cmd" "$p/scripts/basic/" || exit 1
		cp -p "$b/include/generated/randstruct_hash.h" "$p/include/generated/" || exit 1
	fi
	mk "$o" "$pre" -j"$jobs" prepare modules_prepare >"$o.prepare.log" 2>&1 || { echo "prepare failed in $o"; tail -20 "$o.prepare.log"; exit 1; }
	if [ "$o" = "$p" ] && [ -f "$b/scripts/basic/randstruct.seed" ]; then
		cmp "$b/scripts/basic/randstruct.seed" "$p/scripts/basic/randstruct.seed" || exit 1
		cmp "$b/include/generated/randstruct_hash.h" "$p/include/generated/randstruct_hash.h" || exit 1
		echo "struct layout seed equal in both trees: yes"
	fi
done
build() { # build STEP: both trees; recompiled objects in $o.STEP.cc
	local step=$1 rc=0 o
	python3 "$here/rusage-run.py" "base-$step" "$here/intree.sh" --make "$b" -C "$src" "${TC[@]}" KBUILD_PRELUDE=0 "${ident[@]}" HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" -j"$jobs" "${dirs[@]}" >"$b.$step.log" 2>&1 || rc=1
	python3 "$here/rusage-run.py" "pre-$step" "$here/intree.sh" --make "$p" -C "$src" "${TC[@]}" KBUILD_PRELUDE=1 "${ident[@]}" HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" -j"$jobs" "${dirs[@]}" >"$p.$step.log" 2>&1 || rc=1
	for o in "$b" "$p"; do
		awk '$1 == "CC" {print $NF}' "$o.$step.log" | sort >"$o.$step.cc" || rc=1
		echo "  $(basename "$o") $step: $(tail -1 "$o.$step.log"); recompiled $(wc -l <"$o.$step.cc"); warnings $(grep -c -i 'warning:' "$o.$step.log"); PCH rebuilt $(grep -c ' PCH ' "$o.$step.log")"
	done
	[ $rc = 0 ] || { echo "  BUILD FAILED in step $step"; grep -m6 -B2 -A6 'error' "$b.$step.log" "$p.$step.log" | cut -c1-300; }
	return $rc
}
fails=0
verdict() { if [ "$2" = 0 ]; then echo "PASS $1: $3"; else echo "FAIL $1: $3"; fails=$((fails + 1)); fi; }
# KFH_OBJ_CLASSES=1: also one line "class PATH CLASS" per object (for runs whose trees are deleted)
objs() { python3 "$here/objcmp.py" "$b" "$p" --list "${KFH_OBJ_LIST:-15}" ${KFH_OBJ_CLASSES:+--classes} ${KFH_OBJ_PROCS:+--procs $KFH_OBJ_PROCS} | sed 's/^/    /'; }
echo "== clean build of the directories"
build clean; rc=$?
out=$(objs) || rc=1; echo "$out"
grep -q "^ *objcmp: 0 unexplained, 0 not equal but named " <<<"$out" || rc=1
verdict "clean objects" "$rc" "$(grep "objcmp: [0-9]" <<<"$out" | sed 's/^ *//')"
echo "== noop"
build noop; rc=$?
verdict noop $(( rc != 0 || $(wc -l <"$b.noop.cc") != 0 || $(wc -l <"$p.noop.cc") != 0 )) "recompiled: normal $(wc -l <"$b.noop.cc"), prelude $(wc -l <"$p.noop.cc")"
echo "== hdr-out (touch include/linux/input.h)"
touch "$src/include/linux/input.h" || exit 1
build hdrout; rc=$?
cmp -s "$b.hdrout.cc" "$p.hdrout.cc"; same=$?
if [ "$rc" = 0 ] && [ "$same" = 0 ] && [ ! -s "$b.hdrout.cc" ]; then
	echo "SKIP hdr-out: no consumers recompiled in these directories"
else
	verdict hdr-out $(( rc != 0 || same != 0 )) "recompiled: normal $(wc -l <"$b.hdrout.cc"), prelude $(wc -l <"$p.hdrout.cc"), same list: $([ $same = 0 ] && echo yes || echo no)"
fi
# Why this step: GCC uses a precompiled header that is older than its headers without a
# word (Clang refuses one). The only protection is that the build remakes the prelude
# before it compiles anything, also when a single object is asked for.
echo "== stale (touch include/linux/kernel.h, then ask for ONE object in the prelude tree)"
touch "$src/include/linux/kernel.h" || exit 1
one=$(find "$p" -name '.*.o.cmd' -exec grep -Fl 'include/linux/prelude.h' {} + | sort | head -1)
[ -n "$one" ] || { echo "no object with a prelude dependency"; exit 1; }
cmd=$one
pch_variant() { sed -nE '1s@.*/prelude-ok +(--gcc +)?(\./)?include/generated/(prelude-(kernel|module)(-debug)?) .*@\3@p' "$cmd"; }
variant=$(pch_variant) || exit 1
[ -n "$variant" ] || { echo "missing prelude variant in $cmd"; exit 1; }
one=${one#"$p"/}; one=$(dirname "$one")/$(basename "$one" .cmd | sed 's/^\.//')
mk "$p" 1 "$one" >"$p.stale.log" 2>&1; rc=$?
mk "$b" 0 "$one" >"$b.stale.log" 2>&1 || rc=1
# A normal fallback or a different precompiled variant cannot exercise this check.
grep -Fq 'include/linux/prelude.h' "$cmd" || rc=1
[ "$(pch_variant)" = "$variant" ] || rc=1
suffix=pch
[ "${KFH_CC:-clang}" != gcc ] || suffix=h.gch
awk -v obj="$one" -v header="include/generated/$variant.$suffix" '
	$1 == "PCH" && $NF == header { built = NR }
	$1 == "CC" && $NF == obj { compiled = NR; count++ }
	END { exit !(built && built < compiled && count == 1) }
' "$p.stale.log" || rc=1
# These objects may be replaced in the next step. Check the immediate result
# with the same judge as the clean build, including any GCC reordering.
[ -s "$b/$one" ] && [ -s "$p/$one" ] || rc=1
out=$(KFH_OBJ_CLASSES=1 objs) || rc=1
echo "$out" | grep -v "^ *class "
grep -q "^ *objcmp: 0 unexplained, 0 not equal but named " <<<"$out" || rc=1
eq=$(awk -v obj="$one" '$1=="class" && $2==obj {print $3}' <<<"$out")
[ -n "$eq" ] || rc=1
verdict stale "$rc" "checking $variant before $one, comparison: $eq"
echo "== hdr-in (the rest of the build after the touch)"
build hdrin; rc=$?
missing=$(comm -23 "$b.hdrin.cc" "$p.hdrin.cc" | wc -l) || rc=1
verdict hdr-in $(( rc != 0 || missing != 0 )) "recompiled: normal $(wc -l <"$b.hdrin.cc"), prelude $(wc -l <"$p.hdrin.cc") (the object of the step above is already done in both); recompiled by normal but not by prelude: $missing"
out=$(objs) || rc=1; echo "$out" | grep -v "^ *class " | head -4; echo "$out" | grep "objcmp:"
grep -q "^ *objcmp: 0 unexplained, 0 not equal but named " <<<"$out" || rc=1
verdict "hdr-in objects" "$rc" "$(grep "objcmp: [0-9]" <<<"$out" | sed 's/^ *//')"
build noop2; rc=$?
verdict noop-after $(( rc != 0 || $(wc -l <"$b.noop2.cc") != 0 || $(wc -l <"$p.noop2.cc") != 0 )) "recompiled: normal $(wc -l <"$b.noop2.cc"), prelude $(wc -l <"$p.noop2.cc")"
du -sh "$b" "$p" | sed 's/^/  /'
echo "s2sub: $fails step(s) failed"
exit $(( fails != 0 ))
