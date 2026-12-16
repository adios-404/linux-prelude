"""mkelf.py: writes small ELF64 relocatable files for the tests of elfcmp.py and objcmp.py
(test-elfcmp.py, test-objcmp.py). Not a tool of its own."""
import struct
def build(path, secs, syms=(), relas=None, e_flags=0, machine=62):
    """secs: list of dict(name,type,flags,data,align,link,info,entsize). syms: (name,bind,type,other,shndx,value,size); shndx counts user sections from 1.
    relas: {secname: [(off, symidx, rtype, addend)]}"""
    relas = relas or {}
    user = [dict(dict(type=1, flags=0, data=b"", align=1, link=0, info=0, entsize=0), **s) for s in secs]
    names = {}
    for i, s in enumerate(user, 1): names[s["name"]] = i
    allsec = list(user)
    # symtab
    strtab = b"\0"; symdata = b"\0" * 24
    allsyms = [("",0,0,0,0,0,0)] + list(syms)
    symdata = b""
    for (n, bind, typ, other, shndx, val, size) in allsyms:
        off = 0
        if n:
            off = len(strtab); strtab += n.encode() + b"\0"
        symdata += struct.pack("<IBBHQQ", off, (bind << 4) | typ, other, shndx, val, size)
    nuser = len(user)
    relsecs = []
    for sn, lst in relas.items():
        d = b"".join(struct.pack("<QQq", o, (si << 32) | rt, a) for o, si, rt, a in lst)
        relsecs.append(dict(name=".rela" + sn, type=4, flags=0x40, data=d, align=8, link=nuser + len(relas) + 1, info=names[sn], entsize=24))
    allsec += relsecs
    symidx = len(allsec) + 1
    allsec.append(dict(name=".symtab", type=2, flags=0, data=symdata, align=8, link=symidx + 1, info=1, entsize=24))
    allsec.append(dict(name=".strtab", type=3, flags=0, data=strtab, align=1, link=0, info=0, entsize=0))
    shstr = b"\0"; noff = {}
    for s in allsec + [dict(name=".shstrtab")]:
        noff[s["name"]] = len(shstr); shstr += s["name"].encode() + b"\0"
    allsec.append(dict(name=".shstrtab", type=3, flags=0, data=shstr, align=1, link=0, info=0, entsize=0))
    body = b""; hdr_off = 64; offs = []
    for s in allsec:
        offs.append(hdr_off + len(body)); body += s["data"] + b"\0" * (-len(s["data"]) % 8)
    shoff = hdr_off + len(body)
    sh = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    for s, o in zip(allsec, offs):
        sz = s.get("size", len(s["data"]))
        sh += struct.pack("<IIQQQQIIQQ", noff[s["name"]], s["type"], s["flags"], 0, o, sz, s["link"], s["info"], s["align"], s["entsize"])
    eh = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8 + struct.pack("<HHIQQQIHHHHHH", 1, machine, 1, 0, 0, shoff, e_flags, 64, 0, 0, 64, len(allsec) + 1, len(allsec))
    open(path, "wb").write(eh + body + sh)


def build32(path, secs, syms=()):
    """A 32-bit little-endian relocatable file with the given sections (dicts as for
    build()) and symbols; no relocations."""
    user = [dict(dict(type=1, flags=0, data=b"", align=1, link=0, info=0, entsize=0), **x) for x in secs]
    strtab = b"\0"
    symdata = b""
    for (n, bind, typ, other, shndx, val, size) in [("", 0, 0, 0, 0, 0, 0)] + list(syms):
        off = 0
        if n:
            off = len(strtab)
            strtab += n.encode() + b"\0"
        symdata += struct.pack("<IIIBBH", off, val, size, (bind << 4) | typ, other, shndx)
    allsec = user + [dict(name=".symtab", type=2, flags=0, data=symdata, align=4, link=len(user) + 2, info=1, entsize=16),
                     dict(name=".strtab", type=3, flags=0, data=strtab, align=1, link=0, info=0, entsize=0)]
    shstr = b"\0"
    noff = {}
    for x in allsec + [dict(name=".shstrtab")]:
        noff[x["name"]] = len(shstr)
        shstr += x["name"].encode() + b"\0"
    allsec.append(dict(name=".shstrtab", type=3, flags=0, data=shstr, align=1, link=0, info=0, entsize=0))
    body = b""
    offs = []
    for x in allsec:
        offs.append(52 + len(body))
        body += x["data"] + b"\0" * (-len(x["data"]) % 4)
    shoff = 52 + len(body)
    sh = b"\0" * 40
    for x, o in zip(allsec, offs):
        sh += struct.pack("<IIIIIIIIII", noff[x["name"]], x["type"], x["flags"], 0, o, len(x["data"]), x["link"], x["info"], x["align"], x["entsize"])
    eh = b"\x7fELF" + bytes([1, 1, 1, 0]) + b"\0" * 8 + struct.pack("<HHIIIIIHHHHHH", 1, 3, 1, 0, 0, shoff, 0, 52, 0, 0, 40, len(allsec) + 1, len(allsec))
    with open(path, "wb") as f:
        f.write(eh + body + sh)
