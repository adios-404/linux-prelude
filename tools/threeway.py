#!/usr/bin/env python3
"""threeway.py BASE_TREE PREL_TREE OBJ...   (GCC trees built by s2build.sh / s2sub.sh)

For objects that took the prelude and differ from the normal build's: is it the
PRECOMPILING that changes the object, or the prelude's declarations standing in front?
Each object's saved command of the prelude tree is run a second time into a scratch
file with the precompiled files hidden (a copy of include/generated without *.gch is
mounted over it, so GCC reads the same wrapper header as text). Printed per object:

    normal/precompiled  same | differ     (the two trees' objects)
    text/precompiled    same | DIFFER     (byte for byte)
    functions whose size differs between normal and precompiled, and section sizes

or "no verdict" with the reason. A verdict is given only if ALL of this holds (rewritten
13 Dec 2026 after a review showed how the first version could say "same" wrongly):
  - the object took the prelude in the build: include/linux/prelude.h is in the
    DEPENDENCY lines of its .cmd file (not merely somewhere in the command);
  - its saved command is the prelude rule, and BOTH places where the rule compiles the
    normal way (the helper turned the file away; the attempt failed) are replaced by a
    failure, so the text compile cannot quietly be the normal one;
  - once the object and its dot-files are replaced by scratch paths, the command does
    not name the object in any other form;
  - no precompiled file (*.gch, *.pch) is visible anywhere in the tree as the command
    sees it, symbolic links followed (so the source tree behind the "source" link is
    searched too); checked once, in the same sandbox, and a search that fails counts
    as "visible";
  - the text compile's own dependency file lists include/linux/prelude.h;
  - the prelude tree's object has the same bytes before and after (the tree is mounted
    read-only for the command as well).
Nothing in either tree is changed. Needs bubblewrap (as intree.sh)."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from elfcmp import Obj  # noqa: E402

INTREE = os.path.join(here, "intree.sh")
FALLBACK = "else cc_o_c; fi"
NO_FALLBACK = "else echo threeway: the attempt with the text prelude failed >&2; exit 9; fi"
TURNED = 'if [ -z "$prelude" ]; then cc_o_c; elif '
NO_TURNED = 'if [ -z "$prelude" ]; then echo threeway: prelude-ok turned the file away in the text compile >&2; exit 8; elif '
FIELD = re.compile(r"[^\s\\()$]+")


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def cmd_file(tree, rel):
    d, b = os.path.split(rel)
    with open(os.path.join(tree, d, "." + b + ".cmd"), errors="replace") as f:
        return f.read()


def saved_cmd(text):
    first = text.split("\n", 1)[0]
    if " := " not in first:
        return None
    return first.split(" := ", 1)[1].replace("$(pound)", "#").replace("$$", "$")


def names_prelude(text, srctree=None):
    """Does a list of dependencies name the kernel's include/linux/prelude.h? With
    SRCTREE (the source tree's path) only that tree's file counts, or the relative
    name; without it any path that ends so, except the copies of kernel headers under
    tools/ and usr/."""
    for f in FIELD.findall(text):
        if f == "include/linux/prelude.h":
            return True
        if not f.endswith("/include/linux/prelude.h"):
            continue
        root = f[: -len("/include/linux/prelude.h")]
        if srctree is not None:
            if root in srctree:
                return True
        elif root.rsplit("/", 1)[-1] not in ("tools", "usr"):
            return True
    return False


def source_trees(tree):
    """The spellings of the source tree that a build tree's "source" link gives, or None
    if there is no such link (a made-up tree in the tests)."""
    link = os.path.join(tree, "source")
    if not os.path.islink(link):
        return None
    return {os.readlink(link).rstrip("/"), os.path.realpath(link)}


def took_prelude(text, srctree=None):
    """Does the .cmd file list the prelude among the object's DEPENDENCIES? The first
    line is the command itself and is not looked at."""
    return names_prelude(text.split("\n", 1)[1] if "\n" in text else "", srctree)


def rewrite(cmd, rel, dest):
    """(the command with the object and its dot-files replaced by DEST and the fallback
    made a failure, None), or (None, why there can be no verdict)."""
    if cmd is None:
        return None, "no saved command"
    if cmd.count(FALLBACK) != 1 or cmd.count(TURNED) != 1:
        return None, "the saved command is not the prelude rule"
    d, b = os.path.split(rel)
    edge = r"(?<![A-Za-z0-9_./-])(?:\./)?"
    c = re.sub(edge + re.escape(os.path.join(d, "." + b)), lambda m: dest + ".dot", cmd)
    c = re.sub(edge + re.escape(rel) + r"(?![A-Za-z0-9_])", lambda m: dest, c)
    # Why: an output named in a form the two patterns do not know (an absolute path, say)
    # would be written into the tree, over the object this tool compares with.
    for left in (rel, os.path.join(d, "." + b)):
        if re.search(r"(?<![A-Za-z0-9_])" + re.escape(left) + r"(?![A-Za-z0-9_])", c):
            return None, "the saved command names the object in a form the path rewrite does not know"
    c = c.replace(FALLBACK, NO_FALLBACK).replace(TURNED, NO_TURNED)
    # Why: what is left of the normal compile must be its definition and nothing that
    # runs it (a command with one more "cc_o_c" behind the rule would compile the normal
    # way over the text compile's object: ninth review).
    if c.count("cc_o_c") != 1:
        return None, "the saved command is not the prelude rule"
    return c, None


def funcs(path):
    o = Obj(path)
    return {s["name"]: s["size"] for s in o.syms if s["type"] == 2 and s["shndx"]}, {x["name"]: x["size"] for x in o.sec if x["size"] and x["type"] in (1, 8)}


def sandbox(pre, fixed, gen, script):
    """Run SCRIPT in the prelude tree at its build path: the tree read-only, the copy of
    include/generated without precompiled files over the real one."""
    return subprocess.run(["bwrap", "--die-with-parent", "--dev-bind", "/", "/", "--ro-bind", pre, fixed, "--ro-bind", gen, os.path.join(fixed, "include/generated"),
                           "--", "sh", "-c", 'cd "$0" && ' + script, fixed], capture_output=True, text=True)


def main(argv):
    if len(argv) < 4:
        print("threeway: no objects given: nothing was compared")
        return 2
    base, pre = os.path.abspath(argv[1]), os.path.abspath(argv[2])
    fixed = subprocess.run([INTREE, "--path", pre], capture_output=True, text=True).stdout.strip()
    tmp = tempfile.mkdtemp(prefix="kfh-threeway-")
    try:
        gen = os.path.join(tmp, "generated")
        shutil.copytree(os.path.join(pre, "include/generated"), gen, ignore=shutil.ignore_patterns("*.gch", "*.pch"))
        # Why the register lines go: <prelude>.post.h declares a second variable for every
        # global register variable, because GCC forgets the first one when it comes out of a
        # precompiled header. Read as text the first one is NOT forgotten, the second then
        # draws a warning, the attempt fails on -Werror and the rule falls back to the normal
        # compile (which is what the first version of this tool compared, wrongly).
        for name in os.listdir(gen):
            if name.startswith("prelude-") and name.endswith(".post.h"):
                with open(os.path.join(gen, name)) as f:
                    lines = f.readlines()
                with open(os.path.join(gen, name), "w") as f:
                    f.writelines(x for x in lines if not x.lstrip().startswith("register "))
        # Why: GCC takes NAME.gch for any header NAME it finds one next to. With none in
        # sight, the compile below cannot have loaded one.
        seen = sandbox(pre, fixed, gen, "find -L . \\( -name '*.gch' -o -name '*.pch' \\) -print")
        if seen.returncode != 0 or seen.stdout.strip() or seen.stderr.strip():
            print("threeway: no verdict for any object: " + ("precompiled files are visible to the text compile: " + " ".join(seen.stdout.split()[:3])
                                                              if seen.stdout.strip() else "the search for precompiled files failed: " + seen.stderr.strip()[-200:]))
            return 2
        srctree = source_trees(pre)
        for rel in argv[3:]:
            try:
                text = cmd_file(pre, rel)
            except OSError:
                print(f"{rel}: no verdict: no .cmd file in the prelude tree")
                continue
            if not took_prelude(text, srctree):
                print(f"{rel}: no verdict: the object did not take the prelude in the build")
                continue
            dest = os.path.join(tmp, "text.o")
            for f in (dest, dest + ".dot.d"):
                if os.path.exists(f):
                    os.unlink(f)
            c, why = rewrite(saved_cmd(text), rel, dest)
            if c is None:
                print(f"{rel}: no verdict: {why}")
                continue
            n, p = os.path.join(base, rel), os.path.join(pre, rel)
            before = digest(p)
            r = sandbox(pre, fixed, gen, c)
            if digest(p) != before:
                print(f"{rel}: no verdict: THE PRELUDE TREE'S OBJECT CHANGED while the command ran")
                continue
            if r.returncode != 0 or not os.path.exists(dest):
                print(f"{rel}: no verdict: the command did not run with the prelude as text: {r.stderr.strip()[-300:]}")
                continue
            try:
                with open(dest + ".dot.d", errors="replace") as f:
                    deps = f.read()
            except OSError:
                print(f"{rel}: no verdict: the text compile left no dependency file")
                continue
            if not names_prelude(deps, srctree):
                print(f"{rel}: no verdict: the text compile did not read the prelude")
                continue
            fa, sa = funcs(n)
            fb, sb = funcs(p)
            changed = sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k))
            print(f"{rel}: took the prelude: yes; normal/precompiled: {'same' if digest(n) == before else 'differ'}; "
                  f"text/precompiled: {'same' if digest(dest) == before else 'DIFFER'}; functions: {len(fa)} / {len(fb)}, with another size: {len(changed)}"
                  + ("" if not changed else " (" + ", ".join(f"{k} {fa.get(k)}->{fb.get(k)}" for k in changed[:6]) + (" ..." if len(changed) > 6 else "") + ")")
                  + "; sections with another size: " + (", ".join(f"{k} {sa.get(k)}->{sb.get(k)}" for k in sorted(set(sa) | set(sb)) if sa.get(k) != sb.get(k)) or "none"), flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
