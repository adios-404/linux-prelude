#!/usr/bin/env python3
"""test-objcmp.py: two small made-up build folders, run through the real objcmp.py; every
object has the class it must get. Most are objects that must NOT pass (from the review of
12 Dec 2026, evening). A stand-in "compiler" copies a prepared object for -c and prepared
assembly for -S, so the re-run steps of the "reorder" class are exercised too."""
import os
import re
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from mkelf import build  # noqa: E402

R = tempfile.mkdtemp(prefix="kfh-test-obj-")
base, pre = f"{R}/t-base", f"{R}/t-prel"           # same length, as s2full.sh makes them
FAKECC = f"{R}/fakecc"
with open(FAKECC, "w") as f:
    f.write("""#!/usr/bin/env python3
import shutil, sys
a = sys.argv
o, src = a[a.index("-o") + 1], a[-1]
dep = [x for x in a if x.startswith("-Wp,-MMD,")]
if dep:
    open(dep[0][9:], "w").write(o + ": " + src + (" include/linux/prelude.h" if "-DTOOK" in a else "") + "\\n")
shutil.copy(src + (".s" if "-S" in a else ".obj"), o)
""")
os.chmod(FAKECC, 0o755)
TEXT = dict(name=".text", type=1, flags=6, data=b"\x90\xc3")
FG = [("f", 1, 2, 0, 1, 0, 1), ("g", 1, 2, 0, 1, 1, 1)]
FN = "\t.text\n\t.globl\t{n}\n\t.type\t{n}, @function\n{n}:\n\t{i}\n\t.size\t{n}, .-{n}\n"


def put(tree, rel, secs, syms=(), cmd=None, relas=None):
    p = f"{tree}/{rel}"
    os.makedirs(os.path.dirname(p), exist_ok=True)
    build(p, secs, syms, relas)
    if cmd:
        d, b = os.path.split(p)
        with open(f"{d}/.{b}.cmd", "w") as f:
            f.write(f"savedcmd_{rel} := {cmd}\n")
    return p


def compiled(tree, rel, secs, syms, asm, took=False, canned=None):
    """An object with a saved compile command whose re-run gives CANNED (default: the
    object itself) for -c and ASM for -S."""
    src = rel[:-2] + ".c"
    d, b = os.path.split(rel)
    p = put(tree, rel, secs, syms, cmd=f"{FAKECC} -Wp,-MMD,{d}/.{b}.d {'-DTOOK ' if took else ''}-c -o {rel} {src}")
    if took:
        # as in a real .cmd file: the recorded dependencies name the prelude
        with open(f"{tree}/{d}/.{b}.cmd", "a") as f:
            f.write(f"deps_{rel} := \\\n  include/linux/prelude.h \\\n")
    if canned is None:
        shutil.copy(p, f"{tree}/{src}.obj")
    else:
        build(f"{tree}/{src}.obj", canned, syms)
    with open(f"{tree}/{src}.s", "w") as f:
        f.write(asm)


def asm(order, ins=None):
    ins = ins or {}
    return "".join(FN.format(n=n, i=ins.get(n, "ret")) for n in order)


WANT = {}


def both(rel, want, a, b):
    """a, b: callables that put the object into the tree they are given."""
    a(base)
    b(pre)
    WANT[rel] = want


code = lambda byte: [dict(TEXT, data=byte + b"\xc3")]  # noqa: E731
# byte-identical
both("s/same.o", "same", lambda t: put(t, "s/same.o", code(b"\x90")), lambda t: put(t, "s/same.o", code(b"\x90")))
# only the build path differs: accepted only because the rest is equal
both("p/path.o", "path", lambda t: put(t, "p/path.o", code(b"\x90") + [dict(name=".comment", data=t.encode() + b"\0")]),
     lambda t: put(t, "p/path.o", code(b"\x90") + [dict(name=".comment", data=t.encode() + b"\0")]))
# names its build path AND the code differs
both("p/pathcode.o", "differ", lambda t: put(t, "p/pathcode.o", code(b"\x90") + [dict(name=".comment", data=t.encode() + b"\0")]),
     lambda t: put(t, "p/pathcode.o", code(b"\xcc") + [dict(name=".comment", data=t.encode() + b"\0")]))
# a real C object whose name starts like a link-time one
both("arch/x86/mm/kaslr.o", "differ", lambda t: put(t, "arch/x86/mm/kaslr.o", code(b"\x90")), lambda t: put(t, "arch/x86/mm/kaslr.o", code(b"\xcc")))
both("init/version-timestamp.o", "differ", lambda t: put(t, "init/version-timestamp.o", code(b"\x90")), lambda t: put(t, "init/version-timestamp.o", code(b"\xcc")))
both(".tmp_vmlinux1.kallsyms.o", "link-time", lambda t: put(t, ".tmp_vmlinux1.kallsyms.o", code(b"\x90")), lambda t: put(t, ".tmp_vmlinux1.kallsyms.o", code(b"\xcc")))
# functions in another order: the full chain holds
both("m/a.o", "reorder",
     lambda t: compiled(t, "m/a.o", [dict(TEXT, data=b"\x90\xc3")], FG, asm("fg", {"f": "nop"})),
     lambda t: compiled(t, "m/a.o", [dict(TEXT, data=b"\xc3\x90")], FG, asm("gf", {"f": "nop"}), took=True))
# functions in another order in objects with debug info of different size
DBGS = lambda n: dict(name=".debug_info", data=b"d" * n)  # noqa: E731
both("m/dbg.o", "reorder-nodebug",
     lambda t: compiled(t, "m/dbg.o", [dict(TEXT, data=b"\x90\xc3"), DBGS(4)], FG, '\t.file 1 "a.h"\n' + asm("fg", {"f": "nop"})),
     lambda t: compiled(t, "m/dbg.o", [dict(TEXT, data=b"\xc3\x90"), DBGS(9)], FG, '\t.file 1 "p.h"\n\t.file 2 "a.h"\n' + asm("gf", {"f": "nop"}), took=True))
# the same, but the saved command does not give the tree's object (stale object, later step)
both("m/stale.o", "differ",
     lambda t: compiled(t, "m/stale.o", [dict(TEXT, data=b"\x90\xc3")], FG, asm("fg", {"f": "nop"})),
     lambda t: compiled(t, "m/stale.o", [dict(TEXT, data=b"\xc3\x90")], FG, asm("gf", {"f": "nop"}), took=True, canned=[dict(TEXT, data=b"\xc3\xc3")]))
# identical assembly, different objects
both("m/c.o", "differ",
     lambda t: compiled(t, "m/c.o", [dict(name=".rodata", flags=2, data=b"\1\0\0\0")], [("k", 1, 1, 0, 1, 0, 4)], asm("f")),
     lambda t: compiled(t, "m/c.o", [dict(name=".rodata", flags=2, data=b"\2\0\0\0")], [("k", 1, 1, 0, 1, 0, 4)], asm("f"), took=True))
# reorder in the assembly, but the build took the prelude and the re-run did not
both("m/notook.o", "differ",
     lambda t: compiled(t, "m/notook.o", [dict(TEXT, data=b"\x90\xc3")], FG, asm("fg", {"f": "nop"})),
     lambda t: (compiled(t, "m/notook.o", [dict(TEXT, data=b"\xc3\x90")], FG, asm("gf", {"f": "nop"})),
                open(f"{t}/m/.notook.o.cmd", "a").write("  include/linux/prelude.h \\\n")))
# same lines in one function, another order: not equal, named
both("m/sh.o", "shuffle",
     lambda t: compiled(t, "m/sh.o", [dict(TEXT, data=b"\x90\xc3")], [("f", 1, 2, 0, 1, 0, 2)], FN.format(n="f", i="nop\n\tret")),
     lambda t: compiled(t, "m/sh.o", [dict(TEXT, data=b"\xc3\x90")], [("f", 1, 2, 0, 1, 0, 2)], FN.format(n="f", i="ret\n\tnop"), took=True))
# linked objects
both("m/b.o", "same", lambda t: put(t, "m/b.o", code(b"\x90")), lambda t: put(t, "m/b.o", code(b"\x90")))
both("m/lnk.o", "relinked", lambda t: put(t, "m/lnk.o", code(b"\x90"), FG, cmd="ld -r -o m/lnk.o m/a.o m/b.o"),
     lambda t: put(t, "m/lnk.o", code(b"\xcc"), FG, cmd="ld -r -o m/lnk.o m/a.o m/b.o"))
both("m/ghost.o", "differ", lambda t: put(t, "m/ghost.o", code(b"\x90"), cmd="ld -r -o m/ghost.o m/a.o m/nothere.o"),
     lambda t: put(t, "m/ghost.o", code(b"\xcc"), cmd="ld -r -o m/ghost.o m/a.o m/nothere.o"))
both("m/parts.o", "differ", lambda t: put(t, "m/parts.o", code(b"\x90"), cmd="ld -r -o m/parts.o m/a.o m/b.o"),
     lambda t: put(t, "m/parts.o", code(b"\xcc"), cmd="ld -r -o m/parts.o m/a.o"))
both("m/layout.o", "differ", lambda t: put(t, "m/layout.o", code(b"\x90"), FG, cmd="ld -r -o m/layout.o m/a.o m/b.o"),
     lambda t: put(t, "m/layout.o", code(b"\xcc"), FG[:1], cmd="ld -r -o m/layout.o m/a.o m/b.o"))
both("m/shl.o", "shuffle-linked", lambda t: put(t, "m/shl.o", code(b"\x90"), cmd="ld -r -o m/shl.o m/sh.o m/b.o"),
     lambda t: put(t, "m/shl.o", code(b"\xcc"), cmd="ld -r -o m/shl.o m/sh.o m/b.o"))
both("m/order.o", "differ", lambda t: put(t, "m/order.o", code(b"\x90"), FG, cmd="ld -r -o m/order.o m/a.o m/b.o"),
     lambda t: put(t, "m/order.o", code(b"\xcc"), FG, cmd="ld -r -o m/order.o m/b.o m/a.o"))
both("m/arch.o", "differ", lambda t: put(t, "m/arch.o", code(b"\x90"), FG, cmd="ld -r -o m/arch.o m/a.o m/lib.a"),
     lambda t: put(t, "m/arch.o", code(b"\xcc"), FG, cmd="ld -r -o m/arch.o m/a.o m/lib.a"))
both("m/onlysame.o", "differ", lambda t: put(t, "m/onlysame.o", code(b"\x90"), cmd="ld -r -o m/onlysame.o m/b.o"),
     lambda t: put(t, "m/onlysame.o", code(b"\xcc"), cmd="ld -r -o m/onlysame.o m/b.o"))
# from the fourth review (12 Dec 2026, night)
# a link-time name with an empty file in one tree, and with a file that is not ELF
for name, junk in (("vmlinux.o", b""), ("arch/x86/boot/header.o", b"not an ELF file at all")):
    put(base, name, code(b"\x90"))
    os.makedirs(os.path.dirname(f"{pre}/{name}"), exist_ok=True)
    with open(f"{pre}/{name}", "wb") as f:
        f.write(junk)
    WANT[name] = "differ"
# a linked object whose parts are accounted for, but whose link command differs
both("m/defsym.o", "differ", lambda t: put(t, "m/defsym.o", code(b"\x90"), FG, cmd="ld -r --defsym secret=1 -o m/defsym.o m/a.o m/b.o"),
     lambda t: put(t, "m/defsym.o", code(b"\xcc"), FG, cmd="ld -r --defsym secret=2 -o m/defsym.o m/a.o m/b.o"))
# the prelude tree's object names the NORMAL tree's folder in one place
both("p/crosspath.o", "differ", lambda t: put(t, "p/crosspath.o", code(b"\x90") + [dict(name=".rodata", flags=2, data=base.encode() + b"\0" + base.encode() + b"\0")]),
     lambda t: put(t, "p/crosspath.o", code(b"\x90") + [dict(name=".rodata", flags=2, data=pre.encode() + b"\0" + base.encode() + b"\0")]))
# equal outside a discarded section, one more undefined symbol in the prelude tree: built-in
# code compiled from C is "loose", module code is not
DISC = dict(name=".discard.addressable", flags=3, data=b"\0" * 8)
UND = [("f", 1, 2, 0, 1, 0, 1), ("extra_sym", 1, 0, 0, 0, 0, 0)]
for rel, flag, want in (("u/builtin.o", "", "loose"), ("u/module.o", "-DMODULE ", "differ")):
    both(rel, want, lambda t, rel=rel, flag=flag: put(t, rel, code(b"\x90"), UND[:1], cmd=f"{FAKECC} {flag}-c -o {rel} {rel[:-2]}.c"),
         lambda t, rel=rel, flag=flag: put(t, rel, code(b"\x90") + [DISC], UND, cmd=f"{FAKECC} {flag}-c -o {rel} {rel[:-2]}.c"))
# found on a real allmodconfig build (12 Dec 2026, night)
# GCC's coverage record: the build path in a string, and the time of the compile
def prof(t, rel, stamp, flag="-fprofile-arcs ", byte=b"\x90"):
    return put(t, rel, code(byte) + [dict(name=".rodata", flags=2, data=t.encode() + b"/x.gcda\0"),
                                    dict(name=".data", flags=3, data=b"\0" * 8 + b"*25B" + bytes(12) + stamp + b"\xa6\x69\x1a\x73" + b"\0" * 16, align=8)],
               syms=[("__gcov_init", 1, 0, 0, 0, 0, 0)], relas={".data": [(32, 1, 1, 0)]},
               cmd=f"{FAKECC} {flag}-c -o {rel} {rel[:-2]}.c")


both("g/prof.o", "gcov-stamp", lambda t: prof(t, "g/prof.o", b"\x7a\xba\x1c\x6b"), lambda t: prof(t, "g/prof.o", b"\x0b\xca\x22\x6b"))
both("g/profcode.o", "differ", lambda t: prof(t, "g/profcode.o", b"\x7a\xba\x1c\x6b"), lambda t: prof(t, "g/profcode.o", b"\x0b\xca\x22\x6b", byte=b"\xcc"))
both("g/noflag.o", "differ", lambda t: prof(t, "g/noflag.o", b"\x7a\xba\x1c\x6b", flag=""), lambda t: prof(t, "g/noflag.o", b"\x0b\xca\x22\x6b", flag=""))
# functions in another order, and a name string of the sanitizer with more digits
def san(order, n):
    return (asm(order, {"f": "nop"}) + f"\t.data\n.Lubsan_data{n}:\n\t.quad\t5\n"
            + f"\t.section\t.rodata.str1.1,\"aMS\",@progbits,1\n.LC0:\n\t.string\t\"*.Lubsan_data{n}\"\n\t.data\nrec:\n\t.quad\t.LC0\n\t.quad\t.Lubsan_data{n}\n")


STRS = lambda n: dict(name=".rodata.str1.1", flags=0x32, entsize=1, data=f"*.Lubsan_data{n}".encode() + b"\0")  # noqa: E731
both("m/strlen.o", "reorder-strlen",
     lambda t: compiled(t, "m/strlen.o", [dict(TEXT, data=b"\x90\xc3"), STRS(1)], FG, san("fg", 1)),
     lambda t: compiled(t, "m/strlen.o", [dict(TEXT, data=b"\xc3\x90"), STRS(105)], FG, san("gf", 105), took=True))
# data objects in another order with one byte more padding (13 Dec 2026, mmhub_v2_3.o)
PADS = lambda n: dict(name=".data", flags=3, data=b"\0" * n, align=32)  # noqa: E731
both("m/pad.o", "reorder-pad",
     lambda t: compiled(t, "m/pad.o", [dict(TEXT, data=b"\x90\xc3"), PADS(0x4d)], FG, asm("fg", {"f": "nop"})),
     lambda t: compiled(t, "m/pad.o", [dict(TEXT, data=b"\xc3\x90"), PADS(0x4e)], FG, asm("gf", {"f": "nop"}), took=True))
# the same with a whole alignment step more: not padding
both("m/padbig.o", "differ",
     lambda t: compiled(t, "m/padbig.o", [dict(TEXT, data=b"\x90\xc3"), PADS(0x40)], FG, asm("fg", {"f": "nop"})),
     lambda t: compiled(t, "m/padbig.o", [dict(TEXT, data=b"\xc3\x90"), PADS(0x60)], FG, asm("gf", {"f": "nop"}), took=True))
# the same, but the string names another label than the one that is there
both("m/strother.o", "differ",
     lambda t: compiled(t, "m/strother.o", [dict(TEXT, data=b"\x90\xc3"), STRS(1)], FG, san("fg", 1)),
     lambda t: compiled(t, "m/strother.o", [dict(TEXT, data=b"\xc3\x90"), STRS(105)], FG, san("gf", 105).replace('"*.Lubsan_data105"', '"*.Lubsan_data999"'), took=True))
# counter digits inside a string constant, as many in both: equiv-str; one more digit: differ
STRX = lambda t: [dict(TEXT, data=b"\x90\xc3"), dict(name=".rodata.str1.1", flags=0x32, entsize=1, data=t)]  # noqa: E731
both("q/strdig.o", "equiv-str", lambda t: put(t, "q/strdig.o", STRX(b"__UNIQUE_ID_x_727 > 3\0")), lambda t: put(t, "q/strdig.o", STRX(b"__UNIQUE_ID_x_861 > 3\0")))
both("q/strword.o", "differ", lambda t: put(t, "q/strword.o", STRX(b"CPU 0: bad\0")), lambda t: put(t, "q/strword.o", STRX(b"CPU 1: bad\0")))
# a linked object with an equiv-str part: the linker arranged the merged strings in
# another order and the pointer follows (13 Dec 2026, arm64: drm.o, vc4.o)
def lnkstr(t, rel, strs, ptr, byte=b"\x90"):
    return put(t, rel, [dict(TEXT, data=byte + b"\xc3"), dict(name=".rodata.str1.1", flags=0x32, entsize=1, data=strs),
                        dict(name=".data", flags=3, data=bytes(8), align=8)],
               [("", 0, 3, 0, 2, 0, 0)], cmd=f"ld -r -o {rel} q/strdig.o s/same.o", relas={".data": [(0, 1, 1, ptr)]})


SA, SB = b"alpha\0__UNIQUE_ID_x_727 > 3\0", b"__UNIQUE_ID_x_861 > 3\0alpha\0"
both("q/lnkstr.o", "relinked-str", lambda t: lnkstr(t, "q/lnkstr.o", SA, 0), lambda t: lnkstr(t, "q/lnkstr.o", SB, SB.index(b"alpha")))
# the same, but the pointer stays where it was and so names the other string
both("q/lnkstrbad.o", "differ", lambda t: lnkstr(t, "q/lnkstrbad.o", SA, 0), lambda t: lnkstr(t, "q/lnkstrbad.o", SB, 0))
# the same, and a byte of code differs too
both("q/lnkstrcode.o", "differ", lambda t: lnkstr(t, "q/lnkstrcode.o", SA, 0), lambda t: lnkstr(t, "q/lnkstrcode.o", SB, SB.index(b"alpha"), byte=b"\xcc"))
# a compiled object whose generated name inside a merged string has one digit more, and
# the object linked from it (13 Dec 2026, arm64, 30 headers: vc4_kms.o, vc4.o)
def strlen_obj(t, rel, strs, ptr, cmd):
    return put(t, rel, [dict(TEXT, data=b"\x90\xc3"), dict(name=".rodata.str1.1", flags=0x32, entsize=1, data=strs),
                        dict(name=".data", flags=3, data=bytes(8), align=8)],
               [("", 0, 3, 0, 2, 0, 0)], cmd=cmd, relas={".data": [(0, 1, 1, ptr)]})


LA, LB = b"__compiletime_assert_689(void)\0tail\0", b"__compiletime_assert_1043(void)\0tail\0"
CC = lambda rel: f"{FAKECC} -c -o {rel} {rel[:-2]}.c"  # noqa: E731
both("q/len.o", "equiv-strlen", lambda t: strlen_obj(t, "q/len.o", LA, LA.index(b"tail"), CC("q/len.o")), lambda t: strlen_obj(t, "q/len.o", LB, LB.index(b"tail"), CC("q/len.o")))
# the same, but the pointer behind the changed string did not move
both("q/lenbad.o", "differ", lambda t: strlen_obj(t, "q/lenbad.o", LA, LA.index(b"tail"), CC("q/lenbad.o")), lambda t: strlen_obj(t, "q/lenbad.o", LB, LA.index(b"tail"), CC("q/lenbad.o")))
both("q/lnklen.o", "relinked-strlen", lambda t: strlen_obj(t, "q/lnklen.o", LA, LA.index(b"tail"), "ld -r -o q/lnklen.o q/len.o s/same.o"),
     lambda t: strlen_obj(t, "q/lnklen.o", LB, LB.index(b"tail"), "ld -r -o q/lnklen.o q/len.o s/same.o"))
# a linked object with another string size whose parts have NO such part: not explained
both("q/lnklen2.o", "differ", lambda t: strlen_obj(t, "q/lnklen2.o", LA, LA.index(b"tail"), "ld -r -o q/lnklen2.o q/strdig.o s/same.o"),
     lambda t: strlen_obj(t, "q/lnklen2.o", LB, LB.index(b"tail"), "ld -r -o q/lnklen2.o q/strdig.o s/same.o"))
# functions in another order AND counter digits in the text of a macro expansion
def sdig(order, n):
    return asm(order, {"f": "nop"}) + f'\t.section\t.rodata\nmsg:\n\t.string\t"__UNIQUE_ID_x__{n} > 3"\n'


RO = lambda n: dict(name=".rodata", flags=2, data=f"__UNIQUE_ID_x__{n} > 3".encode() + b"\0")  # noqa: E731
both("m/strdig.o", "reorder-str",
     lambda t: compiled(t, "m/strdig.o", [dict(TEXT, data=b"\x90\xc3"), RO(1449)], FG, sdig("fg", 1449)),
     lambda t: compiled(t, "m/strdig.o", [dict(TEXT, data=b"\xc3\x90"), RO(1468)], FG, sdig("gf", 1468), took=True))
# from the fifth review: a linker script in a sibling folder whose name starts like the tree's
os.makedirs(f"{base}2", exist_ok=True)
os.makedirs(f"{pre}2", exist_ok=True)
both("m/sib.o", "differ", lambda t: put(t, "m/sib.o", code(b"\x90"), FG, cmd=f"ld -r -T {t}2/x.lds -o m/sib.o m/a.o m/b.o"),
     lambda t: put(t, "m/sib.o", code(b"\xcc"), FG, cmd=f"ld -r -T {t}2/x.lds -o m/sib.o m/a.o m/b.o"))
# sixth review: a linker script under a longer path that ENDS like the tree's path
both("m/sibl.o", "differ", lambda t: put(t, "m/sibl.o", code(b"\x90"), FG, cmd=f"ld -r -T /mnt{t}/x.lds -o m/sibl.o m/a.o m/b.o"),
     lambda t: put(t, "m/sibl.o", code(b"\xcc"), FG, cmd=f"ld -r -T /mnt{t}/x.lds -o m/sibl.o m/a.o m/b.o"))
# the digits rule is for read-only data: the same string in writable data is not explained
def sdigw(order, n):
    return asm(order, {"f": "nop"}) + f'\t.data\nmsg:\n\t.string\t"__UNIQUE_ID_x__{n} > 3"\n'


RW = lambda n: dict(name=".data", flags=3, data=f"__UNIQUE_ID_x__{n} > 3".encode() + b"\0")  # noqa: E731
def sdigp(order, n):
    return asm(order, {"f": "nop"}) + f'\t.data\n\t.type\tprint_fmt_ev, @object\nprint_fmt_ev:\n\t.string\t"__UNIQUE_ID_x__{n} > 3"\n'


both("m/strdigp.o", "reorder-str",
     lambda t: compiled(t, "m/strdigp.o", [dict(TEXT, data=b"\x90\xc3"), RW(1449)], FG, sdigp("fg", 1449)),
     lambda t: compiled(t, "m/strdigp.o", [dict(TEXT, data=b"\xc3\x90"), RW(1468)], FG, sdigp("gf", 1468), took=True))
both("m/strdigw.o", "differ",
     lambda t: compiled(t, "m/strdigw.o", [dict(TEXT, data=b"\x90\xc3"), RW(1449)], FG, sdigw("fg", 1449)),
     lambda t: compiled(t, "m/strdigw.o", [dict(TEXT, data=b"\xc3\x90"), RW(1468)], FG, sdigw("gf", 1468), took=True))
# only one tree has it
put(base, "x/onlybase.o", code(b"\x90"))
WANT["x/onlybase.o"] = "missing-in-prelude"
put(pre, "x/onlypre.o", code(b"\x90"))
WANT["x/onlypre.o"] = "missing-in-base"
# a damaged file in both trees with different bytes
for tree, byte in ((base, b"A"), (pre, b"B")):
    os.makedirs(f"{tree}/x", exist_ok=True)
    with open(f"{tree}/x/junk.o", "wb") as f:
        f.write(b"\x7fELF\2\1\1" + byte * 40)
WANT["x/junk.o"] = "differ"

r = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), base, pre, "--list", "100", "--classes"], capture_output=True, text=True)
got = dict(re.findall(r"^class (\S+) (\S+)$", r.stdout, re.M))
fails = 0
for rel, want in sorted(WANT.items()):
    ok = got.get(rel) == want
    fails += not ok
    print(("ok   " if ok else "FAIL ") + f"{rel}: {got.get(rel)}" + ("" if ok else f" (want {want})"))
last = r.stdout.strip().split("\n")[-1] if r.stdout.strip() else ""
bad = sum(1 for w in WANT.values() if w in ("differ", "missing-in-base", "missing-in-prelude"))
named = sum(1 for w in WANT.values() if w in ("shuffle", "shuffle-linked"))
ok = last.startswith(f"objcmp: {bad} unexplained, {named} not equal but named (") and r.returncode == 1
fails += not ok
print(("ok   " if ok else "FAIL ") + f"last line and exit status: {last!r}, {r.returncode}")
if fails:
    print(r.stdout[-3000:], r.stderr[-2000:])
# the same trees judged in processes instead of threads (--procs): every line of the
# output must be the same, the reasons for "differ" included (they are written in a child)
rp = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), base, pre, "--list", "100", "--classes", "--procs", "3"], capture_output=True, text=True)
ok = rp.stdout == r.stdout and rp.returncode == r.returncode and "differ " in rp.stdout and " | " in rp.stdout
fails += not ok
print(("ok   " if ok else "FAIL ") + f"--procs 3 gives the same {len(r.stdout.splitlines())} lines as threads")
if not ok:
    import difflib
    print("\n".join(list(difflib.unified_diff(r.stdout.splitlines(), rp.stdout.splitlines(), lineterm=""))[:40]), rp.stderr[-1500:])
# a child killed from outside (out of memory): an error, not a hang and not a verdict
victim = next(iter(re.findall(r"(?<![\w/.-])([\w/.-]+\.o)\b", r.stdout)), "")
try:
    rk = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), base, pre, "--procs", "2"], capture_output=True, text=True,
                        timeout=120, env=dict(os.environ, KFH_TEST_KILL_CHILD=victim))
    ok = bool(victim) and rk.returncode != 0 and "BrokenProcessPool" in rk.stderr and "objcmp:" not in rk.stdout
    what = f"exit {rk.returncode}"
except subprocess.TimeoutExpired:
    ok, what = False, "hung"
fails += not ok
print(("ok   " if ok else "FAIL ") + f"--procs with a child killed from outside ({victim or 'no object found'}): {what}")
# two empty folders, and two folders with nothing compiled from C, are not "equal"
e1, e2 = f"{R}/e-base", f"{R}/e-prel"
os.makedirs(e1)
os.makedirs(e2)
r = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), e1, e2], capture_output=True, text=True)
ok = r.returncode == 1 and "nothing to compare" in r.stdout
fails += not ok
print(("ok   " if ok else "FAIL ") + f"two empty folders: exit status {r.returncode}")
put(e1, "x/a.o", code(b"\x90"))
put(e2, "x/a.o", code(b"\x90"))
r = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), e1, e2], capture_output=True, text=True)
ok = r.returncode == 1 and "nothing to compare" in r.stdout
fails += not ok
print(("ok   " if ok else "FAIL ") + f"two folders with one identical object and no compile command: exit status {r.returncode}")
# twice the same tree: nothing took the prelude, so nothing was compared
t1, t2 = f"{R}/s-base", f"{R}/s-prel"
for t in (t1, t2):
    put(t, "k/a.o", code(b"\x90"), cmd=f"{FAKECC} -c -o k/a.o k/a.c")
r = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), t1, t2], capture_output=True, text=True)
ok = r.returncode == 1 and "no object took the prelude" in r.stdout
fails += not ok
print(("ok   " if ok else "FAIL ") + f"twice the same tree: exit status {r.returncode}")
r = subprocess.run([sys.executable, os.path.join(here, "objcmp.py"), t1, t2, "--none-took-ok"], capture_output=True, text=True)
ok = r.returncode == 0 and "nothing to compare" not in r.stdout
fails += not ok
print(("ok   " if ok else "FAIL ") + f"the same with --none-took-ok (an external module): exit status {r.returncode}")
shutil.rmtree(R, ignore_errors=True)
print(f"test-objcmp: {len(WANT) + 6} cases, {fails} failed")
sys.exit(1 if fails else 0)
