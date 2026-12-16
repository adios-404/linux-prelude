#!/bin/bash
# Test the helper from the standalone kit or an explicitly supplied kernel.
set -euo pipefail
root=$(cd "${1:-$(dirname "$0")/..}" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
src=scripts/basic/prelude-ok.c
if [ -f "$root/patches/base.diff" ] || [ -f "$root/patches/preview/trace.diff" ]; then
	if [ -f "$root/patches/base.diff" ]; then
		git apply --include="$src" "$root/patches/base.diff"
		guard=$root/patches/trace.diff
	else
		git apply --include="$src" "$root"/patches/series/0006-*.patch
		guard=$root/patches/preview/trace.diff
	fi
	cc -Wall -Wextra -Werror -o original "$src"
	git apply "$guard"
else
	src=$root/$src
fi
cc -Wall -Wextra -Werror -o guard "$src"
echo DEBUG > p.ids
printf '#define CREATE_TRACE_POINTS\n#include <trace/events/example.h>\n' > trace.c
printf '#include "local.h"\n' > indirect.c
cp trace.c local.h
printf '/* #define CREATE_TRACE_POINTS */\n#define CREATE_TRACE_POINTS_EXTRA\n#include <linux/kernel.h>\n' > control.c
if [ -x ./original ]; then
	original=$(./original p trace.c)
	[ "$original" = '-include-pch p.pch' ]
fi
for mode in clang gcc; do
	flags=()
	want='-include-pch p.pch'
	if [ "$mode" = gcc ]; then flags=(--gcc); want='-include p.post.h'; fi
	check() {
		local expected=$1 actual
		shift
		actual=$(./guard ${flags[@]+"${flags[@]}"} p "$@")
		[ "$actual" = "$expected" ] || { echo "unexpected $mode decision for $*: $actual" >&2; exit 1; }
	}
	check "$want" control.c
	check '' trace.c
	check '' indirect.c
	check '' control.c CREATE_TRACE_POINTS
	check '' control.c CREATE_TRACE_POINTS=1
	check '' control.c DEBUG
done
echo "test-trace: both compiler modes passed"
