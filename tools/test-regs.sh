#!/bin/bash
# test-regs.sh [PATH/TO/prelude-ok.c]: unit cases for "prelude-ok --regs" (the scan for
# global register variables in preprocessed C). Builds the helper with the host compiler
# and compares its output and exit status with what each case must give. Runs anywhere.
set -u
t=$(mktemp -d) || exit 2
trap 'rm -rf "$t"' EXIT
root=$(cd "$(dirname "$0")/.." && pwd) || exit 2
src=${1:-$root/ktree/scripts/basic/prelude-ok.c}
# The standalone kit has the source in the diff, without a kernel checkout.
if [ "$#" = 0 ] && [ -f "$root/patches/base.diff" ]; then
	(cd "$t" && git apply --include=scripts/basic/prelude-ok.c "$root/patches/base.diff") || exit 2
	src=$t/scripts/basic/prelude-ok.c
fi
cc -Wall -Wextra -O2 -o "$t/prelude-ok" "$src" || exit 2
fails=0; n=0
case_() { # case_ NAME EXPECTED_RC EXPECTED_STDOUT  (input on stdin)
	local name=$1 want_rc=$2 want_out=$3 got rc
	cat >"$t/in.i"
	got=$("$t/prelude-ok" --regs "$t/in.i" 2>/dev/null); rc=$?
	n=$((n + 1))
	if [ "$rc" = "$want_rc" ] && { [ "$want_rc" != 0 ] || [ "$got" = "$want_out" ]; }; then
		echo "ok   $name"
	else
		echo "FAIL $name: rc=$rc (want $want_rc), output: $got"; fails=$((fails + 1))
	fi
}
case_ "nothing to find" 0 "" <<'E'
int x;
static inline int f(register int a) { register long r0 asm("r0") = 1; return a + r0; }
E
case_ "plain" 0 'register unsigned long __prelude_greg_0 asm("rsp");' <<'E'
# 1 "asm.h"
register unsigned long current_stack_pointer asm("rsp");
E
case_ "line marker inside, joined strings, attribute" 0 'register unsigned long __prelude_greg_0 asm(  "rsp" );
register struct thread_info *__prelude_greg_1 __asm__ ("$" "tp") __attribute__((used, unused));' <<'E'
struct thread_info;
register unsigned long current_stack_pointer asm(
# 224 "asm.h"
"rsp"
);
register struct thread_info *ti __asm__ ("$" "tp") __attribute__((used, unused));
E
case_ "local ones in functions, statement expressions and loops are not global" 0 'register long __prelude_greg_0 asm("r13");' <<'E'
static inline int f(int a) { register int z asm("r1"); return ({ register int y asm("r2") = a; y; }); }
void h(void) { for (;;) { register long k asm("r9"); (void)k; } }
register long paca asm("r13");
E
case_ "the word inside strings and character constants" 0 "" <<'E'
char *s = "register int q asm(\"x\"); { ((";
int g(void) { return '{' + '('; }
int register_x, asm_y;
E
case_ "two variables in one declaration: refuse" 1 "" <<'E'
register int a asm("x"), b asm("y");
E
case_ "old-style parameter declaration: refuse" 1 "" <<'E'
int f(a) register int a; { return a; }
E
case_ "no register name: refuse" 1 "" <<'E'
register long nostr asm(R);
E
case_ "initialiser: refuse" 1 "" <<'E'
register long v asm("r1") = 3;
E
case_ "unbalanced braces: refuse" 1 "" <<'E'
int f(void) { return 1;
E
case_ "pragma lines are skipped" 0 'register long __prelude_greg_0 asm("sp");' <<'E'
#pragma GCC diagnostic push
register long sp_ asm("sp");
#pragma GCC diagnostic pop
E
case_ "a word in front of register: refuse" 1 "" <<'E'
volatile register long v asm("r1");
E
case_ "the type in front of register: refuse" 1 "" <<'E'
int x;
unsigned long register v asm("rsp");
E
case_ "function pointer declarator: refuse" 1 "" <<'E'
register void (*fp)(void) asm("r13");
E
case_ "attribute before asm: refuse" 1 "" <<'E'
register unsigned long x __attribute__((aligned(8))) asm("r13");
E
case_ "a stray closing brace hides nothing: refuse" 1 "" <<'E'
}
register long v asm("r1");
{
E
case_ "after a function body and after a struct" 0 'register long __prelude_greg_0 asm("r1");
register long __prelude_greg_1 asm("r2");' <<'E'
struct s { int a; };
register long v asm("r1");
static inline void f(void) { }
register long w asm("r2");
E
echo "test-regs: $n cases, $fails failed"
exit $((fails != 0))
