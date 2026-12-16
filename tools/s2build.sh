#!/bin/bash
# s2build.sh SRC OUT CONFIG PRELUDE [JOBS [LLVM_DIR [MAKE_ARGS...]]]
#
# A real build (Clang, or GCC with KFH_CC=gcc) of SRC into OUT, with (PRELUDE=1) or without (PRELUDE=0) the
# precompiled prelude. OUT is created if missing and reused if present, so the same
# script does clean builds, rebuilds and no-op builds. Prints wall and CPU time of the
# prepare step and of the main build (rusage of the whole make tree), and the number
# of warnings. KFH_ARCH (environment, default x86_64) selects the architecture; other
# architectures are cross-built by the same Clang. KFH_CONFIG_SET holds scripts/config
# arguments applied after configuring. Logs: OUT.prepare.log, OUT.build.log. KFH_KEEP_GOING=1 adds make -k (to see
# every failing file in one pass). KFH_ONE_MAKE=1 measures the complete make invocation
# after configuration, including the host tools, generated headers and the prelude.
# Every make runs through intree.sh: the folder is built
# under the common path of its chain (see there).
set -euo pipefail
src=$(readlink -f "$1")
mkdir -p "$2"
o=$(readlink -f "$2")
config=$3
prelude=$4
jobs=${5:-6}
[ -z "${6:-}" ] || export KFH_LLVM=$6
shift $(( $# < 6 ? $# : 6 ))
here=$(dirname "$(readlink -f "$0")")
# KFH_CC=gcc builds with GCC (arm64: the aarch64-linux-gnu- cross compiler) instead of Clang.
# shellcheck source=s2tc.sh
. "$here/s2tc.sh"
# Why fixed: the build time, user and host end up inside the kernel image; fixed values
# keep two builds comparable and keep the machine's name out of every log.
arch=${KFH_ARCH:-x86_64}
ident=(ARCH="$arch" KBUILD_BUILD_TIMESTAMP="Thu Jan  1 00:00:00 UTC 2026" KBUILD_BUILD_USER=kfh KBUILD_BUILD_HOST=build)
mk() {
	# Why HOSTCFLAGS/HOSTLDFLAGS: libelf's headers live in ~/kfh/kroot (no root here).
	"$here/intree.sh" --make "$o" -C "$src" ${TC[@]+"${TC[@]}"} KBUILD_PRELUDE="$prelude" "${ident[@]}" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include" \
		HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" "$@"
}
if [ ! -f "$o/.config" ]; then
	if [ "${KFH_CONFIG_TARGET_ONLY:-0}" != 1 ] && [ -f "$config" ]; then
		cp "$config" "$o/.config"
		mk olddefconfig >"$o.config.log" 2>&1
	else
		# shellcheck disable=SC2086
		mk $config >"$o.config.log" 2>&1
	fi
	if [ -n "${KFH_CONFIG_SET:-}" ]; then
		# e.g. KFH_CONFIG_SET="-d DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT -e DEBUG_INFO_NONE"
		# shellcheck disable=SC2086
		"$src/scripts/config" --file "$o/.config" $KFH_CONFIG_SET
		mk olddefconfig >>"$o.config.log" 2>&1
	fi
fi
# KFH_SEED_FROM=TREE: take TREE's random seed for the layout of structures (CONFIG_RANDSTRUCT;
# every tree makes its own otherwise, and no object of two trees can match then).
if [ -n "${KFH_SEED_FROM:-}" ] && [ -f "$KFH_SEED_FROM/scripts/basic/randstruct.seed" ] && [ ! -f "$o/scripts/basic/randstruct.seed" ]; then
	# the same rule writes the seed and include/generated/randstruct_hash.h: both, or make
	# takes the copied seed as done and the header is never made
	mkdir -p "$o/scripts/basic" "$o/include/generated"
	cp -p "$KFH_SEED_FROM/scripts/basic/randstruct.seed" "$KFH_SEED_FROM/scripts/basic/.randstruct.seed.cmd" "$o/scripts/basic/" 2>/dev/null
	cp -p "$KFH_SEED_FROM/include/generated/randstruct_hash.h" "$o/include/generated/" 2>/dev/null
fi
echo "s2build: $ccver; $(git -C "$src" describe --tags --dirty 2>/dev/null); $config; prelude=$prelude; -j$jobs $*"
# modules_prepare can build all four precompiled headers. A separate prepare would
# leave their cost out of the clock time of a clean build.
if [ "${KFH_ONE_MAKE:-0}" != 1 ]; then
	python3 "$here/rusage-run.py" prepare "$here/intree.sh" --make "$o" -C "$src" ${TC[@]+"${TC[@]}"} KBUILD_PRELUDE="$prelude" "${ident[@]}" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" \
		-j"$jobs" prepare modules_prepare >"$o.prepare.log" 2>&1 || { tail -30 "$o.prepare.log"; exit 1; }
	tail -1 "$o.prepare.log"
fi
rc=0
python3 "$here/rusage-run.py" build "$here/intree.sh" --make "$o" -C "$src" ${TC[@]+"${TC[@]}"} KBUILD_PRELUDE="$prelude" "${ident[@]}" \
	HOSTCFLAGS="-I$KFH/kroot/usr/include" HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" \
	-j"$jobs" ${KFH_KEEP_GOING:+-k} "$@" >"$o.build.log" 2>&1 || rc=$?
tail -1 "$o.build.log"
[ "$rc" = 0 ] || { echo "s2build: BUILD FAILED rc=$rc"; grep -E '^make.*\*\*\* \[.*\.o\]' "$o.build.log" | head -40; grep -m12 -A3 'error:' "$o.build.log" | cut -c1-260; }
echo "s2build: warnings: $(grep -c -i 'warning:' "$o.build.log" || true)"
find "$o" -name '*.o' | wc -l | sed 's/^/s2build: object files: /'
exit "$rc"
