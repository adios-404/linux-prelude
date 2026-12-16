#!/bin/bash
# plug-test.sh [DIR...]: does the prelude work in a GCC build with compiler plugins?
# (randstruct, latent_entropy, stack erasing: a plugin changes what the compiler does with
# the headers, and the precompiled header is made with the plugins loaded.)
#
# the development machine's GCC has no plugin headers and there is no root, so the build runs in a
# container made from the official gcc:15 image (which has them) plus the few packages a
# kernel build needs. ~/kfh is mounted at the same path, the container runs as the normal
# user, and the source tree is the frozen copy ~/kfh/linux-est. Two trees, out/pl-base and
# out/pl-prel, the given directories only, then objcmp.py inside the same container (its
# re-runs need the same compiler). The struct-layout seed of the first tree is copied to
# the second, or every object would differ.
#
# The image is built once (kfh-gcc15) and removed at the end, the trees too. Needs about
# 3 GB of disk while it runs; refuses under KFH_PLUG_FLOOR_GB (default 15) free.
# Results on stdout. Run through kfh-run.
set -uo pipefail
cd "$HOME/kfh"
dirs=("$@")
[ ${#dirs[@]} -gt 0 ] || dirs=(kernel/time/ fs/iomap/ drivers/md/ kernel/sched/ mm/)
free=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
[ "$free" -ge "${KFH_PLUG_FLOOR_GB:-15}" ] || { echo "plug-test: only $free GB free"; exit 3; }
had=$(docker images -q gcc:15)
docker build -q -t kfh-gcc15 - <<'EOF' >/dev/null || { echo "plug-test: image build failed"; exit 1; }
FROM gcc:15
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends flex bison bc libelf-dev libmpc-dev libgmp-dev libmpfr-dev python3 cpio kmod >/dev/null && rm -rf /var/lib/apt/lists/*
EOF
cat >tmp/plug-inner.sh <<'EOF'
set -uo pipefail
cd "$HOME/kfh"
src=$HOME/kfh/${KFH_PLUG_SRC:-linux-est5}
b=$HOME/kfh/out/pl-base; p=$HOME/kfh/out/pl-prel
ident=(ARCH=x86_64 KBUILD_BUILD_TIMESTAMP="Thu Jan  1 00:00:00 UTC 2026" KBUILD_BUILD_USER=kfh KBUILD_BUILD_HOST=build)
# Why KFH_PLUG_KCFLAGS: the latent_entropy plugin draws its constants from a random seed
# per compile unless -frandom-seed is given, so without it no object with an __init
# function can be reproduced, and the judge cannot judge it (13 Dec 2026).
kc=(); [ -n "${KFH_PLUG_KCFLAGS:-}" ] && kc=(KCFLAGS="$KFH_PLUG_KCFLAGS")
mk() { local o=$1 pre=$2; shift 2; make -C "$src" O="$o" KBUILD_PRELUDE="$pre" "${ident[@]}" "${kc[@]}" "$@"; }
echo "extra flags: ${KFH_PLUG_KCFLAGS:-none}"
gcc --version | head -1
echo "plugin headers: $(ls "$(gcc -print-file-name=plugin)/include/plugin-version.h" 2>&1)"
for t in "$b:0" "$p:1"; do
	o=${t%%:*}; pre=${t##*:}
	mkdir -p "$o"
	mk "$o" "$pre" defconfig >"$o.config.log" 2>&1
	"$src/scripts/config" --file "$o/.config" -e GCC_PLUGINS -e GCC_PLUGIN_LATENT_ENTROPY -d RANDSTRUCT_NONE -e RANDSTRUCT_FULL -e KSTACK_ERASE
	mk "$o" "$pre" olddefconfig >>"$o.config.log" 2>&1
	if [ "$o" = "$p" ]; then
		# the same struct-layout seed in both trees
		# the rule that writes the seed also writes include/generated/randstruct_hash.h: both
		mkdir -p "$p/scripts/basic" "$p/include/generated"
		cp -p "$b/scripts/basic/randstruct.seed" "$b/scripts/basic/.randstruct.seed.cmd" "$p/scripts/basic/" 2>/dev/null
		cp -p "$b/include/generated/randstruct_hash.h" "$p/include/generated/" 2>/dev/null
	fi
	mk "$o" "$pre" -j6 prepare modules_prepare >"$o.prepare.log" 2>&1 || { echo "prepare failed in $o"; grep -m8 -B3 -A8 -i "error" "$o.prepare.log" | cut -c1-300; exit 1; }
done
echo "config: $(grep -E '^CONFIG_(GCC_PLUGINS|GCC_PLUGIN_LATENT_ENTROPY|RANDSTRUCT_FULL|RANDSTRUCT|KSTACK_ERASE|GCC_PLUGIN_STACKLEAK)=' "$p/.config" | tr '\n' ' ')"
echo "seed equal in both trees: $(cmp -s "$b/scripts/basic/randstruct.seed" "$p/scripts/basic/randstruct.seed" && echo yes || echo NO)"
echo "prelude files: $(ls "$p/include/generated/" | grep '^prelude-' | tr '\n' ' ')"
for t in "$b:0" "$p:1"; do
	o=${t%%:*}; pre=${t##*:}
	mk "$o" "$pre" -j6 "$@" >"$o.build.log" 2>&1 || { echo "BUILD FAILED in $o"; grep -m6 -B3 -A8 "error" "$o.build.log" | cut -c1-300; }
	echo "$(basename "$o"): compiled $(grep -c -E '^  CC( \[M\])? ' "$o.build.log"), warnings $(grep -c -i 'warning:' "$o.build.log")"
done
echo "objects compiled with a plugin in the prelude tree: $(grep -l -e '-fplugin=' $(find "$p" -name '.*.o.cmd') 2>/dev/null | wc -l)"
python3 tools/objcmp.py "$b" "$p" --list "${KFH_PLUG_LIST:-20}" | tee "$p.objcmp.txt"
# Why: the rule throws a failed attempt's messages away; show them for the first few
if [ "${KFH_PLUG_WHY:-0}" -gt 0 ]; then
	echo "why the attempt failed (first ${KFH_PLUG_WHY}):"
	python3 tools/probe/plugwhy.py "$p" $(sed -n 's/^ *fell back: //p' "$p.objcmp.txt" | head -"${KFH_PLUG_WHY}")
fi
mk "$b" 0 -j6 "$@" >"$b.noop.log" 2>&1; mk "$p" 1 -j6 "$@" >"$p.noop.log" 2>&1
echo "no-op build: recompiled normal $(grep -c -E '^  CC( \[M\])? ' "$b.noop.log"), prelude $(grep -c -E '^  CC( \[M\])? | PCH ' "$p.noop.log")"
EOF
docker run --rm --user "$(id -u):$(id -g)" -e HOME="$HOME" -e KFH_PLUG_SRC="${KFH_PLUG_SRC:-linux-est5}" -e KFH_PLUG_KCFLAGS="${KFH_PLUG_KCFLAGS:-}" -e KFH_PLUG_LIST="${KFH_PLUG_LIST:-20}" -e KFH_PLUG_WHY="${KFH_PLUG_WHY:-0}" -e PLUGWHY_GREP="${PLUGWHY_GREP:-}" -v "$HOME/kfh:$HOME/kfh" -w "$HOME/kfh" kfh-gcc15 bash tmp/plug-inner.sh "${dirs[@]}" 2>&1 | cut -c1-420
du -sh out/pl-base out/pl-prel 2>/dev/null | sed 's/^/  /'
rm -rf "$HOME/kfh/out/pl-base" "$HOME/kfh/out/pl-prel" "$HOME"/kfh/out/pl-base.* "$HOME"/kfh/out/pl-prel.*
docker rmi kfh-gcc15 >/dev/null 2>&1
[ -n "$had" ] || docker rmi gcc:15 >/dev/null 2>&1
echo "plug-test: done"
