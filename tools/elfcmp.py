#!/usr/bin/env python3
"""elfcmp.py A.o B.o: are two relocatable objects the same outside discarded sections?

Why this exists: with CFI on, core headers define file-scope variables in the section
.discard.addressable (KCFI_REFERENCE() in asm/page_64.h, asm/string_64.h). An object that
did not include those headers gets them through the prelude: a few more entries in a
section the linker throws away, the undefined symbols they point at, and weak absolute
__kcfi_typeid_* symbols for them. Nothing that reaches the kernel image changes, but the
objects are no longer "same" or "equiv" (pchcli.norm_sha).

"loose" equality, checked here:
  - the ELF header is the same (class, machine, type, flags);
  - the sections that are kept at link time are the same, in the same order (a linker
    script places sections of one pattern in the order it meets them): name, type,
    flags, alignment, entry size, size, bytes, the section a section is linked to, and
    for a group the symbol that names it (sections named .discard.* and their
    relocations are left out, and so are the symbol table, the string tables and
    .llvm_addrsig, which only describe symbols);
  - every relocation of a kept section is the same: offset, type, addend and target, where
    the target is a section, or a symbol compared by name, binding, type and visibility.
    Only in the name of a LOCAL symbol is "_<digits>" ignored: __get_user_1 and
    __get_user_8 are different functions;
  - the defined symbols of kept sections and the common symbols are the same set (name,
    with "_<digits>" ignored for local ones only, binding, type, visibility, section,
    value, size);
  - .llvm_addrsig marks the same symbols in both (it is read as the symbols it names,
    not as bytes);
  - __kcfi_typeid_* symbols that both objects have are the same symbol (value, binding,
    type, visibility, size); other absolute symbols are the same set, compared likewise;
  - sections that share a name are told apart by their position among the sections of
    that name, also where a symbol or a relocation says which section it means;
  - a relocation section is compared with the section it applies to, and is left out
    exactly when that section is;
  - a kept section must not point into a section that is left out;
  - only section types this tool knows how to read are accepted (program bits, no bits,
    notes, relocations with and without addends, groups, init/fini arrays, the symbol and
    string tables, LLVM's basic block address map, which is plain data, and
    .llvm_addrsig, which only marks symbols): anything else, such as
    compressed relocations, could name symbols by position, so the answer is "not equal".
Extra undefined symbols and extra __kcfi_typeid_* symbols are allowed HERE; they are
listed by undefined_diff(), and objcmp.py does not accept them for module code (the
module loader resolves every undefined symbol of a module).
With ignore_debug, sections named .debug_* that are not loaded (no ALLOC flag) are left
out as well; a loaded section of such a name is compared like any other.

Prints "loose" or "differ: <first reason>"; exit status 0 or 1. Importable: loose_equal().

Also here, strict_equiv(): the "equiv" class of objcmp.py. Two objects are "equiv" if
  - the ELF header (class, machine, type, flags) and every section header (name, type,
    flags, link, info, entry size, alignment) are equal;
  - every section except the symbol table and its string table is byte-identical (that
    includes all code, data and relocation sections; relocations name symbols by their
    position in the symbol table);
  - the symbol tables have the same entries in the same order: binding, type, visibility,
    section, value and size all equal;
  - the names are equal, except that a LOCAL symbol's name may differ in counter digits
    ("_337" in __UNIQUE_ID_x_337, ".714" in GCC's CSWTCH.714).
So the only thing that can differ is how local symbols are spelled, which neither the
code nor the linker's work depends on. Global and undefined names must match exactly.
What this does NOT check: that the digits follow any order. The local symbol at a given
position may carry any other counter value (two symbols f_1 and f_2 with their names
exchanged pass); such names show in kallsyms and in traces, nowhere else.
elfcmp.py --equiv A.o B.o prints "equiv" or "differ: <reason>".
"""
import hashlib
import re
import struct
import sys

NUM = re.compile(r"_\d+")
COUNTER = re.compile(r"[_.]\d+")
SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_NOBITS, SHT_REL = 2, 3, 4, 8, 9
RELOC_TYPES = (SHT_RELA, SHT_REL)
SHN_UNDEF, SHN_ABS, SHN_COMMON = 0, 0xFFF1, 0xFFF2
SHT_GROUP, SHF_INFO_LINK, SHF_ALLOC = 17, 0x40, 0x2
SHF_MERGE, SHF_STRINGS = 0x10, 0x20
SHT_PROGBITS, SHF_EXECINSTR = 1, 0x4
SHT_LLVM_ADDRSIG = 0x6FFF4C03
# NULL, PROGBITS, SYMTAB, STRTAB, RELA, NOTE, NOBITS, REL, INIT_ARRAY, FINI_ARRAY, GROUP,
# and LLVM's basic block address map (0x6fff4c0a, .llvm_bb_addr_map: Clang writes it with
# -fbasic-block-address-map, which the kernel's Propeller option turns on and allmodconfig
# has). That one is plain data: for each function its address, as a relocation, and the
# offsets and sizes of its blocks as numbers; it names no symbol by position. Found on
# the first real Clang allmodconfig build, where the list without it refused every object.
KNOWN_TYPES = frozenset((0, 1, 2, 3, 4, 7, 8, 9, 14, 15, 17, 0x6FFF4C0A))
# SHT_AARCH64_ATTRIBUTES / SHT_ARM_ATTRIBUTES (0x70000003, .ARM.attributes): the build
# attributes Clang 23 writes into every arm64 object, vendor subsections of tag and value
# pairs. They name no symbol, so they are plain data, compared byte for byte (vmocmp.py
# uses the same rule). Only for AArch64 objects: on other machines the same number is
# another kind of section, and 32-bit ARM's attributes can name sections and symbols by
# number (Tag_Section, Tag_Symbol), so there they stay unreadable. Found 16 Dec 2026 on
# the first arm64 run with this reader, which refused every object.
ATTRIBUTES_TYPE, EM_AARCH64 = 0x70000003, 183


def plain_type(obj, s):
    """Is section s of obj one of the kinds read as plain data (KNOWN_TYPES, or the build
    attributes of an AArch64 object)?"""
    return s["type"] in KNOWN_TYPES or (s["type"] == ATTRIBUTES_TYPE and obj.header[1][1] == EM_AARCH64)


SKIP_NAMES = (".symtab", ".strtab", ".shstrtab", ".llvm_addrsig", ".symtab_shndx")
STB_LOCAL = 0
# Why IndexError too: a damaged file (bad section index, cut short) must come out as
# "not equal", not as a crash of the whole run.
ELF_ERRORS = (ValueError, OSError, struct.error, IndexError)


def cstr(buf, off):
    end = buf.index(b"\0", off)
    return buf[off:end].decode("utf-8", "replace")


class Obj:
    ignore_debug = False

    def __init__(self, path, ignore_debug=False):
        self.ignore_debug = ignore_debug
        with open(path, "rb") as f:
            d = self.d = f.read()
        # Why 32-bit files too: the x86 real-mode and boot code is built with -m16/-m32.
        if d[:4] != b"\x7fELF" or d[4] not in (1, 2) or d[5] != 1:
            raise ValueError("not a little-endian ELF file")
        self.is64 = d[4] == 2
        if self.is64:
            flags_at, shoff_fmt, shoff_at, counts_at, sh_fmt = 0x30, "<Q", 0x28, 0x3A, "<IIQQQQIIQQ"
        else:
            flags_at, shoff_fmt, shoff_at, counts_at, sh_fmt = 0x24, "<I", 0x20, 0x2E, "<IIIIIIIIII"
        # class, byte order, version, ABI; then type, machine, version; then flags
        self.header = (d[4:16], struct.unpack_from("<HHI", d, 0x10), struct.unpack_from("<I", d, flags_at))
        shoff, = struct.unpack_from(shoff_fmt, d, shoff_at)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, counts_at)
        raw = [struct.unpack_from(sh_fmt, d, shoff + i * shentsize) for i in range(shnum)]
        strtab_off = raw[shstrndx][4]
        self.sec = []
        for name, typ, flags, _addr, off, size, link, info, align, entsize in raw:
            self.sec.append({"name": cstr(d, strtab_off + name), "type": typ, "flags": flags, "off": off,
                             "size": size, "link": link, "info": info, "entsize": entsize, "align": align})
        # Why an id and not the name: two sections may share a name (comdat, "unique").
        count, seen, self.ids = {}, {}, []
        for x in self.sec:
            count[x["name"]] = count.get(x["name"], 0) + 1
        for x in self.sec:
            k = seen[x["name"]] = seen.get(x["name"], 0) + 1
            self.ids.append(x["name"] if count[x["name"]] == 1 else f'{x["name"]}#{k}')
        self.syms = []
        symsize = 24 if self.is64 else 16
        for s in self.sec:
            if s["type"] == SHT_SYMTAB:
                names = self.sec[s["link"]]["off"]
                for i in range(s["size"] // symsize):
                    if self.is64:
                        n, info, other, shndx, value, size = struct.unpack_from("<IBBHQQ", d, s["off"] + i * 24)
                    else:
                        n, value, size, info, other, shndx = struct.unpack_from("<IIIBBH", d, s["off"] + i * 16)
                    self.syms.append({"name": cstr(d, names + n), "bind": info >> 4, "type": info & 15,
                                      "other": other, "shndx": shndx, "value": value, "size": size})

    def relocations(self, s):
        """(place, type, addend, index of the symbol) for every entry of a relocation
        section. A REL section has no addends (they are in the bytes being relocated,
        which are compared as bytes): None."""
        rela = s["type"] == SHT_RELA
        if self.is64:
            step, fmt = (24, "<QQq") if rela else (16, "<QQ")
        else:
            step, fmt = (12, "<IIi") if rela else (8, "<II")
        for i in range(s["size"] // step):
            f = struct.unpack_from(fmt, self.d, s["off"] + i * step)
            info = f[1]
            typ, sym = (info & 0xFFFFFFFF, info >> 32) if self.is64 else (info & 0xFF, info >> 8)
            yield f[0], typ, f[2] if rela else None, sym

    def kept(self, idx):
        if idx in (SHN_UNDEF, SHN_ABS) or idx >= len(self.sec):
            return False
        return not self.discarded(idx)

    def discarded(self, idx):
        """Is section IDX left out of the comparison? A relocation section goes with the
        section it applies to (sh_info), whatever it is called."""
        s = self.sec[idx]
        if s["type"] in RELOC_TYPES:
            if not 0 < s["info"] < len(self.sec) or self.sec[s["info"]]["type"] in RELOC_TYPES:
                raise ValueError("a relocation section that applies to no section")
            return self.discarded(s["info"])
        if s["name"].startswith(".discard."):
            return True
        # Why optional: with debug info on, every object names its build directory and
        # describes the types of every header it saw, so debug sections differ between
        # two build directories and between prelude and normal by nature.
        # Why the flag: a section that is loaded is data, whatever its name.
        return self.ignore_debug and s["name"].startswith(".debug_") and not s["flags"] & SHF_ALLOC

    def sec_name(self, idx):
        return self.ids[idx] if 0 < idx < len(self.sec) else idx

    def info_of(self, s):
        """What sh_info stands for: the symbol that names a group, a section, or a number."""
        if s["type"] == SHT_GROUP:
            return ("signature",) + self.sym_key(self.syms[s["info"]])
        if s["flags"] & SHF_INFO_LINK:
            return self.sec_name(s["info"])
        return s["info"]

    def sym_key(self, s):
        return (self.name_of(s), s["bind"], s["type"], s["other"], self.sec_name(s["shndx"]), s["value"], s["size"])

    def sections(self):
        """The kept sections, in the order of the section table."""
        out = []
        for i, s in enumerate(self.sec):
            if not plain_type(self, s) and not (s["type"] == SHT_LLVM_ADDRSIG and s["name"] == ".llvm_addrsig"):
                raise ValueError(f"section {s['name']} has a type this tool cannot read (0x{s['type']:x})")
            if s["type"] in (0, SHT_RELA, SHT_REL, SHT_SYMTAB, SHT_STRTAB) or s["name"] in SKIP_NAMES or self.discarded(i):
                continue
            body = b"" if s["type"] == SHT_NOBITS else self.d[s["off"]:s["off"] + s["size"]]
            # a group's bytes are section numbers: compared as the names they stand for
            if s["type"] == SHT_GROUP:
                words = struct.unpack_from("<%dI" % (s["size"] // 4), self.d, s["off"])
                body = repr((words[:1], [self.sec_name(w) for w in words[1:]])).encode()
            link = self.sec_name(s["link"]) if s["type"] != SHT_GROUP else "symtab"
            out.append((s["name"], s["type"], s["flags"], s["align"], s["entsize"], s["size"], hashlib.sha1(body).hexdigest(), link, self.info_of(s)))
        return out

    def name_of(self, s):
        """A symbol's name for comparing: counter digits ignored for a local symbol only."""
        return NUM.sub("_#", s["name"]) if s["bind"] == STB_LOCAL else s["name"]

    def target(self, symidx):
        s = self.syms[symidx]
        # Why: what a kept section points at in a left-out section is not compared at
        # all, so such an object cannot be called equal.
        if 0 < s["shndx"] < len(self.sec) and self.discarded(s["shndx"]):
            raise ValueError("a kept section points into the left-out section " + self.sec[s["shndx"]]["name"])
        if s["type"] == 3:  # STT_SECTION
            return ("section", self.ids[s["shndx"]])
        if s["shndx"] == SHN_UNDEF:
            # Why binding and visibility: a weak undefined symbol links as 0 when nobody
            # defines it, a global one is an error; the name alone does not say which.
            return ("undefined", s["name"], s["bind"], s["type"], s["other"])
        where = self.ids[s["shndx"]] if s["shndx"] < len(self.sec) else s["shndx"]
        return ("symbol", self.name_of(s), s["bind"], s["type"], s["other"], where, s["value"])

    def relocs(self):
        out = {}
        for i, s in enumerate(self.sec):
            if s["type"] not in RELOC_TYPES or self.discarded(i):
                continue
            lst = [(off, typ, addend, self.target(sym)) for off, typ, addend, sym in self.relocations(s)]
            # keyed by the section the relocations apply to, not only by their own name
            out.setdefault(f'{s["name"]} (for {self.ids[s["info"]]})', []).extend(lst)
        return out

    def defined(self):
        out = []
        for s in self.syms:
            if s["type"] in (3, 4):  # section and file symbols
                continue
            if s["shndx"] == SHN_COMMON:
                # a common symbol: "value" is its alignment
                out.append((self.name_of(s), s["bind"], s["type"], s["other"], "*COMMON*", s["value"], s["size"]))
            elif self.kept(s["shndx"]):
                out.append((self.name_of(s), s["bind"], s["type"], s["other"], self.ids[s["shndx"]], s["value"], s["size"]))
        return sorted(out)

    def kcfi(self):
        return {s["name"]: (s["value"], s["bind"], s["type"], s["other"], s["size"])
                for s in self.syms if s["shndx"] == SHN_ABS and s["name"].startswith("__kcfi_typeid_")}

    def other_abs(self):
        return sorted((s["name"], s["value"], s["bind"], s["type"], s["other"], s["size"]) for s in self.syms
                      if s["shndx"] == SHN_ABS and s["type"] != 4 and not s["name"].startswith("__kcfi_typeid_"))

    def addrsig(self):
        """The symbols .llvm_addrsig marks (their addresses matter), as what they stand
        for; the section holds their positions in the symbol table as ULEB128 numbers."""
        out = set()
        for s in self.sec:
            if s["type"] != SHT_LLVM_ADDRSIG:
                continue
            data, pos = self.d[s["off"]:s["off"] + s["size"]], 0
            while pos < len(data):
                n = shift = 0
                while True:
                    byte = data[pos]
                    pos += 1
                    n |= (byte & 0x7F) << shift
                    shift += 7
                    if not byte & 0x80:
                        break
                sym = self.syms[n]
                if sym["shndx"] == SHN_UNDEF:
                    out.add(("undefined", sym["name"]))
                elif sym["shndx"] < len(self.sec) and self.discarded(sym["shndx"]):
                    continue
                else:
                    out.add((self.name_of(sym), sym["bind"], sym["type"], sym["shndx"] if sym["shndx"] >= len(self.sec) else self.ids[sym["shndx"]], sym["value"]))
        return out

    def undefined(self):
        return {s["name"] for s in self.syms if s["shndx"] == SHN_UNDEF and s["name"]}


def loose_equal(path_a, path_b, ignore_debug=False):
    """(True, "") or (False, reason). ignore_debug also leaves out .debug_* sections."""
    try:
        a, b = Obj(path_a, ignore_debug), Obj(path_b, ignore_debug)
        sa, sb = a.sections(), b.sections()
        ra, rb = a.relocs(), b.relocs()
        da, db = a.defined(), b.defined()
    except ELF_ERRORS as e:
        return False, "unreadable: " + str(e)
    if a.header != b.header:
        return False, "ELF header"
    if sa != sb:
        diff = sorted(set(sa) ^ set(sb), key=repr)
        return False, ("section " + diff[0][0]) if diff else "order of the sections"
    if ra != rb:
        for name in sorted(set(ra) | set(rb)):
            if ra.get(name) != rb.get(name):
                return False, "relocations of " + name
    if da != db:
        diff = sorted(set(da) ^ set(db))
        return False, "symbol " + diff[0][0]
    ka, kb = a.kcfi(), b.kcfi()
    for name in set(ka) & set(kb):
        if ka[name] != kb[name]:
            return False, "the symbol " + name
    if a.other_abs() != b.other_abs():
        return False, "absolute symbols"
    # .llvm_addrsig: the same symbols marked, apart from undefined symbols that only one
    # of the objects has at all (allowed above)
    try:
        ga, gb = a.addrsig(), b.addrsig()
    except ELF_ERRORS as e:
        return False, "unreadable .llvm_addrsig: " + str(e)
    extra = {("undefined", n) for n in a.undefined() ^ b.undefined()}
    if (ga ^ gb) - extra:
        return False, "symbols marked in .llvm_addrsig"
    return True, ""


def HEADER(s):
    """Everything in a section header except where the section is and how long."""
    return (s["name"], s["type"], s["flags"], s["link"], s["info"], s["entsize"], s["align"])


# Counter digits at the end of a generated name inside text. Only the two kinds of name
# the kernel's macros make with __COUNTER__ and that were seen in such text:
# "__UNIQUE_ID_x__1449" and "__compiletime_assert_1451". Not "any name with digits":
# __get_user_1 and __get_user_8 are different functions.
STR_DIGITS = re.compile(rb"(?<![A-Za-z0-9_])(__UNIQUE_ID_(?:[A-Za-z0-9_]*_)?|__compiletime_assert_)(\d+)(?![A-Za-z0-9_])")


def same_but_counter_digits(da, db):
    """Two byte strings equal except for the digits at the end of generated names, as
    many digits in one as in the other. Compared piece by piece (no replacement
    character that the text itself could hold)."""
    pa, pb = STR_DIGITS.split(da), STR_DIGITS.split(db)
    if len(pa) != len(pb):
        return False
    for k, (x, y) in enumerate(zip(pa, pb)):
        if k % 3 == 2:
            if len(x) != len(y):
                return False
        elif x != y:
            return False
    return True


def strict_equiv(path_a, path_b, strings=False):
    """(True, "") or (False, reason); see the top of this file.
    strings=True is the class "equiv-str" of objcmp.py: as equiv, and a section of
    strings (flag S) or of read-only data (.rodata*, not the constant pools .rodata.cst*:
    with KASAN string constants are plain objects there), loaded and neither writable
    nor executable, may also differ, but only in the digits at the end of a generated
    name ("__UNIQUE_ID_x__1449", "__compiletime_assert_1451"), the same number of
    digits in both, so that nothing moves. In writable data the same holds only inside
    an object called print_fmt_<event>: a tracepoint's format string. Why: a warning that prints its own condition holds the text of the
    macro's expansion, and with it the names of variables inside the function (seen on
    drivers/gpu/drm/i915/display/intel_cdclk.o with 16 headers in the prelude, and on
    mm/swap_state.o, mm/swapfile.o and mm/vmscan.o of an allmodconfig build with 23).
    What the kernel would print in that warning differs in those digits."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS as e:
        return False, "unreadable: " + str(e)
    if a.header != b.header:
        return False, "ELF header"
    if len(a.sec) != len(b.sec):
        return False, "number of sections"
    for sa, sb in zip(a.sec, b.sec):
        if HEADER(sa) != HEADER(sb):
            return False, "section header of " + sa["name"]
        if sa["type"] in (SHT_SYMTAB, SHT_STRTAB) and sa["name"] in (".symtab", ".strtab"):
            continue
        if sa["size"] != sb["size"]:
            return False, "size of " + sa["name"]
        if sa["type"] != SHT_NOBITS and a.d[sa["off"]:sa["off"] + sa["size"]] != b.d[sb["off"]:sb["off"] + sb["size"]]:
            da, db = a.d[sa["off"]:sa["off"] + sa["size"]], b.d[sb["off"]:sb["off"] + sb["size"]]
            # text: a string section, or read-only data other than constant pools; loaded,
            # not writable, not executable
            texty = (sa["flags"] & SHF_STRINGS or (sa["name"].startswith(".rodata") and not sa["name"].startswith(".rodata.cst"))) \
                and sa["flags"] & SHF_ALLOC and not sa["flags"] & 0x5
            ok = strings and sa["type"] == 1 and texty and same_but_counter_digits(da, db)
            if not ok and strings and sa["type"] == 1 and sa["name"] == ".data":
                # A tracepoint's format string (print_fmt_<event>, a writable array in
                # .data) holds the text of its TP_printk() arguments, macro expansions
                # included: the digits rule applies inside such an object, nowhere
                # else in .data. Seen on kernel/dma/mapping.o (min() in the format of
                # dma_map_sg) with both compilers once the prelude had 23 headers.
                idx = a.sec.index(sa)
                ma, mb = bytearray(da), bytearray(db)
                ok = True
                for s in a.syms:
                    if s["shndx"] == idx and s["type"] == 1 and s["name"].startswith("print_fmt_") and s["size"]:
                        lo, hi = s["value"], s["value"] + s["size"]
                        if not same_but_counter_digits(bytes(ma[lo:hi]), bytes(mb[lo:hi])):
                            ok = False
                        ma[lo:hi] = mb[lo:hi] = bytes(hi - lo)
                ok = ok and ma == mb
            if not ok:
                return False, "contents of " + sa["name"]
    if len(a.syms) != len(b.syms):
        return False, "number of symbols"
    for x, y in zip(a.syms, b.syms):
        if (x["bind"], x["type"], x["other"], x["shndx"], x["value"], x["size"]) != \
           (y["bind"], y["type"], y["other"], y["shndx"], y["value"], y["size"]):
            return False, "symbol " + x["name"]
        if x["name"] == y["name"]:
            continue
        # STB_LOCAL is 0; an undefined symbol is never local
        if x["bind"] != STB_LOCAL or x["shndx"] == SHN_UNDEF or COUNTER.sub("#", x["name"]) != COUNTER.sub("#", y["name"]):
            return False, f"symbol name {x['name']} / {y['name']}"
    return True, ""


def symbol_order_only(path_a, path_b):
    """(True, "") if two objects differ in nothing but the ORDER of the entries of the
    symbol table (objcmp.py "symorder"; seen with GCC, which lists symbols in an order
    that follows the declarations it read):
      - ELF header and every section header equal, sizes included;
      - every section except the symbol table, its string table and the relocation
        sections byte-identical;
      - the same symbols: name (counter digits ignored for local ones), binding, type,
        visibility, section, value, size, each as often in one file as in the other;
      - every relocation section has the same entries in the same order: place, type,
        addend, and the symbol it names compared as above (relocations name symbols by
        their position in the table, so their bytes differ when the table is ordered
        differently)."""
    try:
        a, b = Obj(path_a), Obj(path_b)
        if a.header != b.header:
            return False, "ELF header"
        if len(a.sec) != len(b.sec):
            return False, "number of sections"

        def sym(o, s):
            # the section by its position: the section tables are compared entry by entry
            name = COUNTER.sub("#", s["name"]) if s["bind"] == STB_LOCAL else s["name"]
            return (name, s["bind"], s["type"], s["other"], s["shndx"], s["value"], s["size"])

        for sa, sb in zip(a.sec, b.sec):
            # Why: a section of another kind (.llvm_addrsig, compressed relocations) can
            # name symbols by their position in the table as plain bytes.
            if not plain_type(a, sa):
                return False, f"section {sa['name']} has a type this check cannot read"
            if sa["type"] == SHT_GROUP and sb["type"] == SHT_GROUP:
                # sh_info of a group is the position of the symbol that names it
                if HEADER(sa)[:4] + HEADER(sa)[5:] != HEADER(sb)[:4] + HEADER(sb)[5:] or sa["size"] != sb["size"] or \
                   sym(a, a.syms[sa["info"]]) != sym(b, b.syms[sb["info"]]):
                    return False, "group " + sa["name"]
            elif HEADER(sa) != HEADER(sb) or sa["size"] != sb["size"]:
                return False, "section header of " + sa["name"]
            if sa["type"] in (SHT_SYMTAB, SHT_STRTAB) and sa["name"] in (".symtab", ".strtab"):
                continue
            if sa["type"] == SHT_NOBITS:
                continue
            if sa["type"] in RELOC_TYPES:
                for ra, rb in zip(a.relocations(sa), b.relocations(sb)):
                    if ra[:3] != rb[:3] or sym(a, a.syms[ra[3]]) != sym(b, b.syms[rb[3]]):
                        return False, "relocations of " + sa["name"]
                continue
            if a.d[sa["off"]:sa["off"] + sa["size"]] != b.d[sb["off"]:sb["off"] + sb["size"]]:
                return False, "contents of " + sa["name"]
        if sorted((sym(a, x) for x in a.syms), key=repr) != sorted((sym(b, x) for x in b.syms), key=repr):
            return False, "symbols"
    except ELF_ERRORS as e:
        return False, "unreadable: " + str(e)
    return True, ""


def only_srcversion(path_a, path_b):
    """True if two objects (a module's .mod.o, or its .ko) differ in nothing but the
    "srcversion=" string of .modinfo. Why that string differs with the prelude: modpost
    makes it from a hash over every file in the dependency lists of the module's
    objects, and an object that takes the prelude depends on all of the prelude's
    headers, also the ones its source never included."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS:
        return False
    if a.header != b.header or len(a.sec) != len(b.sec) or len(a.syms) != len(b.syms):
        return False
    seen = False
    for sa, sb in zip(a.sec, b.sec):
        if HEADER(sa) != HEADER(sb) or sa["size"] != sb["size"]:
            return False
        if sa["type"] == SHT_NOBITS:
            continue
        da, db = a.d[sa["off"]:sa["off"] + sa["size"]], b.d[sb["off"]:sb["off"] + sb["size"]]
        if da == db:
            continue
        if sa["name"] != ".modinfo":
            return False
        ea, eb = da.split(b"\0"), db.split(b"\0")
        if len(ea) != len(eb):
            return False
        for x, y in zip(ea, eb):
            if x != y and not (x.startswith(b"srcversion=") and y.startswith(b"srcversion=")):
                return False
        seen = True
    return seen


DEBUG_SECTION = (".debug_", ".rela.debug_", ".rel.debug_")


def same_layout(path_a, path_b, ignore_debug=False, strings_free=False, pad_free=False):
    """For objects whose functions are in another order (objcmp.py "reorder"): the ELF
    header, the section table (names, types, flags, entry sizes, alignments, sizes), the
    collection of defined symbols (name, with counter digits ignored for local ones,
    binding, type, visibility, section, size) and the undefined symbols (name, binding,
    type, visibility) must be equal. It says nothing about the bytes: that is what the
    assembly comparison is for. ignore_debug leaves the .debug_* sections out (those
    that are not loaded).
    strings_free: the SIZE of a section of mergeable strings (flags M and S, such as
    .rodata.str1.1) is not compared. Why: with the sanitizers GCC stores the names of
    its own labels as strings ("*.Lubsan_data1"), and with the prelude in front the
    label has another number, which can have more digits ("*.Lubsan_data105"). Seen on
    5 of 352 objects of a real allmodconfig build (12 Dec 2026).
    pad_free: a section of plain data (program bits, allocated, not code, not mergeable
    strings) may differ in SIZE by less than its alignment. Why: when the same data
    objects stand in another order, the padding between and after them can add up
    differently. Seen 13 Dec 2026 on drivers/gpu/drm/amd/amdgpu/mmhub_v2_3.o (Ubuntu's
    config, GCC): .data, aligned to 32, is 0x28d against 0x28e bytes, because the
    sanitizer's two type descriptors ("'int'", "'unsigned int'", each aligned to 2)
    swapped places. "Less than the alignment" is a deliberately narrow gate, not a
    proof: that the contents are the same pieces is the assembly comparison's job."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS as e:
        return False, "unreadable: " + str(e)
    if a.header != b.header:
        return False, "ELF header"

    def dbg(sec):
        # Why the ALLOC test (as in loose_equal): a LOADED section is not debug info,
        # whatever its name
        return ignore_debug and sec["name"].startswith(DEBUG_SECTION) and not sec["flags"] & SHF_ALLOC

    def padded(s):
        both = SHF_MERGE | SHF_STRINGS
        return (pad_free and s["type"] == SHT_PROGBITS and s["flags"] & SHF_ALLOC and not s["flags"] & SHF_EXECINSTR
                and s["flags"] & both != both and not dbg(s))

    def size(s):
        both = SHF_MERGE | SHF_STRINGS
        return None if (strings_free and s["flags"] & both == both) or padded(s) else s["size"]

    def padsizes(o):
        # per kind of section, the sizes in order: paired off below
        out = {}
        for s in o.sec:
            if padded(s):
                out.setdefault((s["name"], s["flags"], s["entsize"], s["align"]), []).append(s["size"])
        return {k: sorted(v) for k, v in out.items()}

    def secs(o):
        return sorted(((s["name"], s["type"], s["flags"], s["entsize"], s["align"], size(s)) for s in o.sec
                       if not (s["type"] in (SHT_SYMTAB, SHT_STRTAB) and s["name"] in (".symtab", ".strtab")) and not dbg(s)), key=repr)

    def syms(o):
        out = []
        for s in o.syms:
            if s["type"] in (3, 4) or s["shndx"] == SHN_UNDEF:
                continue
            name = COUNTER.sub("#", s["name"]) if s["bind"] == 0 else s["name"]
            if s["shndx"] < len(o.sec) and dbg(o.sec[s["shndx"]]):
                continue
            where = o.ids[s["shndx"]] if s["shndx"] < len(o.sec) else s["shndx"]
            out.append((name, s["bind"], s["type"], s["other"], where, s["size"]))
        return sorted(out, key=repr)

    def undef(o):
        return sorted((s["name"], s["bind"], s["type"], s["other"]) for s in o.syms if s["shndx"] == SHN_UNDEF and s["name"])
    if secs(a) != secs(b):
        d = sorted(set(secs(a)) ^ set(secs(b)), key=repr)
        return False, "section " + d[0][0]
    if pad_free:
        pa, pb = padsizes(a), padsizes(b)
        for k in pa:
            # the same kinds exist in both (secs() above compared them without sizes)
            for x, y in zip(pa[k], pb.get(k, [])):
                if abs(x - y) >= max(k[3], 1):
                    return False, f"section {k[0]}: sizes {x} and {y} differ by the alignment ({k[3]}) or more"
    if syms(a) != syms(b):
        d = sorted(set(syms(a)) ^ set(syms(b)), key=repr)
        return False, "symbol " + str(d[0][0])
    if undef(a) != undef(b):
        return False, "undefined symbols"
    return True, ""


GCOV_TAG = re.compile(rb"[*A-Za-z0-9][0-9][0-9][A-Z]")


def only_gcov_stamp(path_a, path_b):
    """True if two 64-bit objects differ in nothing but the time stamp of GCC's coverage
    record. Why this exists: with -fprofile-arcs GCC writes a "struct gcov_info" into
    .data: its format version (four characters, "*25B" for GCC 15), a pointer that is
    zero in the object, then a stamp that is the TIME of the compile, then a checksum.
    Two compiles of the same file therefore never give the same object (seen 12 Dec
    2026 on all 43 objects of io_uring/, which the kernel builds with GCOV_PROFILE := y,
    in an allmodconfig build). Checked: every section header and size equal; every
    section byte-identical except .data; both objects call for __gcov_init; and every
    byte of .data that differs lies in the four bytes at offset 16 after THE version
    word of the record: a place that both objects have, with twelve zero bytes after
    it, no relocation on the stamp, and a relocation right behind stamp and checksum
    (the record's pointer to its file name). An object has one such record; a table
    row that merely looks like a version word has no pointer there."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS:
        return False
    if not a.is64 or a.header != b.header or len(a.sec) != len(b.sec):
        return False
    if "__gcov_init" not in a.undefined() or "__gcov_init" not in b.undefined():
        return False

    def reloc_places(o):
        """Offsets in .data that carry a relocation."""
        out = set()
        for s in o.sec:
            if s["type"] in RELOC_TYPES and 0 < s["info"] < len(o.sec) and o.sec[s["info"]]["name"] == ".data":
                out.update(r[0] for r in o.relocations(s))
        return out

    ra, rb = reloc_places(a), reloc_places(b)
    seen = False
    for sa, sb in zip(a.sec, b.sec):
        if HEADER(sa) != HEADER(sb) or sa["size"] != sb["size"]:
            return False
        if sa["type"] == SHT_NOBITS:
            continue
        da, db = a.d[sa["off"]:sa["off"] + sa["size"]], b.d[sb["off"]:sb["off"] + sb["size"]]
        if da == db:
            continue
        if sa["name"] != ".data":
            return False
        records = []
        for m in GCOV_TAG.finditer(da):
            t = m.start()
            if db[t:t + 4] == da[t:t + 4] and da[t + 4:t + 16] == bytes(12) and db[t + 4:t + 16] == bytes(12) \
               and t + 24 in ra and t + 24 in rb and not any(k in ra or k in rb for k in range(t + 4, t + 24)):
                records.append(t)
        if len(records) != 1:
            return False
        t = records[0]
        diff = [i for i in range(len(da)) if da[i] != db[i]] if len(da) < (1 << 22) else None
        if diff is None or any(not t + 16 <= i < t + 20 for i in diff):
            return False
        seen = True
    return seen


def undefined_diff(path_a, path_b):
    """The names of undefined symbols that only one of the two objects has (two sorted
    lists), or None if a file cannot be read. loose_equal() allows such symbols."""
    try:
        a, b = Obj(path_a).undefined(), Obj(path_b).undefined()
    except ELF_ERRORS:
        return None
    return sorted(a - b), sorted(b - a)


if __name__ == "__main__":
    if sys.argv[1] == "--equiv":
        ok, why = strict_equiv(sys.argv[2], sys.argv[3])
        print("equiv" if ok else "differ: " + why)
        sys.exit(0 if ok else 1)
    ok, why = loose_equal(sys.argv[1], sys.argv[2], ignore_debug="--ignore-debug" in sys.argv[3:])
    print("loose" if ok else "differ: " + why)
    sys.exit(0 if ok else 1)
