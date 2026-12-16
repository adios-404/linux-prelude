#!/bin/bash
# s2boot.sh OUT [OUT...]: boot each built kernel (x86_64 bzImage, or arm64 Image with
# KFH_ARCH=arm64) in QEMU with a
# one-program initramfs. The program prints the kernel version, checks that /proc and a
# tmpfs mount work, runs a few fork/exec/pipe/mmap calls, prints "KFH-BOOT-OK" and powers
# off. PASS needs that line and no "Call Trace", "BUG:" or "WARNING:" in the console log.
#
# Why a container: the development machine has no QEMU and no root. QEMU comes from Alpine's package
# repository inside a throw-away alpine:3 container (the image is already on the development machine),
# with /dev/kvm passed in when available. KFH_QEMU_DIRECT=1 uses a host QEMU.
# KFH_QEMU_TCG=1 tests the software emulator even on a host with KVM.
set -euo pipefail
[ "$#" -gt 0 ] || { echo "s2boot: expected at least one build directory" >&2; exit 2; }
work=$(mktemp -d "${KFH_TMP:-/tmp}/kfh-boot-XXXXXX")
trap 'rm -rf "$work"' EXIT
cat >"$work/init.c" <<'EOC'
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

int main(void)
{
	struct utsname u;
	char buf[256] = "";
	int p[2], st = -1, fd;
	char *m;

	mkdir("/proc", 0755);
	mkdir("/t", 0755);
	if (mount("proc", "/proc", "proc", 0, NULL) || mount("tmpfs", "/t", "tmpfs", 0, NULL)) {
		puts("KFH-BOOT-FAIL mount");
		goto out;
	}
	uname(&u);
	fd = open("/proc/version", O_RDONLY);
	if (fd < 0 || read(fd, buf, sizeof(buf) - 1) <= 0) {
		puts("KFH-BOOT-FAIL procfs");
		goto out;
	}
	/* A long compiler version can fill buf before the newline in /proc/version. */
	printf("KFH-VERSION %s\n", buf);
	fd = open("/t/f", O_CREAT | O_RDWR, 0600);
	if (fd < 0 || write(fd, "x", 1) != 1) {
		puts("KFH-BOOT-FAIL tmpfs");
		goto out;
	}
	m = mmap(NULL, 1 << 20, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (m == MAP_FAILED) {
		puts("KFH-BOOT-FAIL mmap");
		goto out;
	}
	memset(m, 7, 1 << 20);
	if (pipe(p)) {
		puts("KFH-BOOT-FAIL pipe");
		goto out;
	}
	if (!fork()) {
		_exit(write(p[1], "ok", 2) == 2 ? 42 : 1);
	}
	wait(&st);
	if (!WIFEXITED(st) || WEXITSTATUS(st) != 42 || read(p[0], buf, 2) != 2 ||
	    memcmp(buf, "ok", 2)) {
		puts("KFH-BOOT-FAIL fork");
		goto out;
	}
	printf("KFH-BOOT-OK %s %s\n", u.release, u.version);
out:
	fflush(stdout);
	sync();
	reboot(RB_POWER_OFF);
	return 0;
}
EOC
arch=${KFH_ARCH:-x86_64}
llvm=${KFH_LLVM:-$HOME/kfh/llvm/llvm-23.1.7-x86_64/bin}
device=()
if [ "$arch" = x86_64 ]; then
	gcc -static -O2 -o "$work/init" "$work/init.c"
	image=arch/x86/boot/bzImage
	if [ "${KFH_QEMU_TCG:-0}" != 1 ] && [ -c /dev/kvm ] && {
		[ -z "${KFH_QEMU_DIRECT:-}" ] || { [ -r /dev/kvm ] && [ -w /dev/kvm ]; }
	}; then
		qemu='qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 1G'
		device=(--device /dev/kvm)
	else
		qemu='qemu-system-x86_64 -accel tcg -cpu max -smp 2 -m 1G'
	fi
	pkg="qemu-system-x86_64"; console=ttyS0; limit=300
else
	# Why a second, smaller program: there is no arm64 C library on this machine, so the
	# arm64 init is built without one: it writes its marker with a raw system call and
	# powers the machine off. No KVM for a foreign architecture: QEMU emulates (slow).
	cat >"$work/init64.c" <<'EOC'
static long sys(long n, long a, long b, long c, long d)
{
	register long x8 __asm__("x8") = n;
	register long x0 __asm__("x0") = a;
	register long x1 __asm__("x1") = b;
	register long x2 __asm__("x2") = c;
	register long x3 __asm__("x3") = d;

	__asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3) : "memory");
	return x0;
}

void _start(void)
{
	static const char ok[] = "KFH-VERSION (see the kernel's own first line)\nKFH-BOOT-OK arm64\n";

	sys(64, 1, (long)ok, sizeof(ok) - 1, 0);		/* write */
	sys(81, 0, 0, 0, 0);					/* sync */
	sys(142, 0xfee1dead, 672274793, 0x4321fedc, 0);		/* reboot: power off */
	for (;;)
		;
}
EOC
	"$llvm/clang" --target=aarch64-linux-gnu -O2 -static -nostdlib -ffreestanding -fno-stack-protector \
		-fuse-ld=lld -o "$work/init" "$work/init64.c"
	image=arch/arm64/boot/Image
	qemu='qemu-system-aarch64 -M virt -cpu cortex-a72 -smp 2 -m 1G'
	pkg="qemu-system-aarch64"; console=ttyAMA0; limit=900
fi
(cd "$work" && echo init | cpio -o -H newc --quiet >initrd.cpio)
echo "s2boot: $qemu"
rc=0
for out in "$@"; do
	out=$(readlink -f "$out")
	cp "$out/$image" "$work/kernel"
	log=$out.boot.log
	status=0
	if [ -n "${KFH_QEMU_DIRECT:-}" ]; then
		# a machine that has QEMU installed (a rented or CI machine): no container
		# shellcheck disable=SC2086
		timeout -k 15 "$limit" $qemu -nographic -no-reboot -kernel "$work/kernel" -initrd "$work/initrd.cpio" \
			-append "console=$console rdinit=/init panic=-1 loglevel=7" >"$log" 2>&1 </dev/null || status=$?
	elif docker image inspect kfh-qemu >/dev/null 2>&1; then
		# A local image with QEMU already in it (made once: alpine:3 plus its two QEMU
		# packages). Why: installing QEMU from the network at every boot hung both chains
		# for an hour and a half on 13 Dec 2026 when Alpine's server stalled, and the
		# time limit did not bite: the shell is process 1 of the container and ignores
		# the signal. --init gives the container a process 1 that passes it on, and
		# "timeout -k" kills what is still there.
		timeout -k 15 "$limit" docker run --rm --init ${device[@]+"${device[@]}"} -v "$work:/k:ro" -e QEMU="$qemu" -e CONSOLE="$console" kfh-qemu sh -c '
			$QEMU -nographic -no-reboot -kernel /k/kernel -initrd /k/initrd.cpio \
				-append "console=$CONSOLE rdinit=/init panic=-1 loglevel=7"' >"$log" 2>&1 </dev/null || status=$?
	else
		timeout -k 15 "$limit" docker run --rm --init ${device[@]+"${device[@]}"} -v "$work:/k:ro" -e QEMU="$qemu" -e PKG="$pkg" -e CONSOLE="$console" alpine:3 sh -c '
			timeout 120 apk add --no-cache $PKG >/dev/null 2>&1 || { echo "apk failed"; exit 9; }
			$QEMU -nographic -no-reboot -kernel /k/kernel -initrd /k/initrd.cpio \
				-append "console=$CONSOLE rdinit=/init panic=-1 loglevel=7"' >"$log" 2>&1 </dev/null || status=$?
	fi
	if [ "$status" = 0 ] && grep -aq '^KFH-BOOT-OK ' "$log" && ! grep -aqE 'Call Trace|BUG:|WARNING:|KFH-BOOT-FAIL|Kernel panic' "$log"; then
		echo "PASS boot $out: $(grep -a -m1 'Linux version' "$log" | tr -d '\r' | sed -E 's/^.*(Linux version [^ ]+).*$/\1/'); $(grep -a 'KFH-BOOT-OK' "$log" | tr -d '\r' | cut -c1-60); console lines: $(wc -l <"$log")"
	else
		echo "FAIL boot $out: status=$status, see $log"; tail -5 "$log" | cut -c1-200; rc=1
	fi
	grep -a -v -E '^\[ *[0-9.]+\] (tsc|clocksource|Calibrating|smpboot|.*MHz|random|.*bogomips|rcu|Freeing|Memory:|.*BogoMIPS)' "$log" | sed -E 's/^\[ *[0-9.]+\] //' | tr -d '\r' >"$log.norm" || true
done
exit $rc
