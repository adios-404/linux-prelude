# s2tc.sh: sourced by the s2* scripts. Sets TC (the make arguments that choose the
# compiler) and ccver (its version line) from KFH_CC (clang, the default, or gcc) and
# KFH_ARCH. Why one place: every script must build with the same toolchain arguments, or
# Kbuild sees a changed compiler and rebuilds everything.
llvm=${KFH_LLVM:-$HOME/kfh/llvm/llvm-23.1.7-x86_64/bin/}
if [ "${KFH_CC:-clang}" = gcc ]; then
	case "${KFH_ARCH:-x86_64}" in
	x86_64) TC=(); ccver=$(gcc --version | head -1) ;;
	arm64) TC=(CROSS_COMPILE=aarch64-linux-gnu-); ccver=$(aarch64-linux-gnu-gcc --version | head -1) ;;
	*) echo "s2tc: no GCC for ${KFH_ARCH}" >&2; exit 2 ;;
	esac
else
	TC=(LLVM="$llvm"); ccver=$("${llvm}clang" --version | head -1)
fi
