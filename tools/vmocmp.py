#!/usr/bin/env python3
"""vmocmp.py A B: are two linked relocatable kernels (vmlinux.o of two build trees) the
same apart from counter digits and from where the linker put each merged string?

Why this exists: seccmp.py compares sections byte by byte. With 23 headers in the
prelude it reported 23 differing sections for Clang's vmlinux.o (two with ten headers),
most of them relocation sections. The suspected cause: a few objects hold counter
digits inside a string ("__UNIQUE_ID_x__963" in the text of a warning: objcmp.py class
"equiv-str"); the linker lays out a section of merged strings by the strings' contents,
so one changed string moves others, and every relocation that points at a moved string
has another addend. This tool checks that this, and nothing else, is the difference.

What must hold for "equal":
  - ELF header equal; the same sections in the same order, every section header equal
    (name, type, flags, link, info, entry size, alignment) and every size equal except
    that of the symbol names (.strtab);
  - a section of merged strings (flags M and S, entry size 1) holds the same strings,
    each as often in one file as in the other, where two strings count as the same if
    they differ only in the digits at the end of a generated name (elfcmp.STR_DIGITS:
    __UNIQUE_ID_*, __compiletime_assert_*), as many digits in both. Their order and
    places are free. With strlen=True (classes "equiv-strlen", "relinked-strlen") the
    NUMBER of digits may differ too, and with it the size of that section;
  - every other section with bytes is byte-identical, or (read-only text sections) equal
    under the same digits rule, or (.data) equal outside objects named print_fmt_* and
    equal under the digits rule inside them: the rules of elfcmp.strict_equiv
    (strings=True), applied to the linked file;
  - the symbol tables have the same entries in the same order: binding, type,
    visibility, section and size equal; the value equal, or, for a symbol in a section
    of merged strings, the string it points at the same; names equal, or for a LOCAL
    symbol equal apart from counter digits;
  - every relocation section has the same entries in the same order: place, type and
    symbol (by position, the tables being equal entry by entry) equal; the addend
    equal, or, if the symbol lies in a section of merged strings, the string that
    symbol + addend points at the same in both files (from that byte to the end of the
    string; at a NUL: the string that ends there). For a PC-relative relocation inside
    code the addend carries the distance to the end of the instruction, taken as 4
    (the x86-64 operand at the end of an instruction), and such a relocation is
    accepted only if that lands on the START of the same string in both files. A
    relocation without an explicit addend (REL) into merged strings is not judged;
  - only section types elfcmp.py knows how to read.
What this does NOT show: that a string pointer is only ever read forwards from where it
points (true for C string constants); anything about sections without bytes; anything
about objects that the object-by-object comparison calls "reorder" (GCC: their code
differs here and this tool says so).

Prints what it found per kind and ends with "vmocmp: equal ..." (exit 0) or
"vmocmp: DIFFER ..." (exit 1).
"""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elfcmp import (COUNTER, ELF_ERRORS, HEADER, KNOWN_TYPES, RELOC_TYPES, SHF_ALLOC, SHF_EXECINSTR, SHF_MERGE, SHF_STRINGS,  # noqa: E402
                    SHT_LLVM_ADDRSIG, SHT_NOBITS, SHT_STRTAB, SHT_SYMTAB, STB_LOCAL, STR_DIGITS, Obj, same_but_counter_digits)

PC_RELATIVE = {2, 4}      # R_X86_64_PC32, R_X86_64_PLT32
MACHINE_X86_64 = 62


def norm(s, free=False):
    """A string with the digits of generated names made anonymous: their number kept,
    or (free) every run of digits as one sign."""
    if b"__" not in s:
        return s
    # Why a NUL as the stand-in: a merged string never holds one (they are cut at NULs),
    # so no real text can look like an anonymised name ("..._#" did, with "#").
    return STR_DIGITS.sub(lambda m: m.group(1) + (b"\0" if free else b"\0" * len(m.group(2))), s)


class Strings:
    """A section of merged strings: what a byte offset points at."""

    def __init__(self, data, free=False):
        self.d = data
        self.free = free
        self.cache = {}

    def at(self, off):
        """What OFF points at: ("str", the string from OFF to its end), or, at a NUL,
        ("end", the string that ends there), digits anonymous; None if OFF is outside.
        Why "end": a pointer to the end of a string (str + len) would otherwise be the
        empty string whatever string it is the end of."""
        if not 0 <= off < len(self.d):
            return None
        got = self.cache.get(off)
        if got is None:
            if self.d[off] == 0:
                start = self.d.rfind(b"\0", 0, off) + 1
                got = ("end", norm(self.d[start:off], self.free))
            else:
                end = self.d.find(b"\0", off)
                got = ("str", norm(self.d[off:end if end >= 0 else len(self.d)], self.free))
            self.cache[off] = got
        return got

    def starts(self, off):
        """True if a string starts at OFF (the first byte, or the byte after a NUL)."""
        return 0 <= off < len(self.d) and (off == 0 or self.d[off - 1] == 0)

    def all(self):
        parts = self.d.split(b"\0")
        # a section ends with the last string's NUL: the piece after it is empty
        if parts and parts[-1] == b"":
            parts.pop()
        return parts

    def aligned(self, align):
        """The strings of a section in which every string starts at a multiple of ALIGN
        and is padded with NULs up to the next one (GCC's .rodata.str1.8), the padding
        left out: a real empty string is a whole step of NULs and IS in the list; and
        how the section ends ("exact", "whole", or "both" when the two coincide). None
        if the section is not laid out that way (a string starts off a step, or NULs
        follow the last string without filling its step).
        Why: split at NULs, padding reads as empty strings, and a string that is a few
        bytes longer needs other padding. The first rule for that (13 Dec 2026) simply
        did not count empty strings, which let any number of NUL bytes more pass in the
        "another number of digits" mode; this one leaves no byte unaccounted for."""
        out, off, d, form = [], 0, self.d, "both"
        while off < len(d):
            end = d.find(b"\0", off)
            if end < 0:
                return None
            out.append(d[off:end])
            nxt = (end + 1 + align - 1) // align * align
            # Why the end is strict: the compiler aligns in FRONT of each string, so its
            # section ends with the last string's NUL ("exact"); a linker may pad the end
            # to a whole step ("whole"). A few NULs more that fill no step are neither,
            # and reading them as padding let such bytes pass (eighth review).
            if nxt > len(d):
                return (out, "exact") if end + 1 == len(d) else None
            if d[end + 1:nxt].strip(b"\0"):
                return None
            if nxt == len(d):
                form = "whole" if nxt > end + 1 else "both"
            off = nxt
        return out, form


# SHT_AARCH64_ATTRIBUTES (.ARM.attributes-like build attributes that Clang 23 writes into
# arm64 objects): tag and value pairs, no symbol named by position; compared as bytes.
PLAIN_TYPES = frozenset((0x70000003,))


def compare(path_a, path_b, out=print, strlen=False):
    """The reasons why the two files are not equal (an empty list: equal).
    strlen=True also lets a generated name inside a merged string have another NUMBER
    of digits ("__compiletime_assert_689" against "_1043": the counter passed a power
    of ten), so that the section of merged strings has another size and the strings
    behind it stand elsewhere. Seen 13 Dec 2026 on arm64 with a 30-header prelude
    (drivers/gpu/drm/vc4/vc4_kms.o, Clang: one warning text with ten such names, ten
    bytes longer; every other byte of the object identical apart from the addends that
    point at the strings behind it). Everything else is as strict as without it."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS as e:
        return ["unreadable: " + str(e)]
    bad = []
    if a.header != b.header:
        return ["ELF header"]
    if len(a.sec) != len(b.sec):
        return [f"number of sections ({len(a.sec)} / {len(b.sec)})"]
    x86 = a.header[1][1] == MACHINE_X86_64
    merged = {}
    same_bytes = 0
    ruled = []
    for i, (sa, sb) in enumerate(zip(a.sec, b.sec)):
        if HEADER(sa) != HEADER(sb):
            return [f"section header of {sa['name']} / {sb['name']}"]
        # Why: a section of a kind this tool cannot read (compressed relocations, say)
        # can name symbols or strings by position in plain bytes.
        if sa["type"] not in KNOWN_TYPES and sa["type"] not in PLAIN_TYPES and not (sa["type"] == SHT_LLVM_ADDRSIG and sa["name"] == ".llvm_addrsig"):
            return [f"section {sa['name']} has a type this tool cannot read (0x{sa['type']:x})"]
        if sa["type"] == SHT_STRTAB and sa["name"] == ".strtab":
            continue
        both = SHF_MERGE | SHF_STRINGS
        is_merged = sa["type"] == 1 and sa["flags"] & both == both and sa["entsize"] == 1
        if sa["size"] != sb["size"] and not (strlen and is_merged):
            bad.append(f"size of {sa['name']} ({sa['size']} / {sb['size']})")
            continue
        if sa["type"] in (SHT_NOBITS, SHT_SYMTAB) or sa["type"] in RELOC_TYPES:
            continue
        da, db = a.d[sa["off"]:sa["off"] + sa["size"]], b.d[sb["off"]:sb["off"] + sb["size"]]
        if is_merged:
            # Why: a last string without its NUL would equal the same string with it, one
            # byte shorter; no compiler or linker writes such a section.
            if (da and da[-1:] != b"\0") or (db and db[-1:] != b"\0"):
                bad.append(f"the merged strings of {sa['name']} do not end with a NUL")
                continue
            merged[i] = (Strings(da, strlen), Strings(db, strlen))
            la, lb = merged[i][0].all(), merged[i][1].all()
            if sa["align"] > 1:
                # GCC puts long strings into .rodata.str1.8 and pads each to 8 bytes with
                # NULs. If BOTH files are laid out that way, the strings are read without
                # their padding (see Strings.aligned); if not, every NUL counts, as in a
                # section without alignment. (A pointer at padding is still compared: it
                # is "the end of" the string before it in both files.)
                pa, pb = merged[i][0].aligned(sa["align"]), merged[i][1].aligned(sa["align"])
                # and both sections must end the same way
                if pa is not None and pb is not None and (pa[1] == pb[1] or "both" in (pa[1], pb[1])):
                    la, lb = pa[0], pb[0]
            ca = collections.Counter(norm(s, strlen) for s in la)
            cb = collections.Counter(norm(s, strlen) for s in lb)
            if ca != cb:
                only = list((ca - cb).keys())[:3] + list((cb - ca).keys())[:3]
                bad.append(f"strings of {sa['name']}: {sum(((ca - cb) + (cb - ca)).values())} strings are in one file only, such as {only[:2]!r}")
            raw_a, raw_b = collections.Counter(x for x in merged[i][0].all() if x), collections.Counter(x for x in merged[i][1].all() if x)
            out(f"  {sa['name']}: {sum(ca.values())} strings; {sum((raw_a - raw_b).values())} differ in counter digits only; "
                + ("the bytes are identical" if da == db else "the arrangement differs")
                + (f"; {len(db) - len(da):+d} bytes" if len(da) != len(db) else ""))
            continue
        if da == db:
            same_bytes += 1
            continue
        n = sum(1 for x, y in zip(da, db) if x != y)
        texty = (sa["flags"] & SHF_STRINGS or (sa["name"].startswith(".rodata") and not sa["name"].startswith(".rodata.cst"))) \
            and sa["flags"] & SHF_ALLOC and not sa["flags"] & (SHF_EXECINSTR | 0x1)
        if sa["type"] == 1 and texty and same_but_counter_digits(da, db):
            ruled.append(f"{sa['name']}: {n} bytes, all digits of generated names in read-only text")
            continue
        if sa["type"] == 1 and sa["name"] == ".data":
            ma, mb = bytearray(da), bytearray(db)
            ok, objs = True, 0
            for s in a.syms:
                if s["shndx"] == i and s["type"] == 1 and s["name"].startswith("print_fmt_") and s["size"]:
                    lo, hi = s["value"], s["value"] + s["size"]
                    if ma[lo:hi] != mb[lo:hi]:
                        objs += 1
                        if not same_but_counter_digits(bytes(ma[lo:hi]), bytes(mb[lo:hi])):
                            ok = False
                    ma[lo:hi] = mb[lo:hi] = bytes(hi - lo)
            if ok and ma == mb:
                ruled.append(f".data: {n} bytes, all digits of generated names inside {objs} tracepoint format string(s) (print_fmt_*)")
                continue
        bad.append(f"contents of {sa['name']} ({n} bytes differ)")
    out(f"  {same_bytes} sections with bytes are byte-identical")
    for r in ruled:
        out("  " + r)

    # symbols, entry by entry
    if len(a.syms) != len(b.syms):
        return bad + [f"number of symbols ({len(a.syms)} / {len(b.syms)})"]
    renamed = moved = 0
    for x, y in zip(a.syms, b.syms):
        if (x["bind"], x["type"], x["other"], x["shndx"], x["size"]) != (y["bind"], y["type"], y["other"], y["shndx"], y["size"]):
            bad.append(f"symbol {x['name']} / {y['name']}")
            break
        # Why also when the values are equal: in a section of merged strings whose
        # arrangement differs, the same offset is another string.
        m = merged.get(x["shndx"])
        if m and x["type"] != 3:
            if m[0].at(x["value"]) is None or m[0].at(x["value"]) != m[1].at(y["value"]):
                bad.append(f"symbol {x['name']} points at another string")
                break
            moved += x["value"] != y["value"]
        elif x["value"] != y["value"]:
            bad.append(f"value of symbol {x['name']}")
            break
        if x["name"] != y["name"]:
            if x["bind"] != STB_LOCAL or x["shndx"] == 0 or COUNTER.sub("#", x["name"]) != COUNTER.sub("#", y["name"]):
                bad.append(f"symbol name {x['name']} / {y['name']}")
                break
            renamed += 1
    out(f"  {len(a.syms)} symbols: {renamed} local names differ in counter digits, {moved} point at the same string in another place")

    # relocations, entry by entry
    total = same = restr = 0
    kinds = collections.Counter()
    for i, (sa, sb) in enumerate(zip(a.sec, b.sec)):
        if sa["type"] not in RELOC_TYPES or sa["size"] != sb["size"]:
            continue
        # No shortcut for byte-identical relocation sections: where the strings were
        # arranged differently, an identical addend names another string.
        target = a.sec[sa["info"]] if 0 < sa["info"] < len(a.sec) else None
        code = bool(target and target["flags"] & SHF_EXECINSTR)
        first, nbad = None, 0
        for ra, rb in zip(a.relocations(sa), b.relocations(sb)):
            total += 1
            why = None
            if ra[0] != rb[0] or ra[1] != rb[1] or ra[3] != rb[3]:
                why = "place, type or symbol"
            else:
                sym_a, sym_b = a.syms[ra[3]], b.syms[rb[3]]
                m = merged.get(sym_a["shndx"])
                if not m:
                    if ra == rb:
                        same += 1
                    else:
                        why = "addend, and the symbol is not in a section of merged strings"
                elif ra[2] is None:
                    # a relocation without an explicit addend (REL: 32-bit x86, arm): the
                    # addend is in the bytes being relocated, which this tool does not decode
                    why = "points into merged strings without an explicit addend (REL): not judged"
                else:
                    bias = 4 if (x86 and code and ra[1] in PC_RELATIVE) else 0
                    oa, ob = sym_a["value"] + ra[2] + bias, sym_b["value"] + rb[2] + bias
                    ta, tb = m[0].at(oa), m[1].at(ob)
                    if ta is None or ta != tb:
                        why = f"points at another string ({'PC-relative in code' if bias else 'absolute or data'})"
                    elif bias and not (m[0].starts(oa) and m[1].starts(ob)):
                        # Why: the 4 is a guess (bytes after the operand make it more, a
                        # ".long str - ." in code makes it 0). A wrong guess lands inside a
                        # string or on the NUL before one; only the start of a string in
                        # both files is taken as "the guess was right".
                        why = "PC-relative in code, and the place is not the start of a string: not judged"
                    elif ra == rb:
                        same += 1
                    else:
                        restr += 1
                        kinds[(sa["name"], "PC-relative in code" if bias else "plain")] += 1
            if why:
                nbad += 1
                first = first or f"entry at {ra[0]:#x}: {why}"
        if first:
            bad.append(f"{nbad} relocation(s) of {sa['name']}; the first: {first}")
    out(f"  {total} relocations: {same} identical, {restr} point at the same string in another place"
        + (f" ({sum(v for k, v in kinds.items() if k[1] != 'plain')} of them PC-relative in code)" if restr else ""))
    return bad


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    reasons = compare(sys.argv[1], sys.argv[2])
    if reasons and not compare(sys.argv[1], sys.argv[2], out=lambda *_: None, strlen=True):
        compare(sys.argv[1], sys.argv[2], strlen=True)
        print("vmocmp: equal apart from counter digits (their NUMBER differs in a string, which has another length) and the places of merged strings")
        sys.exit(0)
    if reasons:
        print(f"vmocmp: DIFFER ({len(reasons)} reason(s)):")
        for r in reasons[:40]:
            print("   ", r)
        sys.exit(1)
    print("vmocmp: equal apart from counter digits and the places of merged strings")
