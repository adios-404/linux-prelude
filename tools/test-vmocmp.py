#!/usr/bin/env python3
"""Tests of vmocmp.py: small linked-object look-alikes made with mkelf.py. Each case says
whether the two files must come out equal."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkelf import build  # noqa: E402
import vmocmp  # noqa: E402

t = tempfile.mkdtemp(prefix="kfh-test-vmocmp-")
n = [0]
A, B, C = b"alpha\0", b"beta-longer\0", b"gamma\0"
U1, U2 = b"x < __UNIQUE_ID_x__963\0", b"x < __UNIQUE_ID_x__976\0"


def mk(strs, ptrs, text=b"\x90\x90\x90\x90\x90\x90\x90\x90\xc3", code_rel=(), syms=(), data_extra=b"", rodata=None, extra=(), salign=1):
    """strs: the bytes of .rodata.str1.1; ptrs: offsets into it that .data points at
    (absolute relocations against the section symbol); code_rel: (place, addend) of
    PC-relative relocations in .text against the section symbol."""
    n[0] += 1
    p = os.path.join(t, f"v{n[0]}.o")
    secs = [dict(name=".text", type=1, flags=6, data=text, align=16),
            dict(name=".rodata.str1.1", type=1, flags=0x32, data=strs, entsize=1, align=salign),
            dict(name=".data", type=1, flags=3, data=bytes(8 * len(ptrs)) + data_extra, align=8)]
    if rodata is not None:
        secs.append(dict(name=".rodata", type=1, flags=2, data=rodata))
    secs += list(extra)
    # symbol 1 is the section symbol of the strings
    allsyms = [("", 0, 3, 0, 2, 0, 0)] + list(syms)
    relas = {".data": [(8 * k, 1, 1, off) for k, off in enumerate(ptrs)]}
    if code_rel:
        relas[".text"] = [(place, 1, 2, add) for place, add in code_rel]
    build(p, secs, allsyms, relas)
    return p


def off(strs, s):
    return strs.index(s)


AB, BA = A + B + C, C + B + A
CASES = [
    ("twice the same file", mk(AB, [0, 6]), mk(AB, [0, 6]), True),
    ("strings in another order, pointers follow", mk(AB, [off(AB, A), off(AB, B)]), mk(BA, [off(BA, A), off(BA, B)]), True),
    ("strings in another order, one pointer names another string", mk(AB, [off(AB, A), off(AB, B)]), mk(BA, [off(BA, A), off(BA, C)]), False),
    ("strings in another order, pointers NOT moved", mk(AB, [off(AB, A), off(AB, B)]), mk(BA, [off(AB, A), off(AB, B)]), False),
    ("a symbol in the strings with the SAME value while the strings moved", mk(AB, [], syms=[("s", 0, 1, 0, 2, off(AB, C), 0)]), mk(BA, [], syms=[("s", 0, 1, 0, 2, off(AB, C), 0)]), False),
    ("a pointer into the middle of the same string", mk(AB, [off(AB, B) + 5]), mk(BA, [off(BA, B) + 5]), True),
    ("a pointer into the middle, one byte further in one file", mk(AB, [off(AB, B) + 5]), mk(BA, [off(BA, B) + 6]), False),
    ("counter digits in a string, and it moved", mk(A + U1, [off(A + U1, U1)]), mk(U2 + A, [0]), True),
    ("a string with other text", mk(A + B, [0]), mk(A + b"beta-LONGER\0", [0]), False),
    ("one digit more in a generated name (same total size)", mk(b"__UNIQUE_ID_x__99 \0", [0]), mk(b"__UNIQUE_ID_x__100\0", [0]), False),
    ("digits of a name that is not generated", mk(b"__get_user_1\0", [0]), mk(b"__get_user_8\0", [0]), False),
    ("a byte of code differs", mk(AB, [0]), mk(AB, [0], text=b"\x90\x90\x90\x90\x90\x90\x90\x91\xc3"), False),
    ("PC-relative in code: the string moved, the reference follows", mk(AB, [], code_rel=[(2, off(AB, B) - 4)]), mk(BA, [], code_rel=[(2, off(BA, B) - 4)]), True),
    ("PC-relative in code: names another string", mk(AB, [], code_rel=[(2, off(AB, B) - 4)]), mk(BA, [], code_rel=[(2, off(BA, A) - 4)]), False),
    ("PC-relative in code, before the section's start in one file", mk(AB, [], code_rel=[(2, off(AB, A) - 4)]), mk(BA, [], code_rel=[(2, off(BA, A) - 9)]), False),
    ("a local symbol in the strings that moved with its string", mk(AB, [], syms=[("s", 0, 1, 0, 2, off(AB, B), 0)]), mk(BA, [], syms=[("s", 0, 1, 0, 2, off(BA, B), 0)]), True),
    ("a symbol in the strings that names another string", mk(AB, [], syms=[("s", 0, 1, 0, 2, off(AB, B), 0)]), mk(BA, [], syms=[("s", 0, 1, 0, 2, off(BA, C), 0)]), False),
    ("a local name with other counter digits", mk(AB, [0], syms=[("__UNIQUE_ID_x_12", 0, 1, 0, 3, 0, 8)]), mk(AB, [0], syms=[("__UNIQUE_ID_x_31", 0, 1, 0, 3, 0, 8)]), True),
    ("a GLOBAL name with other digits", mk(AB, [0], syms=[("f_1", 1, 1, 0, 3, 0, 8)]), mk(AB, [0], syms=[("f_2", 1, 1, 0, 3, 0, 8)]), False),
    ("a symbol outside the strings with another value", mk(AB, [0], syms=[("v", 0, 1, 0, 3, 0, 4)]), mk(AB, [0], syms=[("v", 0, 1, 0, 3, 4, 4)]), False),
    ("digits in a tracepoint format in .data", mk(AB, [0], data_extra=U1, syms=[("print_fmt_x", 0, 1, 0, 3, 8, len(U1))]), mk(AB, [0], data_extra=U2, syms=[("print_fmt_x", 0, 1, 0, 3, 8, len(U2))]), True),
    ("the same digits in .data inside another object", mk(AB, [0], data_extra=U1, syms=[("other_x", 0, 1, 0, 3, 8, len(U1))]), mk(AB, [0], data_extra=U2, syms=[("other_x", 0, 1, 0, 3, 8, len(U2))]), False),
    ("digits of a generated name in .rodata", mk(AB, [0], rodata=U1), mk(AB, [0], rodata=U2), True),
    ("another byte in .rodata", mk(AB, [0], rodata=b"\1\2\3\4"), mk(AB, [0], rodata=b"\1\2\3\5"), False),
    # from the review of 13 Dec 2026
    ("an end-of-string pointer (at the NUL) of the same string", mk(AB, [off(AB, B) + len(B) - 1]), mk(BA, [off(BA, B) + len(B) - 1]), True),
    ("an end-of-string pointer of ANOTHER string", mk(AB, [off(AB, B) + len(B) - 1]), mk(BA, [off(BA, A) + len(A) - 1]), False),
    ("a symbol at the NUL of another string", mk(AB, [], syms=[("s", 0, 1, 0, 2, off(AB, B) + len(B) - 1, 0)]), mk(BA, [], syms=[("s", 0, 1, 0, 2, off(BA, A) + len(A) - 1, 0)]), False),
    ("PC-relative in code with a byte after the operand (addend -5): lands on a NUL, not judged",
     mk(AB, [], code_rel=[(2, off(AB, B) - 5)]), mk(BA, [], code_rel=[(2, off(BA, A) - 5)]), False),
    ("a '.long str - .' inside code (addend 0), two strings with the same tail",
     mk(b"AAAA-same-tail\0" + A, [], code_rel=[(2, 0)]), mk(A + b"BBBB-same-tail\0", [], code_rel=[(2, len(A))]), False),
    ("PC-relative in code into the middle of the same string: not judged", mk(AB, [], code_rel=[(2, off(AB, B) + 5 - 4)]), mk(BA, [], code_rel=[(2, off(BA, B) + 5 - 4)]), False),
    ("a section of a type the tool cannot read (compressed relocations)", mk(AB, [0], extra=[dict(name=".crel.data", type=0x40000014, flags=0, data=b"\1\2\3")]),
     mk(AB, [0], extra=[dict(name=".crel.data", type=0x40000014, flags=0, data=b"\1\2\3")]), False),
    ("a string twice in one file, once in the other", mk(A + A + B, [0]), mk(A + B + B"" + b"beta-\0", [0]), False),
]
# a generated name with another NUMBER of digits: only with strlen=True
L1, L2 = b"x < __compiletime_assert_689(void)\0", b"x < __compiletime_assert_1043(void)\0"
S1, S2 = A + L1 + B, A + L2 + B
LEN = [
    ("one digit more in a generated name, the string behind it moved, pointers follow", mk(S1, [0, off(S1, L1), off(S1, B)]), mk(S2, [0, off(S2, L2), off(S2, B)]), False, True),
    ("the same, but the pointer to the string behind it did not move", mk(S1, [off(S1, B)]), mk(S2, [off(S1, B)]), False, False),
    ("another number of digits in a name that is not generated", mk(A + b"mask_99\0" + B, [0]), mk(A + b"mask_100\0" + B, [0]), False, False),
    ("another number of digits AND another word", mk(S1, [0]), mk(A + b"y < __compiletime_assert_1043(void)\0" + B, [0]), False, False),
    ("another number of digits in .rodata (not merged strings): sizes differ", mk(AB, [0], rodata=L1), mk(AB, [0], rodata=L2), False, False),
    ("another number of digits, and a byte of code differs", mk(S1, [0]), mk(S2, [0], text=b"\x90\x90\x90\x90\x90\x90\x90\x91\xc3"), False, False),
]
LEN += [
    # from the review of the strlen mode
    ("a string that holds '#' where the other has digits", mk(A + b"x < __compiletime_assert_#(void)\0" + B, [0]), mk(S2, [0]), False, False),
    ("the same with one digit", mk(b"__compiletime_assert_#\0", [0]), mk(b"__compiletime_assert_7\0", [0]), False, False),
    ("a last string without its NUL against the same with it", mk(A + b"beta", [0]), mk(A + b"beta\0", [0]), False, False),
]
# GCC's aligned string sections: each string padded to 8 bytes with NULs
def pad8(*strs):
    out = b""
    for x in strs:
        out += x
        out += b"\0" * (-len(out) % 8)
    return out


P1, P2 = pad8(A, L1, B), pad8(A, L2, B)
LEN += [
    ("an aligned string section: one digit more, other padding, pointers follow", mk(P1, [0, P1.index(L1), P1.index(B)], salign=8), mk(P2, [0, P2.index(L2), P2.index(B)], salign=8), False, True),
    ("the same section declared unaligned: the padding counts as strings", mk(P1, [0, P1.index(L1), P1.index(B)]), mk(P2, [0, P2.index(L2), P2.index(B)]), False, False),
    ("aligned, and a real string was dropped", mk(pad8(A, L1, B, C), [0], salign=8), mk(pad8(A, L2, B), [0], salign=8), False, False),
    # a pointer at a padding NUL reads as the empty string in both files, wherever it stands
    ("aligned, pointers at padding NULs (the empty string in both)", mk(P1, [P1.index(B) + len(B)], salign=8), mk(P2, [P2.index(A) + len(A)], salign=8), False, True),
    ("aligned, a pointer at padding in one file and at a string in the other", mk(P1, [P1.index(B) + len(B)], salign=8), mk(P2, [P2.index(B)], salign=8), False, False),
    # the seventh review (13 Dec 2026): with "empty strings are not counted" an aligned section could grow by any number of NULs
    ("aligned, 64 NUL bytes more at the end", mk(P1, [0], salign=8), mk(P1 + bytes(64), [0], salign=8), False, False),
    ("aligned, 8 NUL bytes more at the start, pointers follow", mk(P1, [0, P1.index(B)], salign=8), mk(bytes(8) + P1, [8, 8 + P1.index(B)], salign=8), False, False),
    ("aligned in one file, packed without padding in the other", mk(P1, [0, P1.index(B)], salign=8), mk(A + L1 + B, [0, len(A + L1)], salign=8), False, False),
    ("aligned, one digit more AND 8 NUL bytes more at the end", mk(P1, [0], salign=8), mk(P2 + bytes(8), [0], salign=8), False, False),
    ("aligned, a real empty string in both, one digit more", mk(pad8(A, b"\0", L1, B), [0], salign=8), mk(pad8(A, b"\0", L2, B), [0], salign=8), False, True),
    ("aligned, a real empty string in one file only, one digit more", mk(pad8(A, b"\0", L1, B), [0], salign=8), mk(pad8(A, L2, B), [0], salign=8), False, False),
    ("aligned, the last string not padded to a step, one digit more", mk(pad8(A, L1) + B, [0], salign=8), mk(pad8(A, L2) + B, [0], salign=8), False, True),
    # the eighth review: NULs after the last string that fill no step, or a step in one file only
    ("aligned, one NUL more after the last string", mk(b"abc\0", [0], salign=8), mk(b"abc\0\0", [0], salign=8), False, False),
    ("aligned, the last step filled with NULs in one file only", mk(b"abc\0", [0], salign=8), mk(b"abc\0" + bytes(4), [0], salign=8), False, False),
    ("aligned, both files fill the last step, one digit more", mk(pad8(A, L1, B), [0], salign=8), mk(pad8(A, L2, B), [0], salign=8), False, True),
    ("aligned, one file ends at the last NUL and the other fills the step, one digit more", mk(pad8(A, L1) + B, [0], salign=8), mk(pad8(A, L2, B), [0], salign=8), False, False),
]
fails = 0
for name, a, b, want, want_len in LEN:
    got = (not vmocmp.compare(a, b, out=lambda *_: None), not vmocmp.compare(a, b, out=lambda *_: None, strlen=True))
    ok = got == (want, want_len)
    fails += not ok
    print(("ok  " if ok else "FAIL"), name + ":", "equal" if got[0] else "differ", "/ with strlen:", "equal" if got[1] else "differ")
for name, a, b, want in CASES:
    got = not vmocmp.compare(a, b, out=lambda *_: None)
    ok = got == want
    fails += not ok
    print(("ok  " if ok else "FAIL"), name + ":", "equal" if got else "differ")
print(f"test-vmocmp: {len(CASES) + len(LEN)} cases, {fails} failed")
sys.exit(1 if fails else 0)
