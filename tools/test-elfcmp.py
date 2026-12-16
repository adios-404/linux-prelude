#!/usr/bin/env python3
"""test-elfcmp.py: cases for elfcmp.py (strict_equiv, loose_equal, same_layout,
only_srcversion), most of them pairs that must NOT pass as equal (from the review of
12 Dec 2026, evening). Runs anywhere; prints one line per case."""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import elfcmp  # noqa: E402
from mkelf import build, build32  # noqa: E402

t = tempfile.mkdtemp(prefix="kfh-test-elf-")
n = [0]


def mk(**kw):
    n[0] += 1
    p = os.path.join(t, f"o{n[0]}.o")
    build(p, **kw)
    return p


TEXT = dict(name=".text", type=1, flags=6, data=b"\xe8\0\0\0\0\xc3")


def call(sym, bind=1, other=0, typ=0):
    return mk(secs=[TEXT], syms=[(sym, bind, typ, other, 0, 0, 0)], relas={".text": [(1, 1, 4, -4)]})


def defined(sym, bind=1):
    return mk(secs=[TEXT], syms=[(sym, bind, 2, 0, 1, 0, 6)])


def two_locals(n1, n2):
    return mk(secs=[dict(TEXT, data=b"\x90\xc3")], syms=[(n1, 0, 2, 0, 1, 0, 1), (n2, 0, 2, 0, 1, 1, 1)])


def mod(ver, **sec):
    return mk(secs=[dict(name=".modinfo", type=1, flags=2, data=b"license=GPL\0srcversion=" + ver + b"\0"),
                    dict(name=".data", type=1, flags=3, data=b"\0" * 16, **sec)])


def mod2(lic, ver):
    return mk(secs=[dict(name=".modinfo", type=1, flags=2, data=b"license=" + lic + b"\0srcversion=" + ver + b"\0")])


def ordered(names, target, code=b"\xe8\0\0\0\0\xc3", bind=1):
    """A call to TARGET; the undefined symbols NAMES in the given order."""
    return mk(secs=[dict(TEXT, data=code)], syms=[(n, bind, 0, 0, 0, 0, 0) for n in names],
              relas={".text": [(1, names.index(target) + 1, 4, -4)]})


def m32(code=b"\x90\xc3", dbg=b"abc\0", sym="f"):
    n[0] += 1
    p = os.path.join(t, f"o{n[0]}.o")
    build32(p, [dict(TEXT, data=code), dict(name=".debug_str", data=dbg)], [(sym, 1, 2, 0, 1, 0, 2)])
    return p


TX = dict(name=".text.f", type=1, flags=6, data=b"\x90\xc3", align=16)
TY = dict(name=".text.g", type=1, flags=6, data=b"\xc3\xc3", align=16)
WF, WG = ("f", 2, 2, 0, 1, 0, 2), ("g", 2, 2, 0, 2, 0, 2)


def grp(info, syms):
    """Two text sections and a group section whose name is symbol number INFO."""
    return mk(secs=[TX, TY, dict(name=".group", type=17, data=struct.pack("<II", 1, 1), align=4, entsize=4, info=info, link=4)], syms=syms)


def linked(link):
    return mk(secs=[TX, TY, dict(name="__pfe", type=1, flags=0x82, data=b"\0" * 8, align=8, link=link)],
              syms=[("f", 1, 2, 0, 1, 0, 2), ("g", 1, 2, 0, 2, 0, 2)])


T16 = dict(name=".text", type=1, flags=6, data=b"\x90\xc3", align=16)


def marked(order, typ=0x6FFF4C03, name=".llvm_addrsig", **kw):
    """f and g in the given order in the symbol table, and a section that names symbol
    number 1 as plain bytes."""
    return mk(secs=[T16, dict(name=name, type=typ, flags=0x80000000 if typ == 0x6FFF4C03 else 0x40, data=b"\x01", link=3, align=1, **kw)],
              syms=[(x, 1, 2, 0, 1, {"f": 0, "g": 1}[x], 1) for x in order])


def absolute(bind, other, size, name="__crc_foo"):
    return mk(secs=[T16], syms=[(name, bind, 0, other, 0xFFF1, 0x1234, size)])


def into_debug(text):
    """A kept section with a relocation that points into .debug_str."""
    return mk(secs=[T16, dict(name=".rodata", type=1, flags=2, data=b"\0" * 8, align=8), dict(name=".debug_str", type=1, flags=0x30, data=text, align=1)],
              syms=[("p", 1, 1, 0, 2, 0, 8), ("", 0, 3, 0, 3, 0, 0)], relas={".rodata": [(0, 2, 1, 0)]})


def applies_to(info):
    """.rela.text, with its "applies to" field set to section number INFO."""
    p = mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8, align=8)], syms=[("ext", 1, 0, 0, 0, 0, 0)], relas={".text": [(0, 1, 1, 0)]})
    with open(p, "r+b") as f:
        d = bytearray(f.read())
        shoff, = struct.unpack_from("<Q", d, 0x28)
        for i in range(struct.unpack_from("<H", d, 0x3C)[0]):
            if struct.unpack_from("<I", d, shoff + i * 64 + 4)[0] == 4:
                struct.pack_into("<I", d, shoff + i * 64 + 44, info)
        f.seek(0)
        f.write(d)
    return p


def gcov(stamp=b"\x7a\xba\x1c\x6b", check=b"\xa6\x69\x1a\x73", tag=b"*25B", tail=b"\0" * 16, code=b"\x90\xc3", pointer=True, init=True):
    """An object with GCC's coverage record in .data: version, 12 zero bytes, stamp,
    checksum, then the pointer to the file name (a relocation), and a call for
    __gcov_init. pointer=False, init=False: something that only looks like one."""
    return mk(secs=[dict(TEXT, data=code), dict(name=".data", type=1, flags=3, data=b"\0" * 8 + tag + bytes(12) + stamp + check + tail, align=8)],
              syms=[("__gcov_init" if init else "other_fn", 1, 0, 0, 0, 0, 0)], relas={".data": [(32, 1, 1, 0)]} if pointer else None)


def strsec(text, extra=b""):
    return mk(secs=[T16, dict(name=".rodata.str1.1", type=1, flags=0x32, data=text, entsize=1), dict(name=".data", type=1, flags=3, data=b"\0" * 8 + extra, align=8)])


def padsec(n, align, name=".data", flags=3, type=1, entsize=0, syms=(), more=None):
    secs = [T16, dict(name=name, type=type, flags=flags, data=b"\0" * n, align=align, entsize=entsize)]
    if more is not None:
        secs.append(dict(name=name, type=type, flags=flags, data=b"\0" * more, align=align, entsize=entsize))
    return mk(secs=secs, syms=list(syms))


S1 = dict(name=".t", type=1, flags=6, data=b"\x90\xc3", align=1)
S2 = dict(name=".t", type=1, flags=6, data=b"\xcc\xc3", align=1)
cut = mk(secs=[TEXT])
with open(cut, "r+b") as f:
    f.truncate(100)
bad_index = mk(secs=[TEXT], syms=[("foo", 1, 0, 0, 0, 0, 0)], relas={".text": [(1, 9, 4, -4)]})

# (name, a, b, {function: expected})  S strict_equiv, L loose_equal, Y same_layout, V only_srcversion
ALL_NO = {"S": False, "L": False, "Y": False, "V": False}
CASES = [
    ("identical", mk(secs=[TEXT]), mk(secs=[TEXT]), {"S": True, "L": True, "Y": True, "V": False}),
    ("alignment of .text 16 against 1", mk(secs=[dict(TEXT, align=16)]), mk(secs=[dict(TEXT, align=1)]), ALL_NO),
    ("a call to __get_user_1 against __get_user_8", call("__get_user_1"), call("__get_user_8"), ALL_NO),
    ("an undefined symbol global against weak", call("foo", bind=1), call("foo", bind=2), ALL_NO),
    ("an undefined symbol default against hidden", call("foo", other=0), call("foo", other=2), ALL_NO),
    ("an undefined symbol function against object", call("foo", typ=2), call("foo", typ=1), ALL_NO),
    ("a global function global_1 against global_2", defined("global_1"), defined("global_2"), ALL_NO),
    ("a local function f_1 against f_2 (counter digits)", defined("f_1", 0), defined("f_2", 0), {"S": True, "L": True, "Y": True, "V": False}),
    ("a local function f_1 against g_1", defined("f_1", 0), defined("g_1", 0), ALL_NO),
    ("two local names exchanged (the stated limit of equiv)", two_locals("f_1", "f_2"), two_locals("f_2", "f_1"), {"S": True, "L": True, "Y": True}),
    ("code bytes differ", mk(secs=[dict(TEXT, data=b"\x90\xc3")]), mk(secs=[dict(TEXT, data=b"\xcc\xc3")]), {"S": False, "L": False, "Y": True, "V": False}),
    ("srcversion string only", mod2(b"GPL", b"A" * 8), mod2(b"GPL", b"B" * 8), {"S": False, "L": False, "V": True}),
    ("srcversion and license", mod2(b"GPL", b"A" * 8), mod2(b"MIT", b"B" * 8), {"V": False}),
    ("srcversion, and alignment and entry size of .data", mod(b"A" * 8, align=8, entsize=0), mod(b"B" * 8, align=1, entsize=8), ALL_NO),
    ("the same two undefined symbols in another order, the call names the same one", ordered(["foo", "bar"], "foo"), ordered(["bar", "foo"], "foo"),
     {"S": False, "O": True, "L": True}),
    ("the same, but the call names the other one", ordered(["foo", "bar"], "foo"), ordered(["bar", "foo"], "bar"), {"S": False, "O": False, "L": False}),
    ("another order and a code byte differs", ordered(["foo", "bar"], "foo"), ordered(["bar", "foo"], "foo", code=b"\xe8\0\0\0\0\x90"), {"O": False}),
    ("another order and one symbol weak", ordered(["foo", "bar"], "foo"), ordered(["bar", "foo"], "foo", bind=2), {"O": False}),
    ("identical files are not 'another order' material but pass", mk(secs=[TEXT]), mk(secs=[TEXT]), {"O": True}),
    ("32-bit files (real-mode code): identical", m32(), m32(), {"S": True, "L": True, "D": True, "Y": True}),
    ("32-bit files: only a debug section differs", m32(dbg=b"abc\0"), m32(dbg=b"xyz\0"), {"S": False, "L": False, "D": True}),
    ("32-bit files: code differs", m32(code=b"\x90\xc3"), m32(code=b"\xcc\xc3"), {"S": False, "L": False, "D": False}),
    ("32-bit files: a global name differs", m32(sym="f"), m32(sym="g"), {"S": False, "L": False, "D": False, "Y": False}),
    ("a 32-bit file against a 64-bit one", m32(), mk(secs=[dict(TEXT, data=b"\x90\xc3")]), {"S": False, "L": False, "D": False, "Y": False}),
    ("only the size of a debug section differs: layout", mk(secs=[TEXT, dict(name=".debug_str", data=b"abc\0")]), mk(secs=[TEXT, dict(name=".debug_str", data=b"abcdef\0")]),
     {"Y": False, "YD": True}),
    ("the size of a debug section and of .data differ: layout", mk(secs=[TEXT, dict(name=".data", flags=3, data=b"1"), dict(name=".debug_str", data=b"abc\0")]),
     mk(secs=[TEXT, dict(name=".data", flags=3, data=b"12"), dict(name=".debug_str", data=b"abcdef\0")]), {"Y": False, "YD": False}),
    # from the third review
    ("a group named by symbol 1, and the two symbols exchanged in the table", grp(1, [WF, WG]), grp(1, [WG, WF]), {"O": False, "S": False, "L": False}),
    ("the same group, the symbols in another order, the group still named by f", grp(1, [WF, WG]), grp(2, [WG, WF]), {"O": True, "S": False, "L": True}),
    ("two text sections in another order in the section table", mk(secs=[TX, TY], syms=[("f", 1, 2, 0, 1, 0, 2), ("g", 1, 2, 0, 2, 0, 2)]),
     mk(secs=[TY, TX], syms=[("f", 1, 2, 0, 2, 0, 2), ("g", 1, 2, 0, 1, 0, 2)]), {"S": False, "O": False, "L": False, "D": False, "Y": True}),
    ("a common symbol of size 4 against 64", mk(secs=[TX], syms=[("x", 1, 1, 0, 0xFFF2, 4, 4)]), mk(secs=[TX], syms=[("x", 1, 1, 0, 0xFFF2, 4, 64)]),
     {"S": False, "O": False, "L": False, "D": False}),
    ("a table section linked to another text section", linked(1), linked(2), {"S": False, "O": False, "L": False, "D": False}),
    ("ELF header flags", mk(secs=[TEXT], e_flags=0), mk(secs=[TEXT], e_flags=4), ALL_NO),
    ("a file cut short against itself whole", cut, mk(secs=[TEXT]), ALL_NO),
    ("a relocation that names a symbol that is not there (both files)", bad_index, bad_index, {"L": False}),
    # from the fourth review (12 Dec 2026, night)
    (".llvm_addrsig marks symbol 1, and the two symbols are exchanged in the table", marked(["f", "g"]), marked(["g", "f"]), {"O": False, "L": False, "S": False}),
    (".llvm_addrsig: the same (control)", marked(["f", "g"]), marked(["f", "g"]), {"L": True, "S": True}),
    ("a section of an unknown kind that names symbol 1, symbols exchanged", marked(["f", "g"], typ=0x40000014, name=".crel.text", info=1),
     marked(["g", "f"], typ=0x40000014, name=".crel.text", info=1), {"O": False, "L": False, "D": False}),
    ("an absolute symbol global against local", absolute(1, 0, 0), absolute(0, 0, 0), {"L": False, "D": False}),
    ("an absolute symbol default against hidden", absolute(1, 0, 0), absolute(1, 2, 0), {"L": False}),
    ("an absolute symbol of size 0 against 8", absolute(1, 0, 0), absolute(1, 0, 8), {"L": False}),
    ("__kcfi_typeid_x weak against global, same value", absolute(2, 0, 0, "__kcfi_typeid_x"), absolute(1, 0, 0, "__kcfi_typeid_x"), {"L": False}),
    ("a LOADED section named .debug_tbl with other contents", mk(secs=[T16, dict(name=".debug_tbl", type=1, flags=2, data=b"\x01\0\0\0", align=4)], syms=[("tbl", 1, 1, 0, 2, 0, 4)]),
     mk(secs=[T16, dict(name=".debug_tbl", type=1, flags=2, data=b"\x02\0\0\0", align=4)], syms=[("tbl", 1, 1, 0, 2, 0, 4)]), {"L": False, "D": False}),
    ("a kept section points into .debug_str, whose text differs", into_debug(b"abc\0"), into_debug(b"xyz\0"), {"L": False, "D": False}),
    ("relocations that apply to .text against the same that apply to .data", applies_to(1), applies_to(2), {"L": False, "D": False, "S": False, "O": False}),
    ("two sections of one name with other code, and f and g exchange them", mk(secs=[S1, S2], syms=[("f", 1, 2, 0, 1, 0, 2), ("g", 1, 2, 0, 2, 0, 2)]),
     mk(secs=[S1, S2], syms=[("f", 1, 2, 0, 2, 0, 2), ("g", 1, 2, 0, 1, 0, 2)]), {"O": False, "L": False, "Y": False}),
    ("an extra undefined symbol nobody uses: loose allows it, undefined_diff() lists it", mk(secs=[T16]), mk(secs=[T16], syms=[("extra_sym", 1, 0, 0, 0, 0, 0)]), {"L": True, "U": False}),
    ("no extra undefined symbol (control)", call("foo"), call("foo"), {"U": True}),
    # found on a real Clang allmodconfig build: LLVM's basic block address map is plain data
    ("a basic block address map section, identical apart from a local name's digits",
     mk(secs=[T16, dict(name=".llvm_bb_addr_map", type=0x6FFF4C0A, flags=0x80, data=b"\x02\x00" + bytes(8) + b"\x01\x00\x00\x02\x01", link=1)], syms=[("f_1", 0, 2, 0, 1, 0, 2)]),
     mk(secs=[T16, dict(name=".llvm_bb_addr_map", type=0x6FFF4C0A, flags=0x80, data=b"\x02\x00" + bytes(8) + b"\x01\x00\x00\x02\x01", link=1)], syms=[("f_2", 0, 2, 0, 1, 0, 2)]),
     {"S": True, "L": True}),
    ("a basic block address map section with another block size",
     mk(secs=[T16, dict(name=".llvm_bb_addr_map", type=0x6FFF4C0A, flags=0x80, data=b"\x02\x00" + bytes(8) + b"\x01\x00\x00\x02\x01", link=1)], syms=[("f_1", 0, 2, 0, 1, 0, 2)]),
     mk(secs=[T16, dict(name=".llvm_bb_addr_map", type=0x6FFF4C0A, flags=0x80, data=b"\x02\x00" + bytes(8) + b"\x01\x00\x00\x03\x01", link=1)], syms=[("f_1", 0, 2, 0, 1, 0, 2)]),
     {"S": False, "L": False}),
    # the build attributes Clang 23 writes into every arm64 object (16 Dec 2026): plain data,
    # but only on ARM and AArch64 objects
    ("arm64 objects with the same build attributes section, a local name's digits differ",
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A\x1b\0\0\0aeabi_pauthabi\0\x01\x00\x01\x00")], syms=[("f_1", 0, 2, 0, 1, 0, 2)], machine=183),
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A\x1b\0\0\0aeabi_pauthabi\0\x01\x00\x01\x00")], syms=[("f_2", 0, 2, 0, 1, 0, 2)], machine=183),
     {"S": True, "L": True}),
    ("arm64 objects whose build attributes differ in one byte",
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A\x1b\0\0\0aeabi_pauthabi\0\x01\x00\x01\x00")], syms=[("f_1", 0, 2, 0, 1, 0, 2)], machine=183),
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A\x1b\0\0\0aeabi_pauthabi\0\x01\x00\x02\x00")], syms=[("f_2", 0, 2, 0, 1, 0, 2)], machine=183),
     {"S": False, "L": False}),
    ("32-bit ARM machine number with the same attributes (they can name symbols there)",
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A")], syms=[("f_1", 0, 2, 0, 1, 0, 2)], machine=40),
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A")], syms=[("f_2", 0, 2, 0, 1, 0, 2)], machine=40),
     {"S": True, "L": False}),
    # strict_equiv compares every section byte for byte and the symbol table entry by entry,
    # so it may take any section type; the looser checks must refuse what they cannot read
    ("x86-64 objects with a section of the same type number (not build attributes there)",
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A")], syms=[("f_1", 0, 2, 0, 1, 0, 2)]),
     mk(secs=[T16, dict(name=".ARM.attributes", type=0x70000003, data=b"A")], syms=[("f_2", 0, 2, 0, 1, 0, 2)]),
     {"S": True, "L": False}),
    # counter digits inside a string constant (a wider prelude, 13 Dec 2026)
    ("a string with the text of a macro expansion: other counter digits, as many", strsec(b"x = __UNIQUE_ID_x_727 > 3\0"), strsec(b"x = __UNIQUE_ID_x_861 > 3\0"), {"S": False, "SS": True}),
    ("the same with one digit more (everything behind it moves)", strsec(b"x = __UNIQUE_ID_x_99 > 3\0\0"), strsec(b"x = __UNIQUE_ID_x_100 > 3\0"), {"S": False, "SS": False}),
    ("a string with another number that follows no underscore", strsec(b"CPU 0: bad\0"), strsec(b"CPU 1: bad\0"), {"S": False, "SS": False}),
    ("a string with another word", strsec(b"x_12 is bad\0"), strsec(b"y_12 is bad\0"), {"SS": False}),
    ("digits after an underscore in a name that is not a generated one", strsec(b"error_12 seen\0"), strsec(b"error_13 seen\0"), {"SS": False}),
    ("a generated name with other letters, not digits", strsec(b"__UNIQUE_ID_x_727\0"), strsec(b"__UNIQUE_ID_y_727\0"), {"SS": False}),
    ("the text of a macro expansion in .rodata (KASAN: a string constant is a plain object there)",
     mk(secs=[T16, dict(name=".rodata", type=1, flags=2, data=b"__compiletime_assert_1451(void)\0")]), mk(secs=[T16, dict(name=".rodata", type=1, flags=2, data=b"__compiletime_assert_1470(void)\0")]), {"S": False, "SS": True}),
    ("other digits in .rodata that end no generated name",
     mk(secs=[T16, dict(name=".rodata", type=1, flags=2, data=b"id_727\0\0")]), mk(secs=[T16, dict(name=".rodata", type=1, flags=2, data=b"id_861\0\0")]), {"SS": False}),
    ("such digits in a data section that is not read-only data",
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"__UNIQUE_ID_x_727\0")]), mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"__UNIQUE_ID_x_861\0")]), {"SS": False}),
    # found on a real allmodconfig build (12 Dec 2026, night)
    ("GCC's coverage record: only the time stamp differs", gcov(), gcov(stamp=b"\x0b\xca\x22\x6b"), {"G": True, "S": False, "L": False}),
    ("coverage record: stamp and checksum differ", gcov(), gcov(stamp=b"\x0b\xca\x22\x6b", check=b"\xa7\x69\x1a\x73"), {"G": False}),
    ("coverage record: stamp and a byte further on in .data differ", gcov(), gcov(stamp=b"\x0b\xca\x22\x6b", tail=b"\0" * 7 + b"\1"), {"G": False}),
    ("coverage record: stamp and code differ", gcov(), gcov(stamp=b"\x0b\xca\x22\x6b", code=b"\xcc\xc3"), {"G": False}),
    ("four bytes differ where no version word stands in front", gcov(tag=b"\0\0\0\0"), gcov(tag=b"\0\0\0\0", stamp=b"\x0b\xca\x22\x6b"), {"G": False}),
    ("coverage record: identical (nothing to explain)", gcov(), gcov(), {"G": False, "S": True}),
    # from the fifth review (13 Dec 2026)
    ("a table row that looks like a version word, a number after it differs, no pointer behind it", gcov(pointer=False), gcov(pointer=False, stamp=b"\x0b\xca\x22\x6b"), {"G": False}),
    ("the same shape in an object that does not call for __gcov_init", gcov(init=False), gcov(init=False, stamp=b"\x0b\xca\x22\x6b"), {"G": False}),
    ("the text of a call of __get_user_1 against __get_user_8 in a string", strsec(b"__get_user_1(x)\0"), strsec(b"__get_user_8(x)\0"), {"SS": False}),
    ("a generated name with a '#' where the other has a digit", strsec(b"__UNIQUE_ID_x_#\0"), strsec(b"__UNIQUE_ID_x_1\0"), {"SS": False}),
    ("such digits in a constant pool (.rodata.cst8)",
     mk(secs=[T16, dict(name=".rodata.cst8", type=1, flags=0x12, data=b"__UNIQUE_ID_x_1\0", entsize=8)]), mk(secs=[T16, dict(name=".rodata.cst8", type=1, flags=0x12, data=b"__UNIQUE_ID_x_9\0", entsize=8)]), {"SS": False}),
    ("a tracepoint's format string in .data (print_fmt_x) with other counter digits",
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__963 < 128\0" + b"\0" * 8)], syms=[("print_fmt_x", 0, 1, 0, 2, 8, 32)]),
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__976 < 128\0" + b"\0" * 8)], syms=[("print_fmt_x", 0, 1, 0, 2, 8, 32)]),
     {"S": False, "SS": True}),
    ("the same digits in .data inside an object of another name",
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__963 < 128\0" + b"\0" * 8)], syms=[("other_fmt_x", 0, 1, 0, 2, 8, 32)]),
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__976 < 128\0" + b"\0" * 8)], syms=[("other_fmt_x", 0, 1, 0, 2, 8, 32)]),
     {"SS": False}),
    ("a format string with other digits, and a byte after the object differs too",
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__963 < 128\0" + b"\0" * 8)], syms=[("print_fmt_x", 0, 1, 0, 2, 8, 32)]),
     mk(secs=[T16, dict(name=".data", type=1, flags=3, data=b"\0" * 8 + b"n=%d\", __UNIQUE_ID_x__976 < 128\0" + b"\0" * 7 + b"\1")], syms=[("print_fmt_x", 0, 1, 0, 2, 8, 32)]),
     {"SS": False}),
    ("such digits in a WRITABLE section of strings",
     mk(secs=[T16, dict(name=".data.str", type=1, flags=0x33, data=b"__UNIQUE_ID_x_1\0", entsize=1)]), mk(secs=[T16, dict(name=".data.str", type=1, flags=0x33, data=b"__UNIQUE_ID_x_9\0", entsize=1)]), {"SS": False}),
    ("a section of mergeable strings two bytes longer: layout", strsec(b"*.Lubsan_data1\0"), strsec(b"*.Lubsan_data105\0"), {"Y": False, "YS": True}),
    ("the same, and .data longer as well: layout", strsec(b"*.Lubsan_data1\0"), strsec(b"*.Lubsan_data105\0", extra=b"\0"), {"Y": False, "YS": False}),
    # found 13 Dec 2026 on mmhub_v2_3.o (Ubuntu's config, GCC): data objects in another order, other padding
    (".data aligned to 32, one byte longer: layout only with padding free", padsec(0x28d, 32), padsec(0x28e, 32), {"Y": False, "YS": False, "YP": True}),
    (".data aligned to 32, 32 bytes longer", padsec(0x280, 32), padsec(0x2a0, 32), {"Y": False, "YP": False}),
    (".data aligned to 1, one byte longer", padsec(0x28d, 1), padsec(0x28e, 1), {"Y": False, "YP": False}),
    ("code aligned to 16, one byte longer", padsec(0x28d, 16, name=".text", flags=6), padsec(0x28e, 16, name=".text", flags=6), {"Y": False, "YP": False}),
    ("a section of mergeable strings one byte longer: not padding", padsec(0x28d, 8, name=".rodata.str1.8", flags=0x32, entsize=1), padsec(0x28e, 8, name=".rodata.str1.8", flags=0x32, entsize=1), {"YP": False, "YS": True}),
    (".bss (no bits) one byte longer", padsec(0x28d, 32, name=".bss", type=8), padsec(0x28e, 32, name=".bss", type=8), {"YP": False}),
    ("a LOADED section called .debug_x one byte longer: padding, never debug info", padsec(0x28d, 32, name=".debug_x"), padsec(0x28e, 32, name=".debug_x"), {"YP": True, "YD": False}),
    ("an unloaded section called .debug_x one byte longer", padsec(0x28d, 32, name=".debug_x", flags=0), padsec(0x28e, 32, name=".debug_x", flags=0), {"YP": False, "YD": True}),
    ("padding free, but a symbol in .data has another size", padsec(0x28d, 32, syms=[("tab", 0, 1, 0, 2, 0, 16)]), padsec(0x28e, 32, syms=[("tab", 0, 1, 0, 2, 0, 17)]), {"YP": False}),
    ("two .data sections, one a byte longer and one 40 bytes longer", padsec(0x28d, 32, more=0x100), padsec(0x28e, 32, more=0x128), {"YP": False}),
]
FUN = {"SS": lambda a, b: elfcmp.strict_equiv(a, b, strings=True)[0], "G": elfcmp.only_gcov_stamp, "YS": lambda a, b: elfcmp.same_layout(a, b, strings_free=True)[0], "YP": lambda a, b: elfcmp.same_layout(a, b, pad_free=True)[0], "U": lambda a, b: elfcmp.undefined_diff(a, b) == ([], []), "L": lambda a, b: elfcmp.loose_equal(a, b)[0], "YD": lambda a, b: elfcmp.same_layout(a, b, ignore_debug=True)[0], "D": lambda a, b: elfcmp.loose_equal(a, b, ignore_debug=True)[0], "O": lambda a, b: elfcmp.symbol_order_only(a, b)[0], "S": lambda a, b: elfcmp.strict_equiv(a, b)[0], "L": lambda a, b: elfcmp.loose_equal(a, b)[0],
       "Y": lambda a, b: elfcmp.same_layout(a, b)[0], "V": elfcmp.only_srcversion}
LABEL = {"SS": "equiv, digits in strings too", "G": "only the coverage stamp", "YS": "layout, string sizes free", "YP": "layout, padding free", "U": "same undefined symbols", "YD": "layout without debug sections", "D": "nodebug", "O": "symorder", "S": "equiv", "L": "loose", "Y": "layout", "V": "srcversion"}
fails = 0
for name, a, b, want in CASES:
    got = {k: bool(FUN[k](a, b)) for k in want}
    ok = got == want
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + ": " + ", ".join(f"{LABEL[k]}={'yes' if v else 'no'}" for k, v in got.items())
          + ("" if ok else "  (want " + ", ".join(f"{LABEL[k]}={'yes' if v else 'no'}" for k, v in want.items()) + ")"))
print(f"test-elfcmp: {len(CASES)} cases, {fails} failed")
sys.exit(1 if fails else 0)
