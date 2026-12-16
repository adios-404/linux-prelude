#!/usr/bin/env python3
"""test-asmcmp.py: cases for asmcmp.py, most of them pairs that must NOT pass as equal
(from the review of 12 Dec 2026). Runs anywhere; prints one line per case."""
import os
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from asmcmp import asm_equal  # noqa: E402

F = "\t.text\n\t.p2align 4\n\t.type\t{n}, @function\n{n}:\n{body}\n\t.size\t{n}, .-{n}\n"
G = "\t.text\n\t.p2align 4\n\t.globl\t{n}\n\t.type\t{n}, @function\n{n}:\n{body}\n\t.size\t{n}, .-{n}\n"


def fn(n, body, glob=False):
    return (G if glob else F).format(n=n, body=body)


def IC(n):
    return f"\t.section\t.initcall6.init,\"aw\"\n\t.type\t{n}, @object\n\t.size\t{n}, 8\n{n}:\n\t.quad\tfoo_{n}\n"


def VAR(n, v):
    return f"\t.data\n\t.type\t{n}, @object\n\t.size\t{n}, 4\n{n}:\n\t.long\t{v}\n"


def PFE(n, k, to=None, pad=4):
    to = k if to is None else to
    return (f"\t.p2align 4\n\t.globl\t{n}\n\t.section\t__patchable_function_entries,\"awo\",@progbits,{n}\n\t.align 8\n"
            f"\t.quad\t.LPFE{to}\n\t.text\n.LPFE{k}:\n" + "\tnop\n" * pad + f"\t.type\t{n}, @function\n{n}:\n\tcall\tx_{n}\n\t.size\t{n}, .-{n}\n")


def COLD(n, first):
    sec = "\t.section\t.text.unlikely" + (",\"ax\",@progbits" if first else "") + "\n"
    return f"{sec}.LCOLDB{n}:\n\t.text\n.LHOTB{n}:\n" + fn(n, f"\tcall\tx_{n}", True) + f"\t.section\t.text.unlikely\n.LCOLDE{n}:\n\t.text\n.LHOTE{n}:\n"


def RAW(n):
    """A function that stays in whatever section the assembler is in."""
    return f"\t.globl\t{n}\n\t.type\t{n}, @function\n{n}:\n\tret\n\t.size\t{n}, .-{n}\n"


def ASAN(vars_, swap_names=False, size=4):
    """Local variables with counter digits in their names, and the sanitizer's list of
    them: for each a name string and a record of eight words."""
    out, recs = "", ""
    names = [n for n, _ in vars_]
    if swap_names:
        names = names[::-1]
    for k, (n, v) in enumerate(vars_):
        out += f"\t.data\n\t.type\t{n}, @object\n\t.size\t{n}, 4\n{n}:\n\t.long\t{v}\n"
        out += f"\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC{k + 3}:\n\t.string\t\"{names[k]}\"\n"
        recs += f"\t.quad\t{n}\n\t.quad\t{size if k else 4}\n\t.quad\t64\n\t.quad\t.LC{k + 3}\n\t.quad\t0\n\t.quad\t0\n\t.quad\t0\n\t.quad\t0\n"
    return out + "\t.data\n\t.align 32\n\t.type\t.LASAN0, @object\n\t.size\t.LASAN0, 128\n.LASAN0:\n" + recs + fn("ctor", "\tmovq\t$.LASAN0, %rdi\n\tcall\t__asan_register_globals", True)


def PTR(n, other, v):
    return f"\t.data\n\t.type\t{n}, @object\n\t.size\t{n}, 16\n{n}:\n\t.quad\t{other}\n\t.quad\t{v}\n"


def ENT(n, sec, v):
    return fn(n, f"\t.pushsection {sec},\"a\"\n\t.long {v}\n\t.popsection\n\tret", True)


STR2 = '\t.section\t.rodata.str1.1,"aMS",@progbits,1\n.LC0:\n\t.string\t"q"\n.LC1:\n\t.string\t"q"\n'


def ALIST(body):
    return "\t.data\n\t.align 32\n\t.type\t.LASAN0, @object\n\t.size\t.LASAN0, 130\n.LASAN0:\n" + body


def K(n, v):
    """A local constant in .rodata (GCC merges two equal ones into one and an alias)."""
    return f"\t.section\t.rodata\n\t.type\t{n}, @object\n\t.size\t{n}, 4\n{n}:\n\t.long\t{v}\n"


def D(n, body):
    """A data piece in .data, then lines of its own."""
    return f"\t.data\n\t.type {n},@object\n\t.size {n},4\n{n}:\n\t.long 0\n{body}"


NEST = "\t.macro\tIN v\n\t.set\tx,\\v\n\t.endm\n\t.macro\tOUT v\n\tIN \\v\n\t.endm\n"
MACRO = "\t.macro\tSETX v\n\t.set\tx,\\v\n\t.endm\n"
IRP = "#APP\n\t.irp\tnum,0,1,2\n\t.equ\t.L__gpr_num_x\\num, \\num\n\t.endr\n#NO_APP\n"


def QUADS(start):
    return "".join(f"\t.quad\t{n}\n" for n in range(start, start + 8))


CASES = [
    ("identical", "same", fn("f", "\tret"), fn("f", "\tret")),
    ("two functions in another order", "reorder",
     fn("f", "\tret", True) + fn("g", "\tnop", True), fn("g", "\tnop", True) + fn("f", "\tret", True)),
    ("a static function in another section", "differ",
     "\t.text\n\t.type\tf, @function\nf:\n\tret\n\t.size\tf, .-f\n\t.section\t.rodata\nd:\n\t.long\t1\n",
     "\t.section\t.init.text,\"ax\",@progbits\n\t.type\tf, @function\nf:\n\tret\n\t.size\tf, .-f\n\t.section\t.rodata\nd:\n\t.long\t1\n"),
    ("data after .popsection in another outer section", "differ",
     "\t.text\n\t.pushsection .x\n\t.long 1\n\t.popsection\ny:\n\t.long 5\n",
     "\t.data\n\t.pushsection .x\n\t.long 1\n\t.popsection\ny:\n\t.long 5\n"),
    ("digits inside a string constant", "differ",
     "\t.section\t.rodata\ns:\n\t.string\t\"mask_1\"\n", "\t.section\t.rodata\ns:\n\t.string\t\"mask_2\"\n"),
    ("local name with other counter digits, same content", "reorder",
     "\t.data\n\t.type\t__UNIQUE_ID_x_12, @object\n__UNIQUE_ID_x_12:\n\t.quad\tfoo\n" + fn("g", "\tmovq\t__UNIQUE_ID_x_12(%rip), %rax", True),
     "\t.data\n\t.type\t__UNIQUE_ID_x_45, @object\n__UNIQUE_ID_x_45:\n\t.quad\tfoo\n" + fn("g", "\tmovq\t__UNIQUE_ID_x_45(%rip), %rax", True)),
    ("two local functions that differ in digits swap bodies, caller unchanged", "differ",
     fn("f_1", "\tret") + fn("f_2", "\tnop") + fn("g", "\tcall\tf_1", True),
     fn("f_1", "\tnop") + fn("f_2", "\tret") + fn("g", "\tcall\tf_1", True)),
    ("the caller switches to the other local function", "differ",
     fn("f_1", "\tret") + fn("f_2", "\tnop") + fn("g", "\tcall\tf_1", True),
     fn("f_1", "\tret") + fn("f_2", "\tnop") + fn("g", "\tcall\tf_2", True)),
    ("a call to another undefined function that differs in digits", "differ",
     fn("g", "\tcall\tcrc_1", True), fn("g", "\tcall\tcrc_2", True)),
    ("global functions that differ in digits swap bodies", "differ",
     fn("f_1", "\tret", True) + fn("f_2", "\tnop", True), fn("f_1", "\tnop", True) + fn("f_2", "\tret", True)),
    ("alignment moves from one data label to another", "differ",
     "\t.data\n\t.p2align 4\na:\n\t.long 1\n\t.p2align 2\nb:\n\t.long 2\n",
     "\t.data\n\t.p2align 2\na:\n\t.long 1\n\t.p2align 4\nb:\n\t.long 2\n"),
    ("reference to a numeric label of another piece", "differ",
     "\t.data\n9:\n\t.long 0\n8:\n\t.long 0\nx:\n\t.long 9b\n", "\t.data\n9:\n\t.long 0\n8:\n\t.long 0\nx:\n\t.long 8b\n"),
    ("numeric labels renumbered inside a function", "reorder",
     fn("g", "\t360: nop\n\t.pushsection .discard.annotate_insn\n\t.long 360b - .\n\t.popsection", True) + fn("h", "\tret", True),
     fn("h", "\tret", True) + fn("g", "\t494: nop\n\t.pushsection .discard.annotate_insn\n\t.long 494b - .\n\t.popsection", True)),
    ("compiler labels renumbered, constant by content", "reorder",
     "\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC0:\n\t.string\t\"a\"\n.LC1:\n\t.string\t\"b\"\n" + fn("g", "\tmovq\t$.LC1, %rdi\n.L3:\n\tjmp\t.L3", True),
     "\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC5:\n\t.string\t\"b\"\n.LC7:\n\t.string\t\"a\"\n" + fn("g", "\tmovq\t$.LC5, %rdi\n.L9:\n\tjmp\t.L9", True)),
    ("the function uses the other string constant", "differ",
     "\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC0:\n\t.string\t\"a\"\n.LC1:\n\t.string\t\"b\"\n" + fn("g", "\tmovq\t$.LC1, %rdi", True),
     "\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC0:\n\t.string\t\"a\"\n.LC1:\n\t.string\t\"b\"\n" + fn("g", "\tmovq\t$.LC0, %rdi", True)),
    ("the same lines in another order inside a function", "shuffle",
     fn("g", "\tmovl\t$8, %r8d\n\tleaq\t32(%rsp), %rcx\n\tcall\text", True),
     fn("g", "\tleaq\t32(%rsp), %rcx\n\tmovl\t$8, %r8d\n\tcall\text", True)),
    ("an operand changed", "differ", fn("g", "\tmovl\t$8, %r8d", True), fn("g", "\tmovl\t$9, %r8d", True)),
    ("a function missing", "differ", fn("f", "\tret", True) + fn("g", "\tnop", True), fn("f", "\tret", True)),
    ("a function twice against once", "differ", fn("f", "\tret") + fn("g", "\tnop", True), fn("g", "\tnop", True)),
    ("a .globl line lost", "differ", fn("f", "\tret", True), fn("f", "\tret", False)),
    # from the second review (12 Dec 2026, evening)
    ("two entries of .initcall6.init in another order", "differ",
     IC("__initcall_a6") + IC("__initcall_b6"), IC("__initcall_b6") + IC("__initcall_a6")),
    ("two variables of .data in another order", "reorder",
     VAR("x", 1) + VAR("y", 2), VAR("y", 2) + VAR("x", 1)),
    ("push $1b: the label of its own function, or the one of another", "differ",
     fn("g", "\t1: nop\n\tpush\t$1b\n\tret", True) + fn("h", "\t1: nop\n\tret", True),
     fn("h", "\t1: nop\n\tret", True) + fn("g", "\t2: nop\n\tpush\t$1b\n\tret", True)),
    ("two equal local counters: each function its own, or both share one", "differ",
     VAR("c.0", 5) + VAR("c.1", 5) + fn("f", "\tmovl\tc.0(%rip), %eax", True) + fn("g", "\tmovl\tc.1(%rip), %eax", True),
     VAR("c.0", 5) + VAR("c.1", 5) + fn("f", "\tmovl\tc.0(%rip), %eax", True) + fn("g", "\tmovl\tc.0(%rip), %eax", True)),
    ("two equal local counters, renumbered and defined in the other order", "reorder",
     VAR("c.0", 5) + VAR("c.1", 5) + fn("f", "\tmovl\tc.0(%rip), %eax", True) + fn("g", "\tmovl\tc.1(%rip), %eax", True),
     VAR("c.7", 5) + VAR("c.4", 5) + fn("g", "\tmovl\tc.7(%rip), %eax", True) + fn("f", "\tmovl\tc.4(%rip), %eax", True)),
    ("data after an alignment moves to another label", "differ",
     "\t.data\ntbl:\n\t.long\t1\n\t.p2align 3\n\t.quad\t2\nother:\n\t.long\t3\n",
     "\t.data\ntbl:\n\t.long\t1\nother:\n\t.long\t3\n\t.p2align 3\n\t.quad\t2\n"),
    ("a byte that is not UTF-8 inside a string", "differ",
     b'\t.section\t.rodata\ns:\n\t.string\t"a\xffb"\n', b'\t.section\t.rodata\ns:\n\t.string\t"a\xfeb"\n'),
    ("a carriage return against a line feed", "differ",
     b'\t.section\t.rodata\ns:\n\t.long 1 # a\rb\n', b'\t.section\t.rodata\ns:\n\t.long 1 # a\nb\n'),
    ("a function leaves the assembler in another section: what follows is there", "differ",
     fn("f", "\tnop\n\t.section .foo,\"a\"\n\tret", True) + "x:\n\t.long 1\n" + "\t.text\n",
     "\t.text\nx:\n\t.long 1\n" + fn("f", "\tnop\n\t.section .foo,\"a\"\n\tret", True)),
    ("file-level assembly in .text: two labels change places", "differ",
     "\t.text\na:\n\tnop\nb:\n\tret\n", "\t.text\nb:\n\tret\na:\n\tnop\n"),
    ("a zero-initialised static (.local/.comm) with other counter digits", "reorder",
     "\t.local\tc.0\n\t.comm\tc.0,4,4\n" + fn("f", "\tmovl\tc.0(%rip), %eax", True),
     "\t.local\tc.3\n\t.comm\tc.3,4,4\n" + fn("f", "\tmovl\tc.3(%rip), %eax", True)),
    ("a zero-initialised static of another size", "differ",
     "\t.local\tc.0\n\t.comm\tc.0,4,4\n" + fn("f", "\tmovl\tc.0(%rip), %eax", True),
     "\t.local\tc.0\n\t.comm\tc.0,8,4\n" + fn("f", "\tmovl\tc.0(%rip), %eax", True)),
    (".ident ends up after another function", "reorder",
     fn("f", "\tret", True) + fn("g", "\tnop", True) + '\t.ident\t"GCC"\n',
     fn("g", "\tnop", True) + fn("f", "\tret", True) + '\t.ident\t"GCC"\n'),
    # patchable function entries: GCC writes the table entry and the padding in front of
    # the function; they belong to it
    ("functions with patchable entries in another order", "reorder", PFE("f", 1) + PFE("g", 2), PFE("g", 2) + PFE("f", 1)),
    ("the same with other label numbers", "reorder", PFE("f", 1) + PFE("g", 2), PFE("g", 7) + PFE("f", 9)),
    ("a patchable entry that points at the padding of the other function", "differ",
     PFE("f", 1) + PFE("g", 2), PFE("f", 1, 2) + PFE("g", 2, 1)),
    ("one function loses a nop of its padding", "differ", PFE("f", 1) + PFE("g", 2), PFE("f", 1) + PFE("g", 2, pad=3)),
    ("the long form of a .section line moves with the function that comes first", "reorder",
     COLD("f", True) + COLD("g", False), COLD("g", True) + COLD("f", False)),
    ("a section declared with other flags", "differ",
     "\t.section\t.foo,\"aw\",@progbits\nx:\n\t.long 1\n" + fn("f", "\tret", True),
     "\t.section\t.foo,\"a\",@progbits\nx:\n\t.long 1\n" + fn("f", "\tnop", True)),
    ("a .text line in front of a function only because of what came before it", "reorder",
     VAR("x", 1) + "\t.text\n" + PFE("f", 1) + PFE("g", 2), VAR("x", 1) + "\t.text\n" + PFE("g", 2) + PFE("f", 1)),
    ("the alignment in front of a function is in another section", "differ",
     "\t.text\n" + PFE("f", 1), "\t.data\n" + PFE("f", 1)),
    ("several statements on a line: the section is back where it was afterwards", "reorder",
     fn("f", "1:\tnop\n\t.pushsection .discard.x,\"M\",@progbits,8; .long 1b - .; .popsection\n\tret", True) + VAR("x", 1) + fn("g", "\tnop", True),
     fn("g", "\tnop", True) + fn("f", "1:\tnop\n\t.pushsection .discard.x,\"M\",@progbits,8; .long 1b - .; .popsection\n\tret", True) + VAR("x", 1)),
    ("a local function with two lines exchanged, and its caller", "shuffle",
     fn("h.part.0", "\tmovq\t%r8, %r9\n\tleaq\t3(%rbp), %rax\n\tret") + fn("g", "\tcall\th.part.0", True),
     fn("h.part.0", "\tleaq\t3(%rbp), %rax\n\tmovq\t%r8, %r9\n\tret") + fn("g", "\tcall\th.part.0", True)),
    ("a local function with a line changed, and its caller", "differ",
     fn("h.part.0", "\tmovq\t%r8, %r9\n\tleaq\t3(%rbp), %rax\n\tret") + fn("g", "\tcall\th.part.0", True),
     fn("h.part.0", "\tmovq\t%r8, %r9\n\tleaq\t4(%rbp), %rax\n\tret") + fn("g", "\tcall\th.part.0", True)),
    # from the third review (12 Dec 2026, 19:10)
    (".set between functions gives the same name another value", "differ",
     "\t.text\n\t.set v,1\n" + fn("f", "\tmovl $v, %eax", True) + "\t.set v,2\n" + fn("g", "\tmovl $v, %eax", True),
     "\t.text\n\t.set v,2\n" + fn("f", "\tmovl $v, %eax", True) + "\t.set v,1\n" + fn("g", "\tmovl $v, %eax", True)),
    ("the assembler syntax is switched in front of another function", "differ",
     "\t.text\n\t.att_syntax\n" + fn("f", "\tmov eax, ebx", True) + "\t.intel_syntax noprefix\n" + fn("g", "\tmov eax, ebx", True),
     "\t.text\n\t.intel_syntax noprefix\n" + fn("f", "\tmov eax, ebx", True) + "\t.att_syntax\n" + fn("g", "\tmov eax, ebx", True)),
    ("two labels change subsections of .text", "differ",
     "\t.text 1\nlblA:\n\tnop\n\t.text 0\nlblB:\n\tnop\n", "\t.text 0\nlblA:\n\tnop\n\t.text 1\nlblB:\n\tnop\n"),
    ("file-level code falls into another function", "differ",
     "\t.text\nlbl:\n\tnop\n" + fn("f", "\tret", True) + fn("g", "\tret", True),
     "\t.text\n" + fn("f", "\tret", True) + "lbl:\n\tnop\n" + fn("g", "\tret", True)),
    ("a distance between two labels of .data, and the labels change places", "differ",
     "\t.data\nx:\n\t.long 0\ny:\n\t.long y-x\n", "\t.data\ny:\n\t.long y-x\nx:\n\t.long 0\n"),
    ("two sections of one name (unique): the variables change sections", "differ",
     '\t.section .foo,"a",@progbits,unique,0\nx:\n\t.long 1\n\t.section .foo,"a",@progbits,unique,1\ny:\n\t.long 2\n',
     '\t.section .foo,"a",@progbits,unique,0\ny:\n\t.long 2\n\t.section .foo,"a",@progbits,unique,1\nx:\n\t.long 1\n'),
    ("two comdat groups: the functions change groups", "differ",
     '\t.section .text.q,"axG",@progbits,A,comdat\n' + RAW("p") + '\t.section .text.q,"axG",@progbits,B,comdat\n' + RAW("q"),
     '\t.section .text.q,"axG",@progbits,B,comdat\n' + RAW("p") + '\t.section .text.q,"axG",@progbits,A,comdat\n' + RAW("q")),
    ("two comdat groups in another order, each function in its own", "reorder",
     '\t.section .text.q,"axG",@progbits,A,comdat\n' + RAW("p") + '\t.section .text.q,"axG",@progbits,B,comdat\n' + RAW("q"),
     '\t.section .text.q,"axG",@progbits,B,comdat\n' + RAW("q") + '\t.section .text.q,"axG",@progbits,A,comdat\n' + RAW("p")),
    ("a comdat group named after another global", "differ",
     '\t.section .text.q,"axG",@progbits,g_1,comdat\n' + RAW("p"), '\t.section .text.q,"axG",@progbits,g_2,comdat\n' + RAW("p")),
    ("functions that write entries to .initcall6.init, in another order", "differ",
     "\t.text\n" + ENT("f", ".initcall6.init", 1) + ENT("g", ".initcall6.init", 2), "\t.text\n" + ENT("g", ".initcall6.init", 2) + ENT("f", ".initcall6.init", 1)),
    ("functions that write entries to __bug_table, in another order", "reorder",
     "\t.text\n" + ENT("f", "__bug_table", 1) + ENT("g", "__bug_table", 2), "\t.text\n" + ENT("g", "__bug_table", 2) + ENT("f", "__bug_table", 1)),
    ("a common symbol (.comm without .local) with another name", "differ", "\t.comm foo_1,4,4\n", "\t.comm foo_2,4,4\n"),
    (".globl on a line with other statements: a global with another name", "differ",
     "\t.data\n\t.pushsection .data; .globl foo_1; .popsection\nfoo_1:\n\t.long 1\n",
     "\t.data\n\t.pushsection .data; .globl foo_2; .popsection\nfoo_2:\n\t.long 1\n"),
    ("two .ident lines in another order", "differ", '\t.ident "a"\n\t.ident "b"\n', '\t.ident "b"\n\t.ident "a"\n'),
    (".previous and an explicit .text lead to the same place", "reorder",
     "\t.text\n\t.section .a,\"a\"\nx:\n\t.long 1\n\t.previous\ny:\n\tnop\n", "\t.text\n\t.section .a,\"a\"\nx:\n\t.long 1\n\t.text\ny:\n\tnop\n"),
    ("a subsection inside a function, section back afterwards: functions in another order", "reorder",
     fn("f", "\t661:\n\tnop\n\t.subsection 1\n\t663:\n\tret\n\t.previous\n\tret", True) + VAR("x", 1) + fn("g", "\tnop", True),
     fn("g", "\tnop", True) + fn("f", "\t661:\n\tnop\n\t.subsection 1\n\t663:\n\tret\n\t.previous\n\tret", True) + VAR("x", 1)),
    ("the compiler's #APP / #NO_APP marks at the top, in front of another function", "reorder",
     "\t.text\n#APP\n\t.section\t.initcall4.init, \"a\"\nic:\n\t.long\tf - .\n\t.previous\n#NO_APP\n" + fn("f", "\tret", True) + fn("g", "\tnop", True),
     "\t.text\n#APP\n\t.section\t.initcall4.init, \"a\"\nic:\n\t.long\tf - .\n\t.previous\n#NO_APP\n" + fn("g", "\tnop", True) + fn("f", "\tret", True)),
    # what GCC's address sanitizer writes (allmodconfig, 12 Dec 2026)
    ("the sanitizer's name string of a variable with other counter digits", "reorder",
     ASAN([("__UNIQUE_ID_x_12", 5)]), ASAN([("__UNIQUE_ID_x_45", 5)])),
    ("the sanitizer's name string names another variable", "differ",
     ASAN([("__UNIQUE_ID_x_12", 5), ("__UNIQUE_ID_y_13", 6)]), ASAN([("__UNIQUE_ID_x_12", 5), ("__UNIQUE_ID_y_13", 6)], swap_names=True)),
    ("the sanitizer's list of variables in another order", "reorder",
     ASAN([("__UNIQUE_ID_x_12", 5), ("__UNIQUE_ID_y_13", 6)]), ASAN([("__UNIQUE_ID_y_13", 6), ("__UNIQUE_ID_x_12", 5)])),
    ("the sanitizer's list: one variable with another size", "differ",
     ASAN([("__UNIQUE_ID_x_12", 5), ("__UNIQUE_ID_y_13", 6)]), ASAN([("__UNIQUE_ID_x_12", 5), ("__UNIQUE_ID_y_13", 6)], size=8)),
    ("a string that only looks like a counter name but names no symbol", "differ",
     "\t.section\t.rodata\ns:\n\t.string\t\"__UNIQUE_ID_q_1\"\n", "\t.section\t.rodata\ns:\n\t.string\t\"__UNIQUE_ID_q_2\"\n"),
    ("numeric labels: one file reuses a number where the other has two", "reorder",
     fn("f", "\t7:\tnop\n\t.long 7b - .\n\t9:\tnop\n\t.long 9b - .\n\t7:\tret\n\t.long 7b - .", True) + fn("g", "\tnop", True),
     fn("g", "\tnop", True) + fn("f", "\t7:\tnop\n\t.long 7b - .\n\t8:\tnop\n\t.long 8b - .\n\t9:\tret\n\t.long 9b - .", True)),
    ("numeric labels: a reference means another definition", "differ",
     fn("f", "\t7:\tnop\n\t8:\tnop\n\t.long 7b - .", True) + fn("g", "\tnop", True),
     fn("g", "\tnop", True) + fn("f", "\t7:\tnop\n\t8:\tnop\n\t.long 8b - .", True)),
    ("numeric labels: forward against backward", "differ",
     fn("f", "\t7:\tnop\n\tjmp 7b\n\t7:\tret", True) + fn("g", "\tnop", True),
     fn("g", "\tnop", True) + fn("f", "\t7:\tnop\n\tjmp 7f\n\t7:\tret", True)),
    ("two local variables that point at each other, renumbered and in the other order", "reorder",
     PTR("a_1", "b_2", 1) + PTR("b_2", "a_1", 2) + fn("f", "\tmovq\ta_1(%rip), %rax", True),
     PTR("b_7", "a_5", 2) + PTR("a_5", "b_7", 1) + fn("f", "\tmovq\ta_5(%rip), %rax", True)),
    ("two local variables that point at each other: one holds another value", "differ",
     PTR("a_1", "b_2", 1) + PTR("b_2", "a_1", 2) + fn("f", "\tmovq\ta_1(%rip), %rax", True),
     PTR("b_7", "a_5", 3) + PTR("a_5", "b_7", 1) + fn("f", "\tmovq\ta_5(%rip), %rax", True)),
    ("two local variables that point at each other: the function reads the other one", "differ",
     PTR("a_1", "b_2", 1) + PTR("b_2", "a_1", 2) + fn("f", "\tmovq\ta_1(%rip), %rax", True),
     PTR("b_7", "a_5", 2) + PTR("a_5", "b_7", 1) + fn("f", "\tmovq\tb_7(%rip), %rax", True)),
    # from the fourth review (12 Dec 2026, night)
    ("a number and a colon inside a message string", "differ",
     '\t.section\t.rodata\nmsg:\n\t.string\t"CPU 0: bad"\n', '\t.section\t.rodata\nmsg:\n\t.string\t"CPU 1: bad"\n'),
    ("a number inside a message string, two digits", "differ",
     '\t.section\t.rodata\nmsg:\n\t.string\t"error 12: disk"\n', '\t.section\t.rodata\nmsg:\n\t.string\t"error 99: disk"\n'),
    ("a string that spells a compiler label without the star is text", "differ",
     STR2 + '\t.section\t.rodata\nmsg:\n\t.string\t".LC0"\n', STR2 + '\t.section\t.rodata\nmsg:\n\t.string\t".LC1"\n'),
    ("two rings of three alike variables against one ring of six", "differ",
     "".join(PTR(f"v_{a}", f"v_{b}", 7) for a, b in ((1, 2), (2, 3), (3, 1), (4, 5), (5, 6), (6, 4))),
     "".join(PTR(f"v_{a}", f"v_{b}", 7) for a, b in ((1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 1)))),
    ("a jump to a numeric label of another function, functions in another order", "differ",
     fn("p", "\t1: nop\n\tret", True) + fn("q", "\tjmp 1b", True) + fn("r", "\t1: int3\n\tret", True),
     fn("r", "\t1: int3\n\tret", True) + fn("q", "\tjmp 1b", True) + fn("p", "\t1: nop\n\tret", True)),
    ("data refers to the numeric label of another variable, numbers exchanged", "differ",
     "\t.data\nP:\n7:\n\t.long 0\nQ:\n8:\n\t.long 5\nx:\n\t.long 7b\n", "\t.data\nP:\n8:\n\t.long 0\nQ:\n7:\n\t.long 5\nx:\n\t.long 7b\n"),
    ("the sanitizer's list with padding between the records against padding after them", "differ",
     ALIST(QUADS(10) + "\t.zero 2\n" + QUADS(20)), ALIST(QUADS(10) + QUADS(20) + "\t.zero 2\n")),
    ("the sanitizer's list with a byte between the records against a byte before them", "differ",
     ALIST(QUADS(10) + "\t.byte 1\n" + QUADS(20)), ALIST("\t.byte 1\n" + QUADS(10) + QUADS(20))),
    ("the sanitizer's list: two records exchanged (control: still a collection)", "reorder",
     ALIST(QUADS(10) + QUADS(20)), ALIST(QUADS(20) + QUADS(10))),
    ("an alignment before a label against the same alignment after it", "differ",
     "\t.data\npre:\n\t.byte 1\n\t.p2align 4\na:\n\t.long 1\n", "\t.data\npre:\n\t.byte 1\na:\n\t.p2align 4\n\t.long 1\n"),
    # 14 Dec 2026: local aliases (".set synw.91,synn.93", drivers/scsi/atp870u.o with GCC)
    ("a merged constant: alias and constant renumbered, functions in another order", "reorder",
     K("synn.93", 7) + "\t.set\tsynw.91,synn.93\n" + fn("f", "\tmovq\t$synn.93, %rdi", True) + fn("g", "\tmovq\t$synw.91, %rdi", True),
     K("synn.102", 7) + "\t.set\tsynw.100,synn.102\n" + fn("g", "\tmovq\t$synw.100, %rdi", True) + fn("f", "\tmovq\t$synn.102, %rdi", True)),
    ("the alias set to another constant", "differ",
     K("a.1", 7) + K("b.2", 8) + "\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + K("b.2", 8) + "\t.set\tw.5,b.2\n" + fn("g", "\tmovq\t$w.5, %rdi", True)),
    ("two equal constants: f and g each their own (g through an alias), or both share one", "differ",
     K("c.0", 5) + K("c.1", 5) + "\t.set\tw.5,c.1\n" + fn("f", "\tmovq\t$c.0, %rdi", True) + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("c.0", 5) + K("c.1", 5) + "\t.set\tw.5,c.0\n" + fn("f", "\tmovq\t$c.0, %rdi", True) + fn("g", "\tmovq\t$w.5, %rdi", True)),
    ("the same, with the alias line far from both constants", "differ",
     K("c.0", 5) + K("c.1", 5) + fn("f", "\tmovq\t$c.0, %rdi", True) + fn("g", "\tmovq\t$w.5, %rdi", True) + "\t.set\tw.5,c.1\n",
     K("c.0", 5) + K("c.1", 5) + fn("f", "\tmovq\t$c.0, %rdi", True) + fn("g", "\tmovq\t$w.5, %rdi", True) + "\t.set\tw.5,c.0\n"),
    ("two equal constants, each with its alias, renumbered (control)", "reorder",
     K("c.0", 5) + "\t.set\tw.5,c.0\n" + K("c.1", 5) + "\t.set\tw.6,c.1\n" + fn("f", "\tmovq\t$w.5, %rdi", True) + fn("g", "\tmovq\t$w.6, %rdi", True),
     K("c.3", 5) + "\t.set\tw.8,c.3\n" + K("c.4", 5) + "\t.set\tw.9,c.4\n" + fn("g", "\tmovq\t$w.9, %rdi", True) + fn("f", "\tmovq\t$w.8, %rdi", True)),
    ("two equal constants each with its alias: f and g each their own, or both through one", "differ",
     K("c.0", 5) + "\t.set\tw.5,c.0\n" + K("c.1", 5) + "\t.set\tw.6,c.1\n" + fn("f", "\tmovq\t$w.5, %rdi", True) + fn("g", "\tmovq\t$w.6, %rdi", True),
     K("c.0", 5) + "\t.set\tw.5,c.0\n" + K("c.1", 5) + "\t.set\tw.6,c.1\n" + fn("f", "\tmovq\t$w.5, %rdi", True) + fn("g", "\tmovq\t$w.5, %rdi", True)),
    ("an alias set twice keeps its digits", "differ",
     K("a.1", 7) + "\t.set\tw.5,a.1\n\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.set\tw.6,a.1\n\t.set\tw.6,a.1\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    ("an exported alias keeps its digits", "differ",
     K("a.1", 7) + "\t.globl\tw.5\n\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.globl\tw.6\n\t.set\tw.6,a.1\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    ("an alias set to an expression keeps its digits", "differ",
     K("a.1", 7) + "\t.set\tw.5,a.1+4\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.set\tw.6,a.1+4\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    ("an alias set to the place it is written keeps its digits", "differ",
     K("a.1", 7) + "\t.set\tw.5,.\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.set\tw.6,.\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    ("aliases set to each other in a circle", "differ",
     "\t.set\tw.5,v.6\n\t.set\tv.6,w.5\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     "\t.set\tw.7,v.8\n\t.set\tv.8,w.7\n" + fn("g", "\tmovq\t$w.7, %rdi", True)),
    ("an alias of a global function, renumbered (control)", "reorder",
     "\t.set\th.isra.3,ext_fn\n" + fn("g", "\tcall\th.isra.3", True),
     "\t.set\th.isra.9,ext_fn\n" + fn("g", "\tcall\th.isra.9", True)),
    ("an alias of a global function: another function", "differ",
     "\t.set\th.isra.3,ext_fn\n" + fn("g", "\tcall\th.isra.3", True),
     "\t.set\th.isra.9,ext_gn\n" + fn("g", "\tcall\th.isra.9", True)),
    ("an alias of an alias, renumbered (control)", "reorder",
     K("a.1", 7) + "\t.set\tv.2,a.1\n\t.set\tw.3,v.2\n" + fn("g", "\tmovq\t$w.3, %rdi", True),
     K("a.4", 7) + "\t.set\tv.5,a.4\n\t.set\tw.6,v.5\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    ("an alias with another name", "differ",
     K("a.1", 7) + "\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.set\tx.5,a.1\n" + fn("g", "\tmovq\t$x.5, %rdi", True)),
    ("an alias against the constant itself", "differ",
     K("a.1", 7) + "\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$a.1, %rdi", True)),
    ("the sanitizer's list names the alias and the constant, renumbered (the atp870u shape)", "reorder",
     K("synn.93", 7) + "\t.set\tsynw.91,synn.93\n" + ALIST("".join(f"\t.quad\t{n}\n\t.quad\t6\n\t.quad\t64\n" + "\t.quad\t0\n" * 5 for n in ("synn.93", "synw.91")))
     + fn("g", "\tmovq\t$synw.91, %rdi", True),
     K("synn.102", 7) + "\t.set\tsynw.100,synn.102\n" + ALIST("".join(f"\t.quad\t{n}\n\t.quad\t6\n\t.quad\t64\n" + "\t.quad\t0\n" * 5 for n in ("synw.100", "synn.102")))
     + fn("g", "\tmovq\t$synw.100, %rdi", True)),
    # 14 Dec 2026, review of the alias rule (each pair was run by the reviewer)
    ("an alias set again with '=' further down moves to the other alias", "differ",
     "\t.set\tk.1,1\n\t.set\tk.2,2\n\t.set\tw.5,k.1\n\t.set\tw.6,k.1\n\t.data\n\t.long 0\nw.5 = k.2\n" + fn("f", "\tmovl\t$w.5, %eax\n\tmovl\t$w.6, %edx", True),
     "\t.set\tk.1,1\n\t.set\tk.2,2\n\t.set\tw.5,k.1\n\t.set\tw.6,k.1\n\t.data\n\t.long 0\nw.6 = k.2\n" + fn("f", "\tmovl\t$w.5, %eax\n\tmovl\t$w.6, %edx", True)),
    ("an alias that also names a section", "differ",
     K("a.1", 1) + "\t.set\t.rodata.5,a.1\n\t.section\t.rodata.5,\"a\"\n\t.type\tv, @object\n\t.size\tv, 4\nv:\n\t.long 7\n",
     K("a.1", 1) + "\t.set\t.rodata.6,a.1\n\t.section\t.rodata.6,\"a\"\n\t.type\tv, @object\n\t.size\tv, 4\nv:\n\t.long 7\n"),
    ("the same with .data.5 / .data.6", "differ",
     K("a.1", 1) + "\t.set\t.data.5,a.1\n\t.section\t.data.5,\"aw\"\n\t.type\tv, @object\n\t.size\tv, 4\nv:\n\t.long 7\n",
     K("a.1", 1) + "\t.set\t.data.6,a.1\n\t.section\t.data.6,\"aw\"\n\t.type\tv, @object\n\t.size\tv, 4\nv:\n\t.long 7\n"),
    ("a name set twice: the piece that copies it moves past the second setting (the old tool let this through too)", "differ",
     VAR("x", 1) + "\t.set a.1,5\n" + VAR("y", 1) + "\t.set w.5,a.1\n" + VAR("z", 1) + "\t.set a.1,6\n" + fn("f", "\t.long w.5", True),
     VAR("x", 1) + "\t.set a.1,5\n" + VAR("z", 1) + "\t.set a.1,6\n" + VAR("y", 1) + "\t.set w.5,a.1\n" + fn("f", "\t.long w.5", True)),
    ("a name set twice inside two functions that swap places", "differ",
     fn("f", "\t.set\tq,1\n\tmovl\t$q, %eax", True) + fn("g", "\t.set\tq,2\n\tret", True) + fn("h", "\tmovl\t$q, %eax", True),
     fn("g", "\t.set\tq,2\n\tret", True) + fn("f", "\t.set\tq,1\n\tmovl\t$q, %eax", True) + fn("h", "\tmovl\t$q, %eax", True)),
    ("a name set twice, its pieces in the same order, other functions moved (control)", "reorder",
     fn("f", "\t.set\tq,1\n\tmovl\t$q, %eax", True) + fn("a", "\tnop", True) + fn("g", "\t.set\tq,2\n\tret", True),
     fn("a", "\tnop", True) + fn("f", "\t.set\tq,1\n\tmovl\t$q, %eax", True) + fn("g", "\t.set\tq,2\n\tret", True)),
    ("an alias of a name that is set twice keeps its digits", "differ",
     "\t.set\tk.1,1\n\t.set\tw.5,k.1\n\t.set\tk.1,2\n" + fn("f", "\tmovl\t$w.5, %eax", True),
     "\t.set\tk.1,1\n\t.set\tw.6,k.1\n\t.set\tk.1,2\n" + fn("f", "\tmovl\t$w.6, %eax", True)),
    ("an alias also defined with .lcomm keeps its digits", "differ",
     K("a.1", 7) + "\t.lcomm\tw.5,4\n\t.set\tw.5,a.1\n" + fn("g", "\tmovq\t$w.5, %rdi", True),
     K("a.1", 7) + "\t.lcomm\tw.6,4\n\t.set\tw.6,a.1\n" + fn("g", "\tmovq\t$w.6, %rdi", True)),
    # second review: settings that the text shows once but that run more than once
    ("a macro sets the name: its invocations and the uses trade places", "differ",
     MACRO + D("d1", "\tSETX 1\n") + D("u1", "\t.long x\n") + D("d2", "\tSETX 2\n") + D("u2", "\t.long x\n"),
     MACRO + D("d2", "\tSETX 2\n") + D("u1", "\t.long x\n") + D("d1", "\tSETX 1\n") + D("u2", "\t.long x\n")),
    ("the same macro, its pieces in the same order, other data moved (control)", "reorder",
     MACRO + VAR("o", 9) + D("d1", "\tSETX 1\n") + D("u1", "\t.long x\n") + D("d2", "\tSETX 2\n") + D("u2", "\t.long x\n"),
     MACRO + D("d1", "\tSETX 1\n") + D("u1", "\t.long x\n") + VAR("o", 9) + D("d2", "\tSETX 2\n") + D("u2", "\t.long x\n")),
    ("a setting inside .rept, written once, and a use that moves before it", "differ",
     D("d1", "\t.rept 2\n\t.set x, x+1\n\t.endr\n") + D("u1", "\t.long x\n") + "\t.set x,0\n",
     D("u1", "\t.long x\n") + D("d1", "\t.rept 2\n\t.set x, x+1\n\t.endr\n") + "\t.set x,0\n"),
    ("a setting inside .if, written once, and a use that moves before it", "differ",
     "\t.set y,1\n" + D("d1", "\t.if 1\n\t.set x, 5\n\t.endif\n") + D("u1", "\t.long x\n"),
     "\t.set y,1\n" + D("u1", "\t.long x\n") + D("d1", "\t.if 1\n\t.set x, 5\n\t.endif\n")),
    ("arm64's register numbers set by .irp in two functions that swap places (names made from the parameter are not followed: every copy sets the same values)", "reorder",
     fn("f", IRP + "\tret", True) + fn("g", IRP + "\tnop", True),
     fn("g", IRP + "\tnop", True) + fn("f", IRP + "\tret", True)),
    (".endm without .macro, the same text (control)", "same", "\t.endm\n" + fn("f", "\tret", True), "\t.endm\n" + fn("f", "\tret", True)),
    (".rept never closed: a setting after it counts as more than one, and a use moves before it", "differ",
     "\t.rept 1\n" + D("d1", "\t.set x, 5\n") + D("u1", "\t.long x\n"), "\t.rept 1\n" + D("u1", "\t.long x\n") + D("d1", "\t.set x, 5\n")),
    # third review: macros reached another way, and the false "differ" it found
    ("a macro reached through another macro", "differ",
     NEST + D("d1", "\tOUT 1\n") + D("u1", "\t.long x\n") + D("d2", "\tOUT 2\n") + D("u2", "\t.long x\n"),
     NEST + D("d2", "\tOUT 2\n") + D("u1", "\t.long x\n") + D("d1", "\tOUT 1\n") + D("u2", "\t.long x\n")),
    ("a macro reached through an .irp parameter", "differ",
     MACRO + D("d1", "\t.irp m,SETX\n\t\\m 1\n\t.endr\n") + D("u1", "\t.long x\n") + D("d2", "\t.irp m,SETX\n\t\\m 2\n\t.endr\n") + D("u2", "\t.long x\n"),
     MACRO + D("d2", "\t.irp m,SETX\n\t\\m 2\n\t.endr\n") + D("u1", "\t.long x\n") + D("d1", "\t.irp m,SETX\n\t\\m 1\n\t.endr\n") + D("u2", "\t.long x\n")),
    ("a macro invoked in other letter case", "differ",
     MACRO + D("d1", "\tsetx 1\n") + D("u1", "\t.long x\n") + D("d2", "\tsetx 2\n") + D("u2", "\t.long x\n"),
     MACRO + D("d2", "\tsetx 2\n") + D("u1", "\t.long x\n") + D("d1", "\tsetx 1\n") + D("u2", "\t.long x\n")),
    ("every function sets k to the same plain value: functions may swap (control)", "reorder",
     fn("f", "\t.set k,1\n\tmovl $k,%eax", True) + fn("g", "\t.set k,1\n\tmovl $k,%edx", True),
     fn("g", "\t.set k,1\n\tmovl $k,%edx", True) + fn("f", "\t.set k,1\n\tmovl $k,%eax", True)),
    ("every function sets k to '.', the same text but not the same value", "differ",
     fn("f", "\t.set k,.\n\tmovl $k,%eax", True) + fn("g", "\t.set k,.\n\tmovl $k,%edx", True) + fn("h", "\tmovl $k,%ecx", True),
     fn("g", "\t.set k,.\n\tmovl $k,%edx", True) + fn("f", "\t.set k,.\n\tmovl $k,%eax", True) + fn("h", "\tmovl $k,%ecx", True)),
    ("the same value set inside .if in each function: not evaluated, so not judged equal (on the safe side)", "differ",
     fn("f", "\t.if 1\n\t.set k,1\n\t.endif\n\tmovl $k,%eax", True) + fn("g", "\t.if 1\n\t.set k,1\n\t.endif\n\tmovl $k,%edx", True),
     fn("g", "\t.if 1\n\t.set k,1\n\t.endif\n\tmovl $k,%edx", True) + fn("f", "\t.if 1\n\t.set k,1\n\t.endif\n\tmovl $k,%eax", True)),
    # debug info: checked in the loop below with debug=False as well (DEBUG_CASES)
]
fails = 0
with tempfile.TemporaryDirectory() as t:
    for name, want, a, b in CASES:
        pa, pb = os.path.join(t, "a.s"), os.path.join(t, "b.s")
        for path, text in ((pa, a), (pb, b)):
            with open(path, "wb") as f:
                f.write(text if isinstance(text, bytes) else text.encode())
        got, why = asm_equal(pa, pb)
        ok = got == want
        fails += not ok
        print(("ok   " if ok else "FAIL ") + f"{name}: {got}" + (f" (want {want}; {why})" if not ok else ""))
# (name, verdict with debug info compared, verdict without, a, b)
DBG = "\t.section\t.debug_info,\"\",@progbits\n.Ldebug_info0:\n\t.long\t{n}\n"


def dfn(n, body, fileno):
    return fn(n, f"\t.loc {fileno} 10 2\n{body}", True)


DEBUG_CASES = [
    ("a macro that sets x, invoked inside a debug section (third review)", "differ", "differ",
     MACRO + "\t.data\nd0:\n\t.long 0\n\tSETX 1\n" + '\t.section\t.debug_foo,"",@progbits\ndbg:\n\t.long 0\n\tSETX 2\n' + D("u1", "\t.long x\n"),
     MACRO + "\t.data\nd0:\n\t.long 0\n\tSETX 1\n" + D("u1", "\t.long x\n") + '\t.section\t.debug_foo,"",@progbits\ndbg:\n\t.long 0\n\tSETX 2\n'),
    ("a setting at the end of a debug section is no debug info (second review)", "differ", "differ",
     "\t.data\nd0:\n\t.long 0\n\t.set x,1\n" + D("u1", "\t.long x\n") + '\t.section\t.debug_foo,"",@progbits\ndbg:\n\t.long 0\n\t.set x,2\n',
     "\t.data\nd0:\n\t.long 0\n\t.set x,1\n" + '\t.section\t.debug_foo,"",@progbits\ndbg:\n\t.long 0\n\t.set x,2\n' + D("u1", "\t.long x\n")),
    ("functions in another order, other file numbers and other debug sections", "differ", "reorder",
     '\t.file 1 "a.h"\n' + dfn("f", "\tret", 1) + dfn("g", "\tnop", 1) + DBG.format(n=1),
     '\t.file 1 "p.h"\n\t.file 2 "a.h"\n' + dfn("g", "\tnop", 2) + dfn("f", "\tret", 2) + DBG.format(n=2)),
    ("a LOADED section named .debug_tbl with other contents is not debug info", "differ", "differ",
     fn("f", "\tret", True) + '\t.section\t.debug_tbl,"a",@progbits\n\t.long\t1\n', fn("f", "\tret", True) + '\t.section\t.debug_tbl,"a",@progbits\n\t.long\t2\n'),
    ("the same, and one instruction differs", "differ", "differ",
     '\t.file 1 "a.h"\n' + dfn("f", "\tret", 1) + dfn("g", "\tnop", 1) + DBG.format(n=1),
     '\t.file 1 "p.h"\n\t.file 2 "a.h"\n' + dfn("g", "\tint3", 2) + dfn("f", "\tret", 2) + DBG.format(n=2)),
]
with tempfile.TemporaryDirectory() as t:
    for name, want_d, want_nd, a, b in DEBUG_CASES:
        pa, pb = os.path.join(t, "a.s"), os.path.join(t, "b.s")
        for path, text in ((pa, a), (pb, b)):
            with open(path, "w") as f:
                f.write(text)
        got = (asm_equal(pa, pb)[0], asm_equal(pa, pb, debug=False)[0])
        ok = got == (want_d, want_nd)
        fails += not ok
        print(("ok   " if ok else "FAIL ") + f"{name}: with debug info {got[0]}, without {got[1]}" + ("" if ok else f" (want {want_d}, {want_nd})"))
# Found on a real object (drivers/input/touchscreen/elo.o, allmodconfig): the value a
# local name is settled to was "name:926687328316078b", and the end of it read as a
# reference to numeric label 926687328316078. The value now starts with a letter.
import asmcmp  # noqa: E402
old_style, new_style = "movq\t$x_#:926687328316078b, %rdi", "movq\t$x_#:h926687328316078b, %rdi"
ok = bool(asmcmp.NUM_ANY.search(old_style)) and not asmcmp.NUM_ANY.search(new_style) and not asmcmp.NUM_ANY.search("x_#:h12f/u926687328316078b+35(%rip)")
fails += not ok
print(("ok   " if ok else "FAIL ") + "a settled name's value does not read as a numeric label (and the old form did)")
with open(os.path.join(here, "asmcmp.py")) as f:
    src = f.read()
ok = '":h" + hashlib' in src and '"/u" + sig' in src
fails += not ok
print(("ok   " if ok else "FAIL ") + "asmcmp.py writes settled values in that form")
# counter digits at the end of a generated name inside a string: only with strdigits=True
SD = [("the text of a macro expansion with other counter digits", "differ", "reorder", '"x = __UNIQUE_ID_x__1449 > 3"', '"x = __UNIQUE_ID_x__1468 > 3"'),
      ("the same with one digit more", "differ", "differ", '"__UNIQUE_ID_x__99"', '"__UNIQUE_ID_x__100"'),
      ("digits in a name that is not a generated one", "differ", "differ", '"mask_1"', '"mask_2"'),
      ("a generated name with another letter", "differ", "differ", '"__UNIQUE_ID_x__12"', '"__UNIQUE_ID_y__12"'),
      ("a long string cut in two inside the generated name (GCC's .ascii lines)", "differ", "reorder",
       '"static void __co"\n\t.string\t"mpiletime_assert_1954(void)"', '"static void __co"\n\t.string\t"mpiletime_assert_1973(void)"'),
      ("a real function's name with another digit (__get_user_1 / __get_user_8)", "differ", "differ", '"__get_user_1(x)"', '"__get_user_8(x)"'),
      ("digits followed by an escape that spells a letter", "differ", "differ", '"__UNIQUE_ID_x__12\\141"', '"__UNIQUE_ID_x__99\\141"'),
      ("a hex escape cut in two (the join must not make another byte of it)", "differ", "differ",
       '"\\x4"\n\t.string\t"1"', '"\\x41"\n\t.string\t""'),
      ("the same cut, and another word after it", "differ", "differ",
       '"static void __co"\n\t.string\t"mpiletime_assert_1954(void)"', '"static void __co"\n\t.string\t"mpiletime_assert_1973(int)"')]
with tempfile.TemporaryDirectory() as t:
    for name, want_plain, want_sd, sa, sb in SD:
        pa, pb = os.path.join(t, "a.s"), os.path.join(t, "b.s")
        for path, lit, order in ((pa, sa, "fg"), (pb, sb, "gf")):
            with open(path, "w") as f:
                f.write("".join(fn(x, "\tret", True) for x in order) + f"\t.section\t.rodata\nmsg:\n\t.{'ascii' if chr(10) in lit else 'string'}\t{lit}\n")
        got = (asm_equal(pa, pb)[0], asm_equal(pa, pb, strdigits=True)[0])
        ok = got == (want_plain, want_sd)
        fails += not ok
        print(("ok   " if ok else "FAIL ") + f"{name}: exact {got[0]}, with the digits rule {got[1]}" + ("" if ok else f" (want {want_plain}, {want_sd})"))
# sixth review: the digits rule goes by the section's FLAGS too, not only by its name
SECS = [('a section named .rodata.tab declared read-only ("a")', '\t.section\t.rodata.tab,"a",@progbits\n', "reorder"),
        ('the same name declared writable ("aw")', '\t.section\t.rodata.tab,"aw",@progbits\n', "differ"),
        ('the same name declared executable ("ax")', '\t.section\t.rodata.tab,"ax",@progbits\n', "differ"),
        ("a name .rodata.tab that never comes with flags", "\t.section\t.rodata.tab\n", "differ"),
        ('.rodata itself, declared writable somewhere in the file', '\t.section\t.rodata,"aw",@progbits\n', "differ"),
        ('a section of merged strings ("aMS")', '\t.section\t.rodata.str1.1,"aMS",@progbits,1\n', "reorder")]
with tempfile.TemporaryDirectory() as t:
    for name, sec, want in SECS:
        pa, pb = os.path.join(t, "a.s"), os.path.join(t, "b.s")
        for path, n, order in ((pa, 1449, "fg"), (pb, 1468, "gf")):
            with open(path, "w") as f:
                f.write("".join(fn(x, "\tret", True) for x in order) + sec + f'msg:\n\t.string\t"x = __UNIQUE_ID_x__{n} > 3"\n')
        got = asm_equal(pa, pb, strdigits=True)[0]
        ok = got == want
        fails += not ok
        print(("ok   " if ok else "FAIL ") + f"{name}: with the digits rule {got}" + ("" if ok else f" (want {want})"))
print(f"test-asmcmp: {len(CASES) + len(DEBUG_CASES) + 2 + len(SD) + len(SECS)} cases, {fails} failed")
sys.exit(1 if fails else 0)
