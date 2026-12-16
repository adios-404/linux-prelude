#!/bin/bash
# enum.sh SRC OUT CONFIG [ARCH [CROSS_COMPILE [REAL_CC [LLVM]]]]
#
# Lists every kernel C compile command of one configuration without compiling:
#   1. configure (CONFIG is a make target such as defconfig or allmodconfig, or a path
#      to a .config file, which is then completed with olddefconfig);
#   2. "make prepare modules_prepare" for real (generated headers, host tools, objtool);
#   3. "make -k" with ccwrap in log-fail mode: every compile is recorded in OUT.cmds/
#      and refused, so this takes minutes even for allmodconfig.
# The commands are then timed by replay.py.
# Optional environment: KFH_JOBS (default 6), KFH_CONFIG_SET (scripts/config arguments applied
# after configuring), KFH_HOSTCFLAGS_EXTRA (e.g. -Wno-error, for old trees whose host tools
# trip over a new compiler's warnings), KFH_MAKE_EXTRA (extra make arguments).
set -euo pipefail
src=$(readlink -f "$1")
mkdir -p "$2" "$2.cmds"
o=$(readlink -f "$2")
config=$3
arch=${4:-x86_64}
cross=${5:-}
realcc=${6:-${cross}gcc}
llvm=${7:-}
here=$(dirname "$(readlink -f "$0")")
jobs=${KFH_JOBS:-6}
export KFH_REAL_CC=$realcc KFH_LOGDIR=$o.cmds

mk() {
	# Why HOSTCFLAGS/HOSTLDFLAGS: libelf's headers live in ~/kfh/kroot (no root on this
	# machine), and the top Makefile's libelf check uses plain -lelf, not pkg-config.
	make -C "$src" O="$o" ARCH="$arch" ${cross:+CROSS_COMPILE="$cross"} ${llvm:+LLVM="$llvm"} \
		CC="$here/ccwrap" \
		HOSTCFLAGS="-I$KFH/kroot/usr/include ${KFH_HOSTCFLAGS_EXTRA:-}" \
		HOSTLDFLAGS="-L$KFH/kroot/usr/lib/x86_64-linux-gnu" ${KFH_MAKE_EXTRA:-} "$@"
}

if [ -f "$config" ]; then
	cp "$config" "$o/.config"
	KFH_MODE=real mk olddefconfig >"$o.config.log" 2>&1
else
	# shellcheck disable=SC2086 # CONFIG may be several targets, e.g. "defconfig kvm_guest.config"
	KFH_MODE=real mk $config >"$o.config.log" 2>&1
fi
if [ -n "${KFH_CONFIG_SET:-}" ]; then
	# e.g. KFH_CONFIG_SET="-e FAST_HEADERS -d WERROR"
	# shellcheck disable=SC2086
	"$src/scripts/config" --file "$o/.config" $KFH_CONFIG_SET
	KFH_MODE=real mk olddefconfig >>"$o.config.log" 2>&1
fi
echo "enum: configured $config for $arch"
KFH_MODE=real mk -j"$jobs" prepare modules_prepare >"$o.prepare.log" 2>&1 || {
	echo "enum: prepare FAILED, see $o.prepare.log"
	tail -20 "$o.prepare.log"
	exit 1
}
echo "enum: prepare done"
rm -f "$o.cmds"/*.cmd
KFH_MODE=log-fail mk -k -j"$jobs" >"$o.enum.log" 2>&1 || true
echo "enum: recorded $(find "$o.cmds" -name '*.cmd' | wc -l) compile commands in $o.cmds"
