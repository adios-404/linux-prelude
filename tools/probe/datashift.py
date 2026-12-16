#!/usr/bin/env python3
"""datashift.py A.o B.o: a look, by hand, at two objects whose .data has another size
because a tracepoint's format string (print_fmt_<event>) holds a generated name with
another NUMBER of digits. Not a class of the judge: it prints what it finds.

What must hold for "nothing else differs" (everything is compared; rewritten 13 Dec 2026
after a review showed nine kinds of difference that the first version let through):
  - the ELF headers are equal; the same sections in the same order, every section header
    equal (name, type, flags, link, info, entry size, alignment), and every section SIZE
    equal except those of .data and of the symbol names (.strtab);
  - .data holds the same objects in the same order (its OBJECT symbols with a size; the
    name of a LOCAL one with counter digits ignored, as class "equiv" of the judge does),
    each with the same size and bytes, except print_fmt_* objects, which may differ in
    the digits at the end of generated names (elfcmp.STR_DIGITS; any number of digits)
    and so in size; at least one such object must differ, or this is not the case the
    script is for;
  - every byte of .data outside those objects is zero. Such a run in front of an object
    must be padding in both files: shorter than the largest alignment that the
    object's place shows in BOTH files (the lowest set bit of its offset in each,
    capped by the section's alignment). Its length may differ between the files,
    because a longer string moves what follows, but zero bytes that no alignment
    explains are refused. The run after the last object is shorter than the section's
    alignment;
  - the symbol tables have the same entries in the same order: binding, type,
    visibility and section equal; the size equal (print_fmt_* objects apart); the name
    equal, or for a LOCAL symbol equal apart from counter digits; the value equal, or
    for a symbol in .data the same "object + offset";
  - every relocation section has the same entries in the same order: place, type and
    target equal once places and targets inside .data are read as "object + offset".
    Inside a print_fmt_* object that differs, an offset is read as "piece of text
    between two generated names + offset in that piece" (the digits move what is
    behind them), and an offset that lands inside the digits is refused. A relocation
    without an explicit addend (REL) whose symbol lies in .data is refused: its
    addend is in the bytes it relocates and is not decoded here;
  - every other section with bytes is byte-identical.
What it does not show: anything about a place in .data that no sized OBJECT symbol
covers (such bytes must be zero here, so an object with unnamed data in .data is
refused, not judged)."""
import bisect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from elfcmp import COUNTER, ELF_ERRORS, HEADER, RELOC_TYPES, SHT_NOBITS, SHT_STRTAB, SHT_SYMTAB, STB_LOCAL, STR_DIGITS, Obj  # noqa: E402


def digits_free(x):
    """A byte string cut at the digits of generated names, the digits themselves left
    out (no stand-in character that the text could hold itself)."""
    parts = STR_DIGITS.split(x)
    return [p for k, p in enumerate(parts) if k % 3 != 2]


def name_key(s):
    return COUNTER.sub("#", s["name"]) if s["bind"] == STB_LOCAL else s["name"]


def data_objects(o):
    idx = [i for i, s in enumerate(o.sec) if s["name"] == ".data"]
    if len(idx) != 1:
        return None, []
    syms = sorted((s["value"], s["size"], name_key(s)) for s in o.syms if s["shndx"] == idx[0] and s["type"] == 1 and s["size"])
    # Why the number: two LOCAL objects may differ in counter digits only ("obj.1",
    # "obj.2") and so share a key; "the first of them" and "the second" are different
    # objects, and a pointer that moved from one to the other must not pass (ninth review).
    seen, out = {}, []
    for v, z, n in syms:
        seen[n] = seen.get(n, 0) + 1
        out.append((v, z, n if seen[n] == 1 else f"{n} (number {seen[n]} of that name)"))
    return idx[0], out


def inside(text, off):
    """An offset inside a format string as (number of the piece of text between generated
    names' digits, offset in that piece), so that it means the same place when the
    digits have another length; ("digits", number) if it lands in the digits."""
    pos, piece = 0, 0
    for m in STR_DIGITS.finditer(text):
        if off < m.start(2):
            return (piece, off - pos)
        if off < m.end(2):
            return ("digits", piece)
        pos, piece = m.end(2), piece + 1
    return (piece, off - pos)


def where(syms, starts, off, data=None, grown=()):
    """An offset in .data as (object name, offset inside it); the byte after an object's
    last as (name, "end"); else ("pad", distance from the end of the object before).
    Inside an object named in GROWN the offset is read by inside()."""
    k = bisect.bisect_right(starts, off) - 1
    if k >= 0 and off < syms[k][0] + syms[k][1]:
        if syms[k][2] in grown:
            return (syms[k][2],) + inside(data[syms[k][0]:syms[k][0] + syms[k][1]], off - syms[k][0])
        return (syms[k][2], off - syms[k][0])
    if k >= 0 and off == syms[k][0] + syms[k][1]:
        return (syms[k][2], "end")
    return ("pad", off - (syms[k][0] + syms[k][1]) if k >= 0 else off)


def lowbit(v, cap):
    """The largest power of two, at most CAP, that divides V."""
    return cap if v == 0 else min(v & -v, cap)


def compare(path_a, path_b):
    """(reasons why something else differs, lines to print). No reasons: only print_fmt_*
    objects of .data differ, in the digits of generated names."""
    try:
        a, b = Obj(path_a), Obj(path_b)
    except ELF_ERRORS as e:
        return ["unreadable: " + str(e)], []
    bad = []
    if a.header != b.header:
        return ["ELF header"], []
    if len(a.sec) != len(b.sec):
        return [f"number of sections ({len(a.sec)} / {len(b.sec)})"], []
    ia, sa = data_objects(a)
    ib, sb = data_objects(b)
    if ia is None or ib is None or ia != ib:
        return ["not exactly one .data section at the same place in both"], []
    for i, (s, t) in enumerate(zip(a.sec, b.sec)):
        if HEADER(s) != HEADER(t):
            return [f"section header of {s['name']} / {t['name']}"], []
        if s["size"] != t["size"] and i != ia and not (s["type"] == SHT_STRTAB and s["name"] == ".strtab"):
            bad.append(f"size of {s['name']} ({s['size']} / {t['size']})")
    da = a.d[a.sec[ia]["off"]:a.sec[ia]["off"] + a.sec[ia]["size"]]
    db = b.d[b.sec[ib]["off"]:b.sec[ib]["off"] + b.sec[ib]["size"]]
    align = max(a.sec[ia]["align"], 1)
    if [x[2] for x in sa] != [x[2] for x in sb]:
        return bad + [".data does not hold the same objects in the same order"], []
    grown = []
    for (va, za, n), (vb, zb, _) in zip(sa, sb):
        xa, xb = da[va:va + za], db[vb:vb + zb]
        if xa == xb:
            continue
        if n.startswith("print_fmt_") and " (number " not in n and digits_free(xa) == digits_free(xb):
            grown.append((n, za, zb))
        else:
            bad.append(f".data object {n} differs")
    if not grown:
        bad.append("no print_fmt_* object of .data differs in the digits of generated names: not the case this script is for")
    # what lies between the objects: zero bytes, and no more of them than padding needs.
    # Why both files: an object's alignment is not written anywhere; the most it can be
    # is what its place shows in both files, and real padding is shorter than that.
    for label, d, syms, other in (("first", da, sa, sb), ("second", db, sb, sa)):
        end = 0
        for (v, z, n), (w, _, _) in zip(syms + [(len(d), 0, "the end of .data")], other + [(None, 0, "")]):
            if v < end:
                bad.append(f"{label} file: .data objects overlap at {n}")
            gap = d[end:v]
            if gap.strip(b"\0"):
                bad.append(f"{label} file: non-zero bytes of .data before {n} belong to no object")
            most = align if w is None else min(lowbit(v, align), lowbit(w, align))
            if len(gap) >= most:
                bad.append(f"{label} file: {len(gap)} zero bytes before {n} are more than padding to {most} bytes needs")
            end = max(end, v + z)
    starts_a, starts_b = [x[0] for x in sa], [x[0] for x in sb]
    grown_names = {n for n, _, _ in grown}
    if len(a.syms) != len(b.syms):
        bad.append(f"number of symbols ({len(a.syms)} / {len(b.syms)})")
    for x, y in zip(a.syms, b.syms):
        kx, ky = name_key(x), name_key(y)
        if (x["bind"], x["type"], x["other"], x["shndx"], kx) != (y["bind"], y["type"], y["other"], y["shndx"], ky):
            bad.append(f"symbol {x['name']} / {y['name']}")
        elif x["size"] != y["size"] and not (x["shndx"] == ia and x["type"] == 1 and kx in grown_names and where(sa, starts_a, x["value"])[0] == kx):
            bad.append(f"size of symbol {x['name']} ({x['size']} / {y['size']})")
        elif x["shndx"] == ia:
            wa, wb = where(sa, starts_a, x["value"], da, grown_names), where(sb, starts_b, y["value"], db, grown_names)
            if wa != wb or "digits" in wa:
                bad.append(f"place of symbol {x['name']} in .data")
        elif x["value"] != y["value"]:
            bad.append(f"value of symbol {x['name']}")

    def relocs(o, syms, starts, d):
        out = []
        for s in o.sec:
            if s["type"] not in RELOC_TYPES:
                continue
            tgt = s["info"]
            for place, typ, addend, symi in o.relocations(s):
                sym = o.syms[symi]
                p = where(syms, starts, place, d, grown_names) if tgt == ia else place
                if sym["shndx"] == ia and addend is None:
                    # Why: the addend is in the relocated bytes; equal bytes then mean
                    # another place wherever an object in front has moved
                    t = ("REL into .data: not judged", o.ids[tgt], place)
                    refused.append(f"a relocation of {o.ids[tgt]} without an explicit addend points into .data: not judged")
                elif sym["shndx"] == ia:
                    t = ("in .data",) + where(syms, starts, sym["value"] + addend, d, grown_names)
                else:
                    # the symbol itself was compared above, entry by entry
                    t = (symi, addend)
                if "digits" in t or (tgt == ia and "digits" in p):
                    refused.append(f"a relocation of {o.ids[tgt]} lands inside the digits of a generated name")
                out.append((o.ids[tgt], p, typ, t))
        return out

    refused = []
    ra, rb = relocs(a, sa, starts_a, da), relocs(b, sb, starts_b, db)
    bad += sorted(set(refused))[:3]
    if len(ra) != len(rb):
        bad.append(f"number of relocations {len(ra)} / {len(rb)}")
    ndiff = sum(1 for x, y in zip(ra, rb) if x != y)
    if ndiff:
        bad.append(f"{ndiff} relocations differ once .data is read by object; the first: {next((x, y) for x, y in zip(ra, rb) if x != y)}")
    others = 0
    for i, (s, t) in enumerate(zip(a.sec, b.sec)):
        if i == ia or s["type"] in RELOC_TYPES or s["type"] in (SHT_NOBITS, SHT_SYMTAB) or (s["type"] == SHT_STRTAB and s["name"] == ".strtab"):
            continue
        if a.d[s["off"]:s["off"] + s["size"]] != b.d[t["off"]:t["off"] + t["size"]]:
            bad.append(f"section {s['name']} differs")
        others += 1
    relsec = sum(1 for x, y in zip(a.sec, b.sec) if x["type"] in RELOC_TYPES and a.d[x["off"]:x["off"] + x["size"]] != b.d[y["off"]:y["off"] + y["size"]])
    lines = [f".data: {len(da)} / {len(db)} bytes, {len(sa)} objects; format strings with other digits: " + ", ".join(f"{n} {x}->{y} bytes" for n, x, y in grown),
             f"{others} other sections with bytes byte-identical; {len(a.syms)} symbols; {len(ra)} relocations, {relsec} relocation sections with other bytes, "
             f"all the same once .data is read by object: {'yes' if not ndiff and len(ra) == len(rb) else 'NO'}"]
    return bad, lines


if __name__ == "__main__":
    reasons, text = compare(sys.argv[1], sys.argv[2])
    for line in text:
        print(line)
    print("datashift: nothing else differs" if not reasons else "datashift: DIFFERS: " + "; ".join(reasons[:6]))
    sys.exit(1 if reasons else 0)
