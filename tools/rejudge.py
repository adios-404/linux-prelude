#!/usr/bin/env python3
"""rejudge.py PAIRS.tar: judge the object pairs of a savepairs.py archive again with the
object-level checks of the current elfcmp.py (no compiler is run, so the classes that
need a re-run of the compile, reorder and shuffle, come out as "needs-asm"). Prints the
count per class and every pair that is none of: equiv, equiv-str, symorder, srcversion, loose,
nodebug, relinked-str."""
import collections
import os
import re
import sys
import tarfile
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vmocmp  # noqa: E402
from elfcmp import loose_equal, only_srcversion, strict_equiv, symbol_order_only, undefined_diff  # noqa: E402


def extra_undefined_matters(t, rel, a, b):
    """As objcmp.py: "loose" with an undefined symbol that only one tree has is accepted
    for built-in code compiled from C only (the module loader resolves every undefined
    symbol of a module). The archive holds the saved command of the object."""
    d = undefined_diff(a, b)
    if d is None:
        return True
    if not (d[0] or d[1]):
        return False
    dn, bn = os.path.split(rel)
    try:
        with open(os.path.join(t, "prel", dn, "." + bn + ".cmd"), errors="replace") as f:
            first = f.readline()
    except OSError:
        return True
    # the test objcmp.py uses: a compile of a .c file ("lib/.copy_page_64.o.d" in the
    # command of an assembly file also contains ".c": sixth review)
    from_c = bool(re.search(r" -c -o \S+\.o \S+\.c(?:[;\s]|$)", first))
    return not from_c or " -DMODULE " in first + " "

def compiled_from_c(t, rel):
    """True if the archive holds the object's saved command and it is a compile of a .c
    file (objcmp.py's own test). No command file: not known, so no."""
    dn, bn = os.path.split(rel)
    try:
        with open(os.path.join(t, "prel", dn, "." + bn + ".cmd"), errors="replace") as f:
            first = f.readline()
    except OSError:
        return False
    return bool(re.search(r" -c -o \S+\.o \S+\.c(?:[;\s]|$)", first))


def linked(t, rel):
    """True if the saved command of the object is a link, not a compile."""
    dn, bn = os.path.split(rel)
    try:
        with open(os.path.join(t, "prel", dn, "." + bn + ".cmd"), errors="replace") as f:
            first = f.readline()
    except OSError:
        return False
    return " -c -o " not in first and " -r " in first


def judge(t, rel):
    """The class of one extracted pair (t/base/REL, t/prel/REL) and the reason if none fits."""
    a, b = os.path.join(t, "base", rel), os.path.join(t, "prel", rel)
    ok, why = strict_equiv(a, b)
    if ok:
        return "equiv", ""
    if strict_equiv(a, b, strings=True)[0]:
        return "equiv-str", ""
    if compiled_from_c(t, rel) and not vmocmp.compare(a, b, out=lambda *_: None, strlen=True):
        return "equiv-strlen", ""
    if symbol_order_only(a, b)[0]:
        return "symorder", ""
    if rel.endswith(".mod.o") and only_srcversion(a, b):
        return "srcversion", ""
    if loose_equal(a, b)[0] and not extra_undefined_matters(t, rel, a, b):
        return "loose", ""
    if loose_equal(a, b, ignore_debug=True)[0] and not extra_undefined_matters(t, rel, a, b):
        return "nodebug", ""
    if linked(t, rel) and not vmocmp.compare(a, b, out=lambda *_: None):
        # a linked object (not a compile): equal, bytes included, apart from counter
        # digits and the places of merged strings (objcmp.py "relinked-str", which also
        # checks the parts; here the parts are not known, the byte check is the same)
        return "relinked-str", ""
    if linked(t, rel) and not vmocmp.compare(a, b, out=lambda *_: None, strlen=True):
        return "relinked-strlen", ""
    return "needs-asm", why


c = collections.Counter()
rest = []
# Why pair by pair: an arm64 chain's archive is 700 MB; extracting all of it at once
# takes that much disk or memory (/tmp) next to running jobs.
with tarfile.open(sys.argv[1]) as tar:
    names = set(tar.getnames())
    for name in sorted(names):
        if not (name.startswith("prel/") and name.endswith(".o")):
            continue
        rel = name[len("prel/"):]
        dn, bn = os.path.split(rel)
        with tempfile.TemporaryDirectory(prefix="kfh-rejudge-") as t:
            want = [name, "base/" + rel] + [x for x in (os.path.join("prel", dn, "." + bn + ".cmd"),) if x in names]
            for w in want:
                if w in names:
                    tar.extract(w, t, filter="data")
            cls, why = judge(t, rel)
        c[cls] += 1
        if cls == "needs-asm":
            rest.append((rel, why))
print("rejudge:", dict(c))
for rel, why in sorted(rest):
    print("   ", rel, "|", why)
if not c:
    print("rejudge: no pair in the archive")
# Why a status: "needs-asm" pairs are NOT judged here, and an empty archive is no result.
sys.exit(0 if c and not rest else 1)
