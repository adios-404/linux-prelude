#!/usr/bin/env python3
"""Tests of probe/datashift.py: small objects made with mkelf.py; each case says whether
the script must come out with "nothing else differs". The cases D1 to D9 are the
differences a review (13 Dec 2026) got past the first version."""
import os
import struct
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
sys.path.insert(0, os.path.join(here, "probe"))
from mkelf import build  # noqa: E402
import datashift  # noqa: E402

t = tempfile.mkdtemp(prefix="kfh-test-datashift-")
k = [0]


def pad(b, n=8):
    return b + b"\0" * (-len(b) % n)


def mk(fmt, extra_secs=(), tailpad=0, textflags=6, textalign=16, e_flags=0, fsize=8, fbind=1, cnt_name="cnt", extra_syms=(),
       text=b"\x90" * 8, bss=16, gap=0, fn_name="f", cnt=bytes(8), rel_add=0, fmt_name="print_fmt_ev", rodata=b"ro\0",
       rel_sym=3, rel_implicit=False, data_align=8):
    """.data = tbl (8 bytes, relocated against f) | gap | the format string | cnt.
    The text has one relocation: against symbol REL_SYM (3 = cnt, 2 = the format string,
    6 = the section symbol of .data) + REL_ADD; with REL_IMPLICIT it is a REL relocation
    against the section symbol, its addend being the bytes of the text."""
    k[0] += 1
    p = f"{t}/o{k[0]}.o"
    fmtp = pad(fmt)
    data = bytes(8) + bytes(gap) + fmtp + cnt + bytes(tailpad)
    foff = 8 + gap
    coff = foff + len(fmtp)
    secs = [dict(name=".text", type=1, flags=textflags, data=text, align=textalign),
            dict(name=".data", type=1, flags=3, data=data, align=data_align),
            dict(name=".bss", type=8, flags=3, data=b"", size=bss, align=8),
            dict(name=".rodata", type=1, flags=2, data=rodata)] + list(extra_secs)
    syms = [("tbl", 0, 1, 0, 2, 0, 8), (fmt_name, 0, 1, 0, 2, foff, len(fmt)), (cnt_name, 0, 1, 0, 2, coff, 8),
            ("buf", 0, 1, 0, 3, 0, 16), (fn_name, fbind, 2, 0, 1, 0, fsize), ("", 0, 3, 0, 2, 0, 0)] + list(extra_syms)
    # tbl points at f
    relas = {".data": [(0, 5, 1, 0)]}
    if rel_implicit:
        # user sections so far + this one; then the RELA section of .data, then .symtab
        symtab = len(secs) + 1 + len(relas) + 1
        secs.append(dict(name=".rel.text", type=9, flags=0x40, data=struct.pack("<QQ", 0, (6 << 32) | 1), align=8, link=symtab, info=1, entsize=16))
    else:
        relas[".text"] = [(0, rel_sym, 1, rel_add)]
    build(p, secs, syms, relas, e_flags=e_flags)
    return p


def twins(fmt, v1, v2):
    """.data = obj.1 / obj.2 (8 bytes each, at V1 and V2) | the format string; the text
    points at the symbol obj.1."""
    k[0] += 1
    p = f"{t}/o{k[0]}.o"
    secs = [dict(name=".text", type=1, flags=6, data=b"\x90" * 8, align=16),
            dict(name=".data", type=1, flags=3, data=b"\1" * 8 + b"\2" * 8 + pad(fmt), align=8)]
    syms = [("obj.1", 0, 1, 0, 2, v1, 8), ("obj.2", 0, 1, 0, 2, v2, 8), ("print_fmt_ev", 0, 1, 0, 2, 16, len(fmt))]
    build(p, secs, syms, {".text": [(0, 1, 1, 0)]})
    return p


U1, U3 = b"x < __UNIQUE_ID_x__99\0", b"x < __UNIQUE_ID_x__1000\0"
LONG = b"a %d b " + b"__compiletime_assert_999 " * 3 + b"\0"
LONGER = b"a %d b " + b"__compiletime_assert_1000 " * 3 + b"\0"
E1, E3 = b"x < __UNIQUE_ID_x__99 end\0", b"x < __UNIQUE_ID_x__1000 end\0"
LONG10 = b"a %d b " + b"__compiletime_assert_999 " * 10 + b"\0"
LONGER10 = b"a %d b " + b"__compiletime_assert_1000 " * 10 + b"\0"
CASES = [
    ("only the digits grew (same padded size)", mk(U1), mk(U3), True),
    ("only the digits grew, and what follows moved", mk(LONG), mk(LONGER), True),
    ("twice the same file: not the case the script is for", mk(U1), mk(U1), False),
    ("D1 .bss grew", mk(U1), mk(U3, bss=4096), False),
    ("D2 a function symbol: other size and binding", mk(U1), mk(U3, fsize=400, fbind=0), False),
    ("D2b a function renamed", mk(U1), mk(U3, fn_name="g"), False),
    ("D2c an extra global function symbol", mk(U1), mk(U3, extra_syms=[("evil", 1, 2, 0, 1, 0, 8)]), False),
    ("D3 .text with other flags and alignment", mk(U1), mk(U3, textflags=7, textalign=64), False),
    ("D4 an extra empty section", mk(U1), mk(U3, extra_secs=[dict(name=".extra", type=1, flags=0, data=b"")]), False),
    ("D5 other ELF flags", mk(U1), mk(U3, e_flags=0x1234), False),
    ("D6 4096 zero bytes more at the end of .data", mk(U1), mk(U3, tailpad=4096), False),
    ("D6b 64 zero bytes between two objects", mk(U1), mk(U3, gap=64), False),
    ("D7 a LOCAL object with other counter digits in its name (the judge's 'equiv' rule)", mk(U1, cnt_name="cnt_3"), mk(U3, cnt_name="cnt_7"), True),
    ("D7b a LOCAL object with another name", mk(U1, cnt_name="cnt"), mk(U3, cnt_name="dnt"), False),
    ("D9 digits in one file, a NUL in the other", mk(b"x < __UNIQUE_ID_x__12\0"), mk(b"x < __UNIQUE_ID_x__\0\0"), False),
    ("D10 digits in one file, nothing in the other", mk(b"x < __UNIQUE_ID_x__12\0"), mk(b"x < __UNIQUE_ID_x__\0"), False),
    ("another object of .data differs", mk(U1), mk(U3, cnt=b"\1" + bytes(7)), False),
    ("the format string differs outside the digits", mk(b"x < __UNIQUE_ID_x__99\0"), mk(b"y < __UNIQUE_ID_x__1000\0"), False),
    ("digits of a name that is not a generated one", mk(b"x < __get_user_1\0\0\0\0\0\0"), mk(b"x < __get_user_8\0\0\0\0\0\0"), False),
    ("an object that is not print_fmt_* differs in digits", mk(U1, fmt_name="fmt_ev"), mk(U3, fmt_name="fmt_ev"), False),
    ("a relocation points one byte further into the object behind", mk(LONG), mk(LONGER, rel_add=1), False),
    ("a relocation follows the moved object", mk(LONG), mk(LONGER, rel_add=0), True),
    ("non-zero bytes between two objects", mk(U1), mk(U3 + b"\0\0\7"), False),
    ("a read-only section differs", mk(U1), mk(U3, rodata=b"rw\0"), False),
    ("the code differs", mk(U1), mk(U3, text=b"\x90" * 7 + b"\xc3"), False),
    # the eighth review (13 Dec 2026)
    ("a pointer INTO the format string behind the digits: the same raw offset is another place", mk(E1, rel_sym=2, rel_add=21), mk(E3, rel_sym=2, rel_add=21), False),
    ("a pointer into the format string behind the digits that moved with them", mk(E1, rel_sym=2, rel_add=21), mk(E3, rel_sym=2, rel_add=23), True),
    ("a pointer into the format string in front of the digits", mk(E1, rel_sym=2, rel_add=2), mk(E3, rel_sym=2, rel_add=2), True),
    ("a pointer into the digits themselves", mk(E1, rel_sym=2, rel_add=20), mk(E3, rel_sym=2, rel_add=20), False),
    ("4 zero bytes more in front of an object, which is then less aligned", mk(U1), mk(U3, gap=4), False),
    ("40 zero bytes more in front of an object, in a section aligned to 64", mk(U1, data_align=64), mk(U3, gap=40, data_align=64), False),
    ("8 zero bytes more in front of an object that stays aligned", mk(U1), mk(U3, gap=8), False),
    ("a REL relocation into .data (its addend is in the bytes): not judged", mk(LONG, rel_implicit=True, text=struct.pack("<Q", 8 + len(pad(LONG)))),
     mk(LONGER, rel_implicit=True, text=struct.pack("<Q", 8 + len(pad(LONG)))), False),
    ("an explicit addend against the section symbol that follows the moved object", mk(LONG, rel_sym=6, rel_add=8 + len(pad(LONG))), mk(LONGER, rel_sym=6, rel_add=8 + len(pad(LONGER))), True),
    ("an explicit addend against the section symbol that did not follow", mk(LONG10, rel_sym=6, rel_add=8 + len(pad(LONG10))), mk(LONGER10, rel_sym=6, rel_add=8 + len(pad(LONG10))), False),
    # the ninth review: two local objects whose names differ in counter digits only
    ("two alike local objects, the text points at the first in both files", twins(U1, 0, 8), twins(U3, 0, 8), True),
    ("two alike local objects whose places are swapped in one file", twins(U1, 0, 8), twins(U3, 8, 0), False),
]
failed = 0
for name, a, b, want in CASES:
    reasons, _ = datashift.compare(a, b)
    got = not reasons
    if got != want:
        failed += 1
        print(f"FAIL {name}: got {'nothing else differs' if got else reasons[:2]}, wanted {'nothing else differs' if want else 'DIFFERS'}")
print(f"test-datashift: {len(CASES)} cases, {failed} failed")
sys.exit(1 if failed else 0)
