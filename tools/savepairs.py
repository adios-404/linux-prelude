#!/usr/bin/env python3
"""savepairs.py BASE_OUT PRELUDE_OUT OUT.tar: keep every object that is not byte-identical
in the two build folders (both files, and their .cmd files), so that it can be judged
again later with a changed comparison tool without building again. Objects over 64 MB
(the linked kernel) and tools/ are left out. In the archive: base/PATH and prel/PATH.
rejudge.py reads such an archive."""
import hashlib
import os
import sys
import tarfile

base, pre, out = sys.argv[1], sys.argv[2], sys.argv[3]
BIG = 64 << 20


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.digest()


n = size = 0
skipped = []                             # what this archive does NOT hold, said at the end
with tarfile.open(out + ".tmp", "w") as tar:
    for root, _, files in os.walk(pre):
        for name in sorted(files):
            if not name.endswith(".o"):
                continue
            rel = os.path.relpath(os.path.join(root, name), pre)
            a, b = os.path.join(base, rel), os.path.join(pre, rel)
            if rel.startswith("tools/"):
                continue
            if not os.path.isfile(a):
                skipped.append(rel + " (only in the prelude tree)")
                continue
            if os.path.getsize(a) > BIG or os.path.getsize(b) > BIG:
                if os.path.getsize(a) != os.path.getsize(b) or digest(a) != digest(b):
                    skipped.append(rel + " (over 64 MB)")
                continue
            if digest(a) == digest(b):
                continue
            d, f = os.path.split(rel)
            for tree, tag in ((base, "base"), (pre, "prel")):
                tar.add(os.path.join(tree, rel), arcname=f"{tag}/{rel}")
                cmd = os.path.join(tree, d, "." + f + ".cmd")
                if os.path.isfile(cmd):
                    tar.add(cmd, arcname=f"{tag}/{os.path.join(d, '.' + f + '.cmd')}")
                size += os.path.getsize(os.path.join(tree, rel))
            n += 1
for root, _, files in os.walk(base):
    for name in files:
        rel = os.path.relpath(os.path.join(root, name), base)
        if name.endswith(".o") and not rel.startswith("tools/") and not os.path.isfile(os.path.join(pre, rel)):
            skipped.append(rel + " (only in the normal tree)")
os.replace(out + ".tmp", out)
print(f"savepairs: {n} object pairs that are not byte-identical, {size / 1e6:.0f} MB, in {out}")
if skipped:
    print(f"savepairs: NOT in the archive ({len(skipped)}): " + "; ".join(sorted(skipped)[:10]))
