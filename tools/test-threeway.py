#!/usr/bin/env python3
"""Tests of threeway.py without a compiler and without bubblewrap: the pure functions
(which objects get a verdict, how a saved command is rewritten), and whole runs in a
made-up pair of trees with a stand-in "compiler" (a shell script that copies a prepared
object and writes a dependency file) and stand-ins for bwrap and intree.sh. The cases
T1 to T3 are what a review (13 Dec 2026) got past the first version."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from mkelf import build  # noqa: E402
import threeway  # noqa: E402

t = tempfile.mkdtemp(prefix="kfh-test-threeway-")
fails = total = 0


def check(name, ok, detail=""):
    global fails, total
    total += 1
    fails += not ok
    print(("ok  " if ok else "FAIL"), name + (": " + detail if detail and not ok else ""))


# ---- pure functions
DEPS = "\nsource_k/foo.o := /src/k/foo.c\n\ndeps_k/foo.o := \\\n  /src/include/linux/kconfig.h \\\n"
check("took: the prelude among the dependencies", threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  /src/include/linux/prelude.h \\\n"))
check("took: a relative path among the dependencies", threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  include/linux/prelude.h \\\n"))
check("T2 not took: the path only in the command line", not threeway.took_prelude("savedcmd_k/foo.o := gcc -include /src/include/linux/prelude.h x" + DEPS))
check("not took: another header with that ending", not threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  /src/include/linux/prelude.h.orig \\\n  /src/myinclude/linux/prelude.h2 \\\n"))
# the eighth review: copies of kernel headers elsewhere, and the first normal compile of the rule
check("not took: tools/include/linux/prelude.h and /usr/include/linux/prelude.h", not threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  /src/tools/include/linux/prelude.h \\\n  /usr/include/linux/prelude.h \\\n"))
check("not took: tools/include/linux/prelude.h as a relative name", not threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  tools/include/linux/prelude.h \\\n  usr/include/linux/prelude.h \\\n"))
check("took, source tree known: that tree's file", threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  /src/include/linux/prelude.h \\\n", {"/src"}))
check("not took, source tree known: another tree's file", not threeway.took_prelude("savedcmd_k/foo.o := gcc x" + DEPS + "  /other/include/linux/prelude.h \\\n", {"/src"}))
RULE = ('cc_o_c() { gcc -Wp,-MMD,k/.foo.o.d -DX "$@" -c -o k/foo.o /src/k/foo.c; }; prelude=`./scripts/basic/prelude-ok --gcc include/generated/prelude-kernel /src/k/foo.c `; '
        'if [ -z "$prelude" ]; then cc_o_c; elif prelude_msg=`gcc -include include/generated/prelude-kernel.h -Wp,-MMD,k/.foo.o.d $prelude -Werror -c -o k/foo.o /src/k/foo.c 2>&1`; '
        'then [ -z "$prelude_msg" ] || printf x >&2; else cc_o_c; fi ; ./tools/objtool/objtool --orc k/foo.o')
c, why = threeway.rewrite(RULE, "k/foo.o", "/scratch/text.o")
check("rewrite: the prelude rule", c is not None and "k/foo.o" not in c and "k/.foo.o" not in c and c.count("/scratch/text.o") == 5 and "exit 9" in c and "else cc_o_c; fi" not in c, repr((c, why)))
check("rewrite: the rule's first normal compile is a failure too", c is not None and "then cc_o_c;" not in c and "exit 8" in c and c.count("cc_o_c") == 1, repr(c))
c3, why3 = threeway.rewrite(RULE + " ; cc_o_c", "k/foo.o", "/scratch/text.o")
check("no verdict: one more normal compile behind the rule", c3 is None and "not the prelude rule" in why3, repr((c3, why3)))
c2, why2 = threeway.rewrite(RULE.replace('if [ -z "$prelude" ]; then cc_o_c; elif ', 'if [ -z "$prelude" ]; then cc_o_c ; elif '), "k/foo.o", "/scratch/text.o")
check("no verdict: the first branch of the rule in another spelling", c2 is None and "not the prelude rule" in why2, repr((c2, why2)))
c, why = threeway.rewrite("ld -r -o k/built-in.a k/foo.o", "k/built-in.a", "/scratch/text.o")
check("no verdict: a command that is not the prelude rule (a link)", c is None and "not the prelude rule" in why, repr((c, why)))
c, why = threeway.rewrite(RULE.replace("-c -o k/foo.o /src/k/foo.c 2>&1", "-c -o /build/k/foo.o /src/k/foo.c 2>&1"), "k/foo.o", "/scratch/text.o")
check("T3 no verdict: the object named by an absolute path", c is None and "does not know" in why, repr((c, why)))
c, why = threeway.rewrite(RULE + " ; " + RULE, "k/foo.o", "/scratch/text.o")
check("no verdict: two fallbacks in one command", c is None, repr((c, why)))
check("no verdict: no saved command", threeway.rewrite(None, "k/foo.o", "/scratch/text.o")[0] is None)

# ---- whole runs with stand-ins
tools = os.path.join(t, "tools")
os.makedirs(tools)
for f in ("threeway.py", "elfcmp.py"):
    shutil.copy(os.path.join(here, f), tools)
binp = os.path.join(t, "bin")
os.makedirs(binp)


def script(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


# no mounts here: the tree is used where it is, and "the build path" is the tree itself
script(os.path.join(binp, "bwrap"), '#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n')
script(os.path.join(tools, "intree.sh"), '#!/bin/sh\n[ "$1" = --path ] && echo "$2"\n')
# the "compiler": fakecc COPY DEPTEXT RC ... -Wp,-MMD,DEPFILE ... -o OUT ...
script(os.path.join(binp, "fakecc"), '#!/bin/sh\nsrc=$1; deps=$2; rc=$3; shift 3\nwhile [ $# -gt 0 ]; do case $1 in -Wp,-MMD,*) d=${1#-Wp,-MMD,};; -o) out=$2; shift;; esac; shift; done\n'
       '[ "$rc" = 0 ] || exit "$rc"\ncp "$src" "$out" && printf "%s\\n" "$deps" >"$d"\n')


def obj(path, text, fsize=9):
    build(path, [dict(name=".text", type=1, flags=6, data=text, align=16)], [("f", 1, 2, 0, 1, 0, fsize)])


def trees(name, text_obj_bytes, took=True, text_deps="k/foo.o: /src/include/linux/prelude.h", rc=0, out_in_cmd="k/foo.o", gch_elsewhere=False):
    """BASE/k/foo.o (normal), PRE/k/foo.o (precompiled) and a .cmd whose attempt, run
    again, gives an object with TEXT_OBJ_BYTES."""
    root = os.path.join(t, name)
    base, pre = os.path.join(root, "base"), os.path.join(root, "pre")
    for d in (os.path.join(base, "k"), os.path.join(pre, "k"), os.path.join(pre, "include/generated")):
        os.makedirs(d)
    obj(os.path.join(base, "k/foo.o"), b"\x90" * 8 + b"\xc3")
    obj(os.path.join(pre, "k/foo.o"), b"\x90" * 7 + b"\xcc\xc3")
    obj(os.path.join(root, "text.obj"), text_obj_bytes)
    shutil.copy(os.path.join(base, "k/foo.o"), os.path.join(root, "normal.obj"))
    with open(os.path.join(pre, "include/generated/prelude-kernel.h"), "w") as f:
        f.write("/* wrapper */\n")
    with open(os.path.join(pre, "include/generated/prelude-kernel.post.h"), "w") as f:
        f.write("register unsigned long __prelude_greg_0 asm(\"rsp\");\n#define X 1\n")
    # (no prelude-kernel.h.gch here: the stand-in for bwrap mounts nothing, so it could
    # not be hidden; that the real copy leaves *.gch out is one line of shutil)
    if gch_elsewhere:
        with open(os.path.join(pre, "k/other.h.gch"), "w") as f:
            f.write("precompiled\n")
    cc = f"fakecc {root}/text.obj '{text_deps}' {rc}"
    cmd = (f'cc_o_c() {{ fakecc {root}/normal.obj "k/foo.o: /src/k/foo.c" 0 -Wp,-MMD,k/.foo.o.d "$$@" -c -o k/foo.o /src/k/foo.c; }}; prelude=`echo -include post.h`; '
           f'if [ -z "$$prelude" ]; then cc_o_c; elif prelude_msg=`{cc} -Wp,-MMD,k/.foo.o.d $$prelude -Werror -c -o {out_in_cmd} /src/k/foo.c 2>&1`; '
           f'then [ -z "$$prelude_msg" ] || printf x >&2; else cc_o_c; fi')
    with open(os.path.join(pre, "k/.foo.o.cmd"), "w") as f:
        f.write(f"savedcmd_k/foo.o := {cmd}\n\nsource_k/foo.o := /src/k/foo.c\n\ndeps_k/foo.o := \\\n  /src/include/linux/kconfig.h \\\n"
                + ("  /src/include/linux/prelude.h \\\n" if took else "") + "\nk/foo.o: $(deps_k/foo.o)\n")
    return base, pre


def run(base, pre, *objs):
    env = dict(os.environ, PATH=binp + os.pathsep + os.environ["PATH"])
    r = subprocess.run([sys.executable, os.path.join(tools, "threeway.py"), base, pre] + list(objs), capture_output=True, text=True, env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


SAME, OTHER = b"\x90" * 7 + b"\xcc\xc3", b"\x90" * 6 + b"\xcc\xcc\xc3"
b_, p_ = trees("same", SAME)
rc, out = run(b_, p_, "k/foo.o")
check("run: text compile equals the precompiled object", "text/precompiled: same" in out and "normal/precompiled: differ" in out and "took the prelude: yes" in out, out)
b_, p_ = trees("differ", OTHER)
rc, out = run(b_, p_, "k/foo.o")
check("run: text compile gives another object", "text/precompiled: DIFFER" in out, out)
b_, p_ = trees("nottook", SAME, took=False)
rc, out = run(b_, p_, "k/foo.o")
check("T1 run: an object that did not take the prelude gets no verdict", "did not take the prelude" in out and "text/precompiled" not in out, out)
b_, p_ = trees("fallback", SAME, rc=1)
rc, out = run(b_, p_, "k/foo.o")
check("run: the attempt fails: no verdict, and no quiet normal compile", "no verdict" in out and "the attempt with the text prelude failed" in out and "text/precompiled" not in out, out)
b_, p_ = trees("nodep", SAME, text_deps="k/foo.o: /src/k/foo.c")
rc, out = run(b_, p_, "k/foo.o")
check("run: the text compile did not read the prelude: no verdict", "did not read the prelude" in out and "text/precompiled" not in out, out)
b_, p_ = trees("abs", SAME)
before = open(os.path.join(p_, "k/foo.o"), "rb").read()
with open(os.path.join(p_, "k/.foo.o.cmd")) as f:
    text = f.read()
with open(os.path.join(p_, "k/.foo.o.cmd"), "w") as f:
    f.write(text.replace("-Werror -c -o k/foo.o", f"-Werror -c -o {p_}/k/foo.o"))
rc, out = run(b_, p_, "k/foo.o")
check("T3 run: an absolute output path: no verdict, and the tree's object is untouched",
      "does not know" in out and "text/precompiled" not in out and open(os.path.join(p_, "k/foo.o"), "rb").read() == before, out)
b_, p_ = trees("gch", SAME, gch_elsewhere=True)
rc, out = run(b_, p_, "k/foo.o")
check("T4 run: a precompiled file elsewhere in the tree: no verdict for any object", rc == 2 and "precompiled files are visible" in out and "text/precompiled" not in out, out)
b_, p_ = trees("turned", SAME)
with open(os.path.join(p_, "k/.foo.o.cmd")) as f:
    text = f.read()
with open(os.path.join(p_, "k/.foo.o.cmd"), "w") as f:
    f.write(text.replace("prelude=`echo -include post.h`", "prelude=`true`"))
rc, out = run(b_, p_, "k/foo.o")
check("T1 run: the helper turns the file away in the text compile: no verdict, no normal compile", "no verdict" in out and "turned the file away" in out and "text/precompiled" not in out, out)
b_, p_ = trees("linkgch", SAME)
outside = os.path.join(t, "outside")
os.makedirs(outside)
with open(os.path.join(outside, "other.h.gch"), "w") as f:
    f.write("precompiled\n")
os.symlink(outside, os.path.join(p_, "k/lnk"))
rc, out = run(b_, p_, "k/foo.o")
check("T2 run: a precompiled file behind a symbolic link: no verdict for any object", rc == 2 and "precompiled files are visible" in out and "text/precompiled" not in out, out)
b_, p_ = trees("dangling", SAME)
os.symlink(os.path.join(t, "nowhere"), os.path.join(p_, "k/dangling"))
rc, out = run(b_, p_, "k/foo.o")
check("run: a dangling symbolic link in the tree does not stop the search", "text/precompiled: same" in out or "the search for precompiled files failed" in out, out)
b_, p_ = trees("noobj", SAME)
rc, out = run(b_, p_)
check("run: no objects given says so", rc == 2 and "no objects given" in out, out)
rc, out = run(b_, p_, "k/missing.o")
check("run: an object without a .cmd file: no verdict", "no .cmd file" in out, out)
print(f"test-threeway: {total} cases, {fails} failed")
shutil.rmtree(t, ignore_errors=True)
sys.exit(1 if fails else 0)
