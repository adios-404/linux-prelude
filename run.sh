#!/bin/bash
# run.sh NEW_DIRECTORY [30-trace|30|23] [--smoke] [--arm64]
# Fetch a pinned kernel and compiler, verify the patched source, then time two builds
# per round. Only a newly created directory is used. No root or service account needed.
# --arm64 builds the arm64 kernel image with the same Clang on this x86_64 machine.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=${1:?usage: run.sh NEW_DIRECTORY [30-trace|30|23] [--smoke] [--arm64]}
variant=${2:-30-trace}
case $variant in
	23) expected=3c5a9a59b302d9cb1b6f10e64b46f6df1b82ad38 ;;
	30) expected=91610ec8950527ea59065ca2b4c20ec40563d0dd ;;
	30-trace) expected=72d10454c1735e03f5a1057d5f4f5a5e5d617645 ;;
	*) echo "Choose 30-trace, 30 or 23" >&2; exit 2 ;;
esac
smoke=; arch=x86_64
for opt in "${@:3}"; do
	case $opt in
		--smoke) smoke=1 ;;
		--arm64) arch=arm64 ;;
		*) echo "usage: run.sh NEW_DIRECTORY [30-trace|30|23] [--smoke] [--arm64]" >&2; exit 2 ;;
	esac
done
if [ "$(uname -sm)" != "Linux x86_64" ]; then echo "Use x86_64 Linux" >&2; exit 2; fi
if [[ "$work" = *[[:space:]]* || "$PWD" = *[[:space:]]* ]]; then echo "Use a directory without spaces" >&2; exit 2; fi
if [ -n "${KFH_LLVM:-}" ] && [[ "$KFH_LLVM" != /* || "$KFH_LLVM" = *[[:space:]]* ]]; then
	echo "KFH_LLVM must be an absolute bin directory without spaces" >&2; exit 2
fi
bwrap --dev-bind / / true || { echo "bubblewrap must support private mounts" >&2; exit 1; }
mkdir -- "$work"
work=$(cd "$work" && pwd)
cd "$work"
if [ -z "${KFH_LLVM:-}" ]; then
	archive=llvm-23.1.7-x86_64.tar.xz
	curl -fsSL --retry 3 --max-time 600 -o "$archive" "https://cdn.kernel.org/pub/tools/llvm/files/$archive"
	echo "2b55a30e714fb04e5e54d4952c14942eec8f1af5885bcd119ef32276d2200d72  $archive" | sha256sum -c -
	tar -xJf "$archive"
	export KFH_LLVM="$work/llvm-23.1.7-x86_64/bin/"
fi
"$KFH_LLVM/clang" --version | tee compiler.txt
grep -Eq 'clang version 23\.1\.7([[:space:]]|$)' compiler.txt || { echo "Expected Clang 23.1.7" >&2; exit 1; }
url=https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
timeout -k 20 900 git clone -q --depth 1 --branch v7.4-rc6 "${KFH_LINUX_URL:-$url}" linux
[ "$(git -C linux rev-parse HEAD)" = 292ac9b693fa0ccb541abb54c60a8507507ce364 ] || exit 1
git -C linux apply --index "$here/patches/base.diff"
if [ "$variant" != 23 ]; then git -C linux apply --index "$here/patches/extra.diff"; fi
if [ "$variant" = 30-trace ]; then git -C linux apply --index "$here/patches/trace.diff"; fi
tree=$(git -C linux write-tree)
[ "$tree" = "$expected" ] || { echo "unexpected source tree $tree" >&2; exit 1; }
git -C linux diff --exit-code --quiet
echo "Linux v7.4-rc6, variant $variant, Git tree $tree, $arch kernel" | tee tree.txt
jobs=${KFH_JOBS:-$(nproc)}
if [ -n "$smoke" ]; then
	set -- --rounds 1 --smoke
else
	set -- --rounds 3
fi
rc=0
python3 "$here/tools/reproduce.py" linux --out evidence --expect-tree "$tree" -j "$jobs" --arch "$arch" "$@" || rc=$?
if [ -d evidence ]; then cp tree.txt evidence/; fi
exit "$rc"
