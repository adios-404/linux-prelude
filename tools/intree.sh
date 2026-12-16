#!/bin/bash
# intree.sh TREE COMMAND...        run COMMAND with the build folder TREE mounted at the
#                                  common path of its chain
# intree.sh --make TREE ARGS...    make O=<common path> ARGS, run that way
# intree.sh --path TREE            print the common path
#
# The two build folders of a chain, out/TAG-base and out/TAG-prel, are both built as
# out/TAG-tree: the name with everything from its last "-" on replaced by "-tree". Each
# command sees its own folder there, through a private mount (bubblewrap; nothing changes
# for other processes, nothing needs root).
# Why: an object can depend on the NAME of its build folder in ways no comparison can
# undo. Seen 12 Dec 2026 on an allmodconfig build with GCC: objects of a profiled
# directory hold the path of their .gcda file, and GCC writes the sanitizer's records
# for string constants in an order that follows a hash of all strings, that path among
# them; 29 of 43 such objects differed between two folders although neither took the
# prelude. With one path for both, what differs comes from the build, not the folder.
# KFH_NO_INTREE=1, a folder name without "-", or no bwrap: the folder is used as it is.
set -euo pipefail
mode=run
case "${1:-}" in --make) mode=make; shift ;; --path) mode=path; shift ;; esac
tree=$1; shift
mkdir -p "$tree"
tree=$(readlink -f "$tree")
base=$(basename "$tree")
fixed=$tree
if [ -z "${KFH_NO_INTREE:-}" ] && command -v bwrap >/dev/null 2>&1; then
	case $base in *-*) fixed=$(dirname "$tree")/${base%-*}-tree ;; esac
fi
if [ "$mode" = path ]; then echo "$fixed"; exit 0; fi
[ "$mode" = make ] && set -- make O="$fixed" "$@"
if [ "$fixed" = "$tree" ]; then exec "$@"; fi
# the mark tells objcmp.py to re-run this folder's saved commands the same way
[ "$mode" = make ] && : >"$tree/.kfh-intree"
mkdir -p "$fixed"
exec bwrap --die-with-parent --dev-bind / / --bind "$tree" "$fixed" -- "$@"
