#!/usr/bin/env python3
"""seccmp.py A B [--readelf PATH]: compare two ELF files section by section.

Prints every section whose bytes differ, with its size and the number of differing
bytes, and a total. Sections are matched by name and order. For looking at two linked
kernels (vmlinux, vmlinux.o) where a whole-file compare says little.
"""
import argparse
import os
import re
import subprocess

ap = argparse.ArgumentParser()
ap.add_argument("a")
ap.add_argument("b")
ap.add_argument("--readelf", default=os.path.expanduser("~/kfh/llvm/llvm-23.1.7-x86_64/bin/llvm-readelf"))
args = ap.parse_args()
ROW = re.compile(r"^\s*\[\s*(\d+)\]\s+(\S*)\s+(\S+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)")


def sections(path):
    out = subprocess.run([args.readelf, "-S", "-W", path], capture_output=True, text=True, check=True).stdout
    res = []
    for line in out.split("\n"):
        m = ROW.match(line)
        if m and m.group(3) not in ("NULL", "NOBITS"):
            res.append((m.group(2), m.group(3), int(m.group(5), 16), int(m.group(6), 16)))
    return res


sa, sb = sections(args.a), sections(args.b)
fa, fb = open(args.a, "rb"), open(args.b, "rb")
names_a, names_b = [s[0] for s in sa], [s[0] for s in sb]
if names_a != names_b:
    print("section lists differ:", sorted(set(names_a) ^ set(names_b))[:10])
same = diff = 0
for (name, typ, off, size), (name2, _, off2, size2) in zip(sa, sb):
    fa.seek(off)
    fb.seek(off2)
    da, db = fa.read(size), fb.read(size2)
    if da == db:
        same += 1
        continue
    diff += 1
    # counting byte by byte is slow in Python: only for sections up to 16 MB
    n = (sum(1 for x, y in zip(da, db) if x != y) + abs(len(da) - len(db))) if max(len(da), len(db)) <= (16 << 20) else "not counted"
    print(f"  differs: {name:28} {typ:10} size {size:>9} / {size2:>9}  differing bytes {n}")
print(f"{same} sections identical, {diff} differ")
