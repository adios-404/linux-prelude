#!/usr/bin/env python3
"""objcmp.py BASE_OUT PRELUDE_OUT [--objdump PATH] [--list N]

Compares every object file of a normal build with the same object of a prelude build.
  same       byte-identical
  equiv      identical except how local symbols are spelled: counter digits such as "_337"
             in __UNIQUE_ID_x_337 or ".714" in GCC's CSWTCH.714 (elfcmp.strict_equiv:
             every other byte, every relocation and every other symbol must match)
  equiv-str  as equiv, and counter digits may also differ INSIDE a string constant: digits
             after a "_", as many in one object as in the other (a warning that prints
             its own condition holds names such as __UNIQUE_ID_x_727). The text the
             kernel would print differs in those digits (elfcmp.strict_equiv, strings=True)
  equiv-strlen  a compiled object in which a generated name inside a merged string has
             another NUMBER of digits ("__compiletime_assert_689" against "_1043": the
             counter passed a power of ten). The section of merged strings has another
             size, and relocations that point at strings behind the changed one have
             other addends; every other byte is identical (vmocmp.py, strlen=True).
             Seen with a 30-header prelude on arm64: drivers/gpu/drm/vc4/vc4_kms.o.
             A linked object with such a part is relinked-strlen
  symorder   every section byte-identical, the same symbols and the same relocations; only
             the order of the entries of the symbol table differs
             (elfcmp.symbol_order_only)
  loose      identical outside sections the linker discards (see elfcmp.py). elfcmp.py
             allows undefined symbols that only one object has; here that is accepted
             only for built-in code compiled from C (not for module code: the module
             loader resolves every undefined symbol of a module; not for linked objects).
             The names of such symbols are printed at the end
  nodebug    as loose, and debug info left out too (configs with debug info: every object
             names its build directory there)
  reorder    the compiler's assembly output holds the same functions and data in another
             order (see asmcmp.py; GCC orders functions by a walk that depends on the order
             of declarations). How it is established, for both trees: the whole saved
             command of the object is run again into a scratch file and must give the
             tree's object byte for byte (so the command is what made the object: no stale
             file, no later step); the same command with -S gives the assembly, and the
             re-run in the prelude tree must have taken the prelude, the one in the normal
             tree must not; asmcmp.py must say "reorder"; and the two objects must have
             the same ELF header, sections (sizes, alignments) and defined and undefined
             symbols (elfcmp.same_layout)
  reorder-nodebug  as reorder, for objects with debug info: the debug sections are left
             out of the layout check, and the assembly is compared without its
             line-number directives and debug sections (asmcmp.py, debug=False)
  reorder-strlen  as reorder, but a section of mergeable strings (.rodata.str1.1) has
             another size: with the sanitizers GCC stores the names of its own labels
             ("*.Lubsan_data1"), and the label's number can have more digits in the
             other build. The strings themselves are compared by asmcmp.py (as the
             names they spell). Also reorder-strlen-nodebug
  reorder-pad  as reorder, but a section of plain data has another size, by less than
             its alignment: the same data objects in another order, with other padding
             between or after them (elfcmp.same_layout, pad_free). Combines with the
             others
  reorder-str  as reorder, and a string constant differs in the digits at the end of a
             generated name ("__UNIQUE_ID_x__1449"), as many digits in both: the text
             of a macro expansion that a warning prints (asmcmp.py, strdigits). Combines
             with -strlen and -nodebug
  gcov-stamp an object built with -fprofile-arcs (GCOV_PROFILE directories) that, with
             the other tree's path put in, differs only in the time stamp GCC writes
             into its coverage record (elfcmp.only_gcov_stamp). Such an object is never
             the same in two compiles, prelude or not
  shuffle    NOT equal: as reorder, but the assembly has the same lines in every function
             and in some functions in another order (asmcmp.py says when this is expected)
  srcversion a module's wrapper object (.mod.o) that differs only in the "srcversion="
             string: modpost hashes every file in the dependency lists of the module's
             objects, and the prelude adds its headers to those lists
  relinked   made by the linker from other objects (a module's foo-mod.o): both trees
             name the same parts in the same order (objects only, no archive), every
             part is accounted for, at least one of them is
             reorder, symorder or relinked, the two link commands are the same text, and
             the two linked objects have the same layout
             (elfcmp.same_layout). The bytes of the linked object are not compared
  relinked-str  made by the linker from other objects, at least one of them equiv-str
             (counter digits inside a string): the linker arranges merged strings by
             their contents, so strings stand in other places and relocations that
             point at them have other addends. Needs: the same parts in both trees,
             all accounted for; the two link commands the same text; and vmocmp.py
             finds the two linked objects equal, bytes included, apart from those
             digits and from where each merged string stands. Seen 13 Dec 2026 on
             arm64 (drivers/gpu/drm/drm.o, drivers/gpu/drm/vc4/vc4.o, Clang)
  shuffle-linked  NOT equal: as relinked, with a shuffle part among the parts
  path       the object contains the path of its build directory (and not the other
             tree's), and is byte-identical or equiv once that path is replaced by the
             other tree's (the two paths must have the same length for this)
  link-time  differs, and is one of the few objects made at link time from the symbol
             names or the kernel image (matched by exact name, see LINK_TIME). Both must
             be ELF files of the same kind; beyond that their content is not looked at
             here; seccmp.py compares vmlinux.o
  differ     anything else: unexplained. Also: an object only one tree has, a file that
             cannot be read, a check that crashed
The last line is "objcmp: N unexplained, M not equal but named (K objects, C compiled
from C, T took the prelude)"; the exit status is 1 if N or M is not 0, and also if there
was nothing to compare (no object at all, none compiled from C, or none that took the
prelude): two empty folders, or twice the same tree, are not "no difference".
and says, from the prelude build's .cmd files, which objects took the prelude (their
recorded dependencies name include/linux/prelude.h).
"""
import argparse
import collections
import itertools
import hashlib
import multiprocessing
import os
import re
import signal
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vmocmp  # noqa: E402
from elfcmp import loose_equal, only_gcov_stamp, only_srcversion, same_layout, strict_equiv, symbol_order_only, undefined_diff  # noqa: E402
from asmcmp import asm_equal  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("base")
ap.add_argument("pre")
ap.add_argument("--objdump", default=os.path.expanduser("~/kfh/llvm/llvm-23.1.7-x86_64/bin/llvm-objdump"))
ap.add_argument("--list", type=int, default=30)
ap.add_argument("--jobs", type=int, default=4)
ap.add_argument("--procs", type=int, default=0, help="judge the objects in this many PROCESSES instead of --jobs threads (a whole allmodconfig tree: "
                "the assembly comparison is Python and one thread at a time otherwise). The verdicts are the same either way")
ap.add_argument("--classes", action="store_true", help="also print one line 'class PATH CLASS' per object")
ap.add_argument("--none-took-ok", action="store_true", help="do not fail when no object took the prelude (an external module never does)")
args = ap.parse_args()


BIG = 64 << 20


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def saved_cmd(tree, rel):
    """The command line saved for TREE/REL (first line of its .cmd file), or None."""
    d, b = os.path.split(rel)
    try:
        with open(os.path.join(tree, d, "." + b + ".cmd"), errors="replace") as f:
            first = f.readline().rstrip("\n")
    except OSError:
        return None
    if " := " not in first:
        return None
    return first.split(" := ", 1)[1].replace("$(pound)", "#").replace("$$", "$")


def rerun(tree, rel, dest):
    """Run the whole saved command of TREE/REL again (compiler, then whatever follows it,
    such as objtool), with the object and its dot-files (.name.o.d, ...) replaced by
    scratch paths under DEST, so nothing in the tree changes. True if DEST was written."""
    cmd = saved_cmd(tree, rel)
    d, b = os.path.split(rel)
    dot = os.path.join(d, "." + b)
    if cmd is None or f" -c -o {rel} " not in cmd + " ":
        return False
    # Why the boundary: "mm/slab.o" must not match inside "arch/x86/mm/slab.o". A leading
    # "./" is part of the name ("./mm/slab.o" is the same file).
    edge = r"(?<![A-Za-z0-9_./-])(?:\./)?"
    cmd = re.sub(edge + re.escape(dot), lambda m: dest + ".dot", cmd)
    cmd = re.sub(edge + re.escape(rel) + r"(?![A-Za-z0-9_])", lambda m: dest, cmd)
    r = run_in(tree, cmd)
    return r.returncode == 0 and os.path.exists(dest)


INTREE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "intree.sh")


def run_in(tree, cmd):
    """Run a saved command of TREE the way the build ran it: in the folder under the
    common path of its chain if the build used one (intree.sh), else in TREE itself."""
    fixed = subprocess.run([INTREE, "--path", tree], capture_output=True, text=True).stdout.strip() if os.access(INTREE, os.X_OK) else ""
    marker = os.path.join(tree, ".kfh-intree")
    if fixed and fixed != os.path.abspath(tree) and os.path.exists(marker):
        return subprocess.run([INTREE, tree, "sh", "-c", 'cd "$0" && ' + cmd, fixed], capture_output=True)
    return subprocess.run(["sh", "-c", cmd], cwd=tree, capture_output=True)


def asm_of(tree, rel, dest):
    """Run the saved compile command of TREE/REL again with -S instead of -c; the assembly
    goes to DEST. Only the compile part of the command is run (not objtool and the like),
    and its dependency file goes to a scratch path, so nothing in the tree changes.
    Returns True if DEST was written."""
    d, b = os.path.split(rel)
    cmd = saved_cmd(tree, rel)
    if cmd is None:
        return False
    if cmd.startswith("cc_o_c() {"):
        end = cmd.find("; else cc_o_c; fi")
        if end < 0:
            return False
        cmd = cmd[: end + len("; else cc_o_c; fi")]
    else:
        m = re.search(r" -c -o " + re.escape(rel) + r" \S+", cmd)
        if not m:
            return False
        cmd = cmd[: m.end()]
    if f" -c -o {rel} " not in cmd + " ":
        return False
    cmd = cmd.replace(f" -c -o {rel} ", f" -S -o {dest} ")
    depfile = os.path.join(d, "." + b + ".d")
    cmd = cmd.replace(depfile, dest + ".d")
    r = run_in(tree, cmd)
    return r.returncode == 0 and os.path.exists(dest)


def names_prelude(depfile):
    try:
        with open(depfile, errors="replace") as f:
            return "include/linux/prelude.h" in f.read()
    except OSError:
        return None


def asm_class(rel, took):
    """("reorder" | "shuffle" | None, why not), from the assembly of both saved compile
    commands; the steps are listed at the top of this file.
    took: the object in the prelude tree took the prelude."""
    a_obj, b_obj = os.path.join(args.base, rel), os.path.join(args.pre, rel)
    ok, why = same_layout(a_obj, b_obj)
    nodebug = strlen = pad = False
    if not ok:
        # with debug info the debug sections differ in size by nature (see "nodebug");
        # a string section can differ in size where a name string has more digits; a
        # data section can differ by padding where data objects swapped places. The
        # fewest allowances that fit are taken, and each shows in the class name.
        for nodebug, strlen, pad in sorted(itertools.product((False, True), repeat=3), key=sum)[1:]:
            if same_layout(a_obj, b_obj, ignore_debug=nodebug, strings_free=strlen, pad_free=pad)[0]:
                break
        else:
            return None, "layout: " + why
    tmp = tempfile.mkdtemp(prefix="kfh-asm-")
    try:
        for tree, obj, tag in ((args.base, a_obj, "a"), (args.pre, b_obj, "b")):
            again = os.path.join(tmp, tag + ".o")
            which = "normal" if tag == "a" else "prelude"
            # Why the digest is taken first and checked again: if the re-run wrote to the
            # object in the tree after all, the two would be equal by construction.
            before = digest(obj)
            if not rerun(os.path.abspath(tree), rel, again):
                return None, f"the saved command of the {which} tree does not run again"
            if digest(obj) != before:
                return None, f"the re-run of the saved command changed the object in the {which} tree"
            if digest(again) != before:
                return None, f"the saved command of the {which} tree gives another object than the one in the tree"
        a, b = os.path.join(tmp, "a.s"), os.path.join(tmp, "b.s")
        if not (asm_of(os.path.abspath(args.base), rel, a) and asm_of(os.path.abspath(args.pre), rel, b)):
            return None, "no assembly"
        if names_prelude(a + ".d") is not False:
            return None, "the re-run in the normal tree read the prelude"
        if names_prelude(b + ".d") is not bool(took):
            return None, "the re-run in the prelude tree did not do what the build did"
        verdict, why = asm_equal(a, b, debug=not nodebug)
        strdig = False
        if verdict == "differ":
            # counter digits inside the text of a macro expansion (see asmcmp.py)
            v2, w2 = asm_equal(a, b, debug=not nodebug, strdigits=True)
            # Why not "same" here either: see below (sixth review).
            if v2 == "reorder":
                verdict, why, strdig = "reorder", w2, True
        # Why "same" is not accepted: the objects differ, so identical assembly would
        # mean that something after the compiler made the difference.
        if verdict == "reorder":
            return "reorder" + ("-str" if strdig else "") + ("-strlen" if strlen else "") + ("-pad" if pad else "") + ("-nodebug" if nodebug else ""), why
        if verdict == "shuffle":
            return verdict, why
        return None, "assembly: " + verdict + (": " + why if why else "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


PROBE = re.compile(r"([^\s`]*/prelude-ok)((?: --gcc)?) +(\S+) (\S+)((?: '[^']*')*) *`")


def cmd_info(o):
    """(is a C compile, took the prelude, its flags match the prelude's, why not taken)
    The last one, for objects whose flags match but that did not take the prelude:
    "scan" if prelude-ok turned the source or its -D macros away, "fallback" if the
    attempt with the prelude failed to compile and the normal compile was used."""
    d, b = os.path.split(o)
    try:
        with open(os.path.join(d, "." + b + ".cmd"), errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    first = text.split("\n", 1)[0]
    # a compile of a .c file: "... -c -o dir/x.o path/x.c", alone or inside the wrapper
    is_c = bool(re.search(r" -c -o \S+\.o \S+\.c(?:[;\s]|$)", first))
    took = "include/linux/prelude.h" in text
    m = PROBE.search(first)
    why = None
    if m and not took:
        macros = re.findall(r"'([^']*)'", m.group(5))
        # Why absolute: the saved command names the helper relative to the build folder.
        pre = os.path.abspath(args.pre)
        try:
            out = subprocess.run([os.path.join(pre, m.group(1))] + m.group(2).split() + [m.group(3), m.group(4)] + macros, cwd=pre, capture_output=True, text=True).stdout
            why = "fallback" if out.strip() else "scan"
        except OSError:
            why = "?"
    return is_c, took, bool(m), why


def walk(tree):
    out = set()
    for root, _, files in os.walk(tree):
        for name in files:
            if name.endswith(".o"):
                rel = os.path.relpath(os.path.join(root, name), tree)
                # Why tools/ is left out: objtool and friends are host programs, built
                # with the host compiler; the prelude never touches them.
                if not rel.startswith("tools/"):
                    out.add(rel)
    return out


in_pre, in_base = walk(args.pre), walk(args.base)
objs = sorted(in_pre | in_base)
BASE_ABS, PRE_ABS = os.path.abspath(args.base).encode(), os.path.abspath(args.pre).encode()

# Objects made at link time from the symbol names of the whole kernel (kallsyms, BTF),
# the linked kernel itself (vmlinux.o: compared by seccmp.py) and the compressed image
# (piggy.o). They differ whenever one symbol name differs in a counter digit. Exact
# names only. Objects that hold the build time (version-timestamp.o, the decompressor's
# kaslr.o) are NOT here: the chains build with a fixed time, so they must be equal.
# arch/x86/boot/header.o is: header.S includes the generated zoffset.h, which holds the
# length of the compressed kernel and addresses inside it (seen 12 Dec 2026: the two
# kernels compressed to 15,163,761 and 15,164,887 bytes, and 19 bytes of header.o, the
# sizes in its PE header, followed).
LINK_TIME = re.compile(r"^(?:\.tmp_vmlinux[0-9]*\.(?:kallsyms|btf)\.o|vmlinux\.o|arch/[a-z0-9_]+/boot/compressed/piggy\.o|arch/x86/boot/header\.o)$")
WHY = {}
EXTRA_UNDEF = {}                         # loose objects: undefined symbols only one tree has


def elf_kind(path):
    """(class and byte order, type and machine) of an ELF file, or None."""
    try:
        with open(path, "rb") as f:
            h = f.read(20)
    except OSError:
        return None
    return (h[4:6], h[16:20]) if len(h) == 20 and h[:4] == b"\x7fELF" else None


def module_code(rel):
    """Is PRE/REL compiled as part of a module (its saved command has -DMODULE)?"""
    cmd = saved_cmd(args.pre, rel)
    return cmd is not None and " -DMODULE " in cmd + " "


def loose_class(rel, a, b, info):
    """"loose" or "nodebug" (elfcmp.loose_equal), or None. Undefined symbols that only
    one of the two objects has are accepted for built-in code compiled from C only."""
    for dbg, name in ((False, "loose"), (True, "nodebug")):
        if not loose_equal(a, b, ignore_debug=dbg)[0]:
            continue
        extra = undefined_diff(a, b)
        if extra is None:
            return None
        if extra[0] or extra[1]:
            what = " ".join((["only in the normal tree: " + " ".join(extra[0][:6])] if extra[0] else []) + (["only in the prelude tree: " + " ".join(extra[1][:6])] if extra[1] else []))
            if not (info and info[0]) or module_code(rel):
                WHY[rel] = "equal outside discarded sections, but with undefined symbols that only one tree has, in module code or a linked object: " + what
                return None
            EXTRA_UNDEF[rel] = extra
        return name
    return None


def judge(rel, a, b, info):
    """The class of two objects that are not byte-identical."""
    # Why big files are not looked into: the text dump of a linked kernel (vmlinux.o is
    # 845 MB on arm64) does not fit in memory; an arm64 run was killed for exactly that.
    # They are link-time products; seccmp.py compares them section by section.
    if os.path.getsize(a) <= BIG and os.path.getsize(b) <= BIG:
        ok, why = strict_equiv(a, b)
        if ok:
            return "equiv"
        WHY[rel] = why
        if strict_equiv(a, b, strings=True)[0]:
            return "equiv-str"
        # a compiled object in which a generated name inside a merged string has another
        # NUMBER of digits: the string section has another size, the strings behind the
        # changed one stand elsewhere, and relocations that point at them have other
        # addends; everything else byte for byte (vmocmp.py, strlen=True)
        if info and info[0] and not vmocmp.compare(a, b, out=lambda *_: None, strlen=True):
            return "equiv-strlen"
        if symbol_order_only(a, b)[0]:
            return "symorder"
        if rel.endswith(".mod.o") and only_srcversion(a, b):
            return "srcversion"
        cls = loose_class(rel, a, b, info)
        if cls:
            return cls
        # Why "path": objects with debug info (x86 boot and realmode code, host tools)
        # name their build directory, so two trees can never match there, prelude or not.
        # Checked, not assumed: with the other tree's path put in, the object must be
        # the same or equiv.
        with open(a, "rb") as f:
            da = f.read()
        if BASE_ABS in da:
            if len(BASE_ABS) != len(PRE_ABS):
                WHY[rel] = "names its build directory; the two paths differ in length, so not checked"
                return "differ"
            with open(b, "rb") as f:
                db = f.read()
            # Why: the replacement below would also turn a place where the prelude tree's
            # object names the NORMAL tree into a match.
            if PRE_ABS in da or BASE_ABS in db:
                WHY[rel] = "names the build directory of the other tree"
                return "differ"
            db = db.replace(PRE_ABS, BASE_ABS)
            if da == db:
                return "path"
            with tempfile.NamedTemporaryFile(prefix="kfh-path-", suffix=".o") as t:
                t.write(db)
                t.flush()
                ok, why = strict_equiv(a, t.name)
                if ok:
                    return "path"
                # GCC's coverage record holds the time of the compile
                ca, cb = saved_cmd(args.base, rel), saved_cmd(args.pre, rel)
                if ca and cb and " -fprofile-arcs " in ca + " " and " -fprofile-arcs " in cb + " " and only_gcov_stamp(a, t.name):
                    return "gcov-stamp"
            WHY[rel] = "with the build path replaced: " + why
        else:
            # both trees built under one path: GCC's coverage record still holds the time
            ca, cb = saved_cmd(args.base, rel), saved_cmd(args.pre, rel)
            if ca and cb and " -fprofile-arcs " in ca + " " and " -fprofile-arcs " in cb + " " and only_gcov_stamp(a, b):
                return "gcov-stamp"
        if info and info[0] and not LINK_TIME.match(rel):
            cls, why = asm_class(rel, info[1])
            if cls:
                return cls
            WHY[rel] = why
    if LINK_TIME.match(rel) and not (info and info[1]):
        # Why: an empty or cut-off file under such a name is a failed link, not a
        # link-time difference.
        if elf_kind(a) is not None and elf_kind(a) == elf_kind(b):
            return "link-time"
        WHY[rel] = "a link-time object that is not an ELF file of the same kind in both trees"
    return "differ"


def work(rel):
    a, b = os.path.join(args.base, rel), os.path.join(args.pre, rel)
    info = cmd_info(b) if rel in in_pre else None
    if rel not in in_base:
        return rel, "missing-in-base", info
    if rel not in in_pre:
        return rel, "missing-in-prelude", info
    try:
        if digest(a) == digest(b):
            return rel, "same", info
        return rel, judge(rel, a, b, info), info
    except Exception as e:  # noqa: BLE001  (a crash in a check must not pass as equal)
        WHY[rel] = f"check failed: {type(e).__name__}: {e}"
        return rel, "differ", info


def work_proc(rel):
    """work() in a child process: what it wrote into WHY and EXTRA_UNDEF comes back with
    the verdict, because a child's memory is its own."""
    if os.environ.get("KFH_TEST_KILL_CHILD") == rel:
        # test-objcmp.py: a child that dies from outside must end the run with an error
        os.kill(os.getpid(), signal.SIGKILL)
    return work(rel), WHY.get(rel), EXTRA_UNDEF.get(rel)


if args.procs > 0:
    # Why "fork": the children must see this script's state as it is here (the two
    # trees' file lists, the arguments); the script has no importable form to start
    # them from. Nothing here has started a thread yet.
    # Why an executor and not multiprocessing.Pool: a child killed from outside (out of
    # memory) makes Pool.map wait forever; the executor raises BrokenProcessPool, and the
    # script ends with an error, never with a verdict (reviewer, 14 Dec 2026).
    with ProcessPoolExecutor(args.procs, mp_context=multiprocessing.get_context("fork")) as pool:
        res = []
        for r, why, extra in pool.map(work_proc, objs, chunksize=4):
            res.append(r)
            if why is not None:
                WHY[r[0]] = why
            if extra is not None:
                EXTRA_UNDEF[r[0]] = extra
else:
    with ThreadPoolExecutor(args.jobs) as pool:
        res = list(pool.map(work, objs))

# Objects that the linker made from other objects (a module's foo-mod.o, ld -r) differ
# whenever one of their parts has its functions in another order. "relinked": not compiled
# from C, differs, both trees name the same parts, every part exists in the comparison and
# is accounted for, at least one is reorder or relinked, and the two linked objects have
# the same layout. With a shuffle part among them it is "shuffle-linked": not equal.
REORDER = tuple("reorder" + a + b + p + c for a in ("", "-str") for b in ("", "-strlen") for p in ("", "-pad") for c in ("", "-nodebug"))
EQUAL = ("same", "equiv", "equiv-str", "equiv-strlen", "symorder", "loose", "nodebug", "srcversion", "relinked", "relinked-str", "relinked-strlen", "path", "gcov-stamp") + REORDER
NAMED = ("shuffle", "shuffle-linked")      # not equal, but explained and reported by name
cls = {r[0]: r[1] for r in res}


def link_cmd(tree, rel):
    """The saved command of a linked object, with the tree's own path taken out."""
    cmd = saved_cmd(tree, rel)
    # Why the boundary: "<tree>2/x.lds" for a sibling folder "TREE2" must not look
    # like a file of the tree.
    # Why a boundary in front as well: "/mnt" + TREE + "/x.lds" is a file somewhere else
    # whose path merely ends like the tree's (sixth review).
    return None if cmd is None else re.sub(r"(?<![A-Za-z0-9_.\-/])" + re.escape(os.path.abspath(tree)) + r"(?=/|\s|$)", "<tree>", cmd)


def parts_of(tree, rel):
    """The objects the saved link command of TREE/REL names, or None if one of them
    cannot be resolved."""
    d, b = os.path.split(rel)
    try:
        with open(os.path.join(tree, d, "." + b + ".cmd"), errors="replace") as f:
            first = f.readline()
    except OSError:
        return None
    words = first.split(" := ", 1)[-1].replace("@", " ").split()
    if any(w.endswith(".a") for w in words):
        return None                     # an archive among the parts: its members are not looked at
    parts = [w for w in words if w.endswith(".o") and os.path.normpath(w) != rel]
    # a long list of parts is given in a file: "@drivers/md/md-mod.mod"-style
    for w in words:
        if w.endswith(".mod"):
            try:
                with open(os.path.join(tree, w)) as f:
                    parts += f.read().split()
            except OSError:
                return None
    # in the order of the command: it is the order of the parts in the linked object
    return [os.path.normpath(x) for x in parts]


changed = True
while changed:
    changed = False
    for i, r in enumerate(res):
        if r[1] != "differ" or (r[2] and r[2][0]):
            continue
        parts = parts_of(args.pre, r[0])
        if not parts or parts != parts_of(args.base, r[0]) or any(x not in cls for x in parts):
            continue
        kinds = {cls[x] for x in parts}
        if not kinds <= set(EQUAL + NAMED) or not kinds & ({"relinked", "relinked-str", "relinked-strlen", "equiv-str", "equiv-strlen", "symorder", "shuffle", "shuffle-linked"} | set(REORDER)):
            continue
        # Why: what is not an object among the words (a linker script, --defsym, options)
        # decides the result as much as the parts do.
        if link_cmd(args.pre, r[0]) is None or link_cmd(args.pre, r[0]) != link_cmd(args.base, r[0]):
            WHY[r[0]] = "linked from accounted parts, but the two link commands differ"
            continue
        if kinds & {"equiv-str", "relinked-str", "equiv-strlen", "relinked-strlen"}:
            # A part with counter digits inside a string: the linker arranges merged
            # strings by their contents, so other strings move and relocations that
            # point at them get other addends. vmocmp.py compares the whole linked
            # object, bytes included, with exactly that allowance. Only where a part
            # has another NUMBER of digits (-strlen) may the linked object's string
            # section have another size.
            la, lb = os.path.join(args.base, r[0]), os.path.join(args.pre, r[0])
            reasons = vmocmp.compare(la, lb, out=lambda *_: None)
            new = "relinked-str"
            if reasons and kinds & {"equiv-strlen", "relinked-strlen"}:
                reasons = vmocmp.compare(la, lb, out=lambda *_: None, strlen=True)
                new = "relinked-strlen"
            if not reasons:
                res[i] = (r[0], new, r[2])
                cls[r[0]] = new
                changed = True
                continue
            WHY[r[0]] = "linked from parts with digits in a string, but vmocmp says: " + reasons[0]
            if not kinds & ({"relinked", "symorder", "shuffle", "shuffle-linked"} | set(REORDER)):
                continue
        ok, why = same_layout(os.path.join(args.base, r[0]), os.path.join(args.pre, r[0]), ignore_debug=any(k.endswith("nodebug") for k in kinds),
                              strings_free=any("strlen" in k for k in kinds), pad_free=any("-pad" in k for k in kinds))
        if not ok:
            WHY[r[0]] = "linked from accounted parts, but the layout differs: " + why
            continue
        new = "shuffle-linked" if kinds & set(NAMED) else "relinked"
        res[i] = (r[0], new, r[2])
        cls[r[0]] = new
        changed = True
c_objs = [r for r in res if r[2] and r[2][0]]
took = [r for r in c_objs if r[2][1]]
matched = [r for r in c_objs if r[2][2]]
print(f"{len(res)} object files; {len(c_objs)} compiled from C; {len(took)} took the prelude ({len(took) / max(len(c_objs), 1):.1%}); "
      f"{len(matched)} had flags that match the prelude's: of those, prelude-ok turned away {sum(1 for r in matched if r[2][3] == 'scan')} "
      f"and {sum(1 for r in matched if r[2][3] == 'fallback')} fell back to the normal compile after a failed attempt"
      + (f" ({sum(1 for r in matched if r[2][3] == '?')} could not be asked)" if any(r[2][3] == '?' for r in matched) else ""))
for r in [r for r in matched if r[2][3] == "fallback"][: args.list]:
    print("    fell back:", r[0])
for label, rows in (("took the prelude", took), ("C, did not take it", [r for r in c_objs if not r[2][1]]), ("not compiled from C", [r for r in res if not (r[2] and r[2][0])])):
    print(f"  {label}: {dict(collections.Counter(r[1] for r in rows))}")
for r in [r for r in res if r[1] in ("relinked", "relinked-str", "relinked-strlen", "loose", "symorder", "gcov-stamp", "equiv-str", "equiv-strlen") + REORDER + NAMED][: args.list]:
    print(f"    {r[1]}:", r[0], "(took the prelude)" if r[2] and r[2][1] else "")
bad = [r for r in res if r[1] not in EQUAL + NAMED + ("link-time",)]
for r in bad[: args.list]:
    print("   ", r[1], r[0], "(took the prelude)" if r[2] and r[2][1] else "", "|", WHY.get(r[0], ""))
named = [r for r in res if r[1] in NAMED]
if EXTRA_UNDEF:
    names = collections.Counter(n for a, b in EXTRA_UNDEF.values() for n in a + b)
    print(f"  loose/nodebug objects (built-in code) with undefined symbols that only one tree has: {len(EXTRA_UNDEF)}; the symbols: "
          + " ".join(f"{n} x{c}" for n, c in names.most_common(12)))
if args.classes:
    for r in res:
        print("class", r[0], r[1])
print(f"objcmp: {len(bad)} unexplained, {len(named)} not equal but named ({len(res)} objects, {len(c_objs)} compiled from C, {len(took)} took the prelude)")
none_took = not took and not args.none_took_ok
if not res or not c_objs or none_took:
    print("objcmp: nothing to compare" + (" (no object took the prelude)" if c_objs and none_took else ""))
sys.exit(1 if bad or named or not res or not c_objs or none_took else 0)
