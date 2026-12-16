#!/usr/bin/env python3
"""pchcli.py --logdir DIR --out OUT.jsonl --prelude H1,H2,... [--sample N] [--clang]

Stage 2 test of the precompiled prelude with the REAL command line: the recorded compile
is run unchanged (per-file -D flags and the three forced -include headers stay where
Kbuild put them) and the only difference is one added option that loads the prelude:

  Clang:  -include-pch FILE.pch
  GCC:    -include DIR/prelude.h   (placed first; GCC then picks up DIR/prelude.h.gch)

This is what a Kbuild integration would do, so it answers: is the prelude accepted with
the per-file macros on the command line; is the object byte-identical to the normal
compile; does the compile fail or warn; what does the dependency file list.

One precompiled prelude is built per flag set (per-file -D, -I, -W ignored) with exactly
the recorded flags of the first file of that set.

Per file, back to back in one worker (order alternates): base, pch. With --text also
txt: the prelude force-included as plain text (separates "the prelude changes meaning"
from "precompiling changes the output").
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from replay import load_cmds, run_timed  # noqa: E402
from elfcmp import strict_equiv  # noqa: E402

PERFILE = re.compile(r"^-D(KBUILD_BASENAME|KBUILD_MODNAME|__KBUILD_MODNAME|KBUILD_MODFILE)=", re.S)
DIRECTIVE = re.compile(r"^[ \t]*#[ \t]*(include|define|undef)[ \t]+([^\s(]+)", re.M)
COMMENT = re.compile(r"/\*.*?\*/", re.S)


FMT = {"pr_fmt", "dev_fmt"}


def strip_out(argv):
    """argv without the compiler, -o X, the dependency option, -c and the source."""
    res, skip = [], False
    for a in argv[1:-1]:
        if skip:
            skip = False
            continue
        if a == "-o":
            skip = True
            continue
        if a.startswith("-Wp,-MMD,") or a == "-c":
            continue
        res.append(a)
    return res


def pch_flags(argv):
    return [a for a in strip_out(argv) if not PERFILE.match(a)]


def drop_forced(flags):
    """flags without every '-include X' pair."""
    out, skip = [], False
    for a in flags:
        if skip:
            skip = False
            continue
        if a == "-include":
            skip = True
            continue
        out.append(a)
    return out


def names_header(argv):
    """The four per-file -D names as #define lines (GCC shape: they must come after the
    precompiled file, and -D cannot)."""
    lines = []
    for a in argv:
        if PERFILE.match(a):
            name, _, val = a[2:].partition("=")
            lines.append(f"#define {name} {val}\n")
    return "".join(lines)


NAMES4 = ("KBUILD_MODFILE", "KBUILD_BASENAME", "KBUILD_MODNAME", "__KBUILD_MODNAME")


def alias_defs():
    return [f"-D{n}=__kbuild_v_{n}" for n in NAMES4]


def alias_values(argv):
    return ["-D__kbuild_v_" + a[2:] for a in argv if PERFILE.match(a)]


def flag_key(argv):
    out, skip = [], False
    for x in pch_flags(argv):
        if skip:
            skip = False
            continue
        if x in ("-I", "-isystem", "-iquote"):
            skip = True
            continue
        if x.startswith("-I") or (x.startswith("-W") and not x.startswith(("-Wa,", "-Wl,", "-Wp,"))):
            continue
        out.append(x)
    return tuple(out)


COMMON_INCLUDES = ("/include/linux/compiler-version.h", "/include/linux/kconfig.h", "/include/linux/compiler_types.h")


def kbuild_key(argv, exact=False):
    """The flag set Kbuild's prelude rule compares (scripts/Makefile.lib, prelude-key):
    everything except include paths, warning options and the per-file names.
    exact: like the build, only the three forced headers every object gets are left out;
    any other '-include X' (a directory's or a file's own) stays in the set as two words,
    so such an object never matches. An include path in two words ("-I dir") is left out
    like "-Idir": the build joins the two before it filters (D36)."""
    out, skip = set(), False
    flags = pch_flags(argv)
    for j, x in enumerate(flags):
        if skip:
            skip = False
            continue
        if x == "-include" and exact and j + 1 < len(flags) and not flags[j + 1].endswith(COMMON_INCLUDES):
            out.add(x)
            continue
        if x in ("-I", "-isystem", "-iquote", "-include"):
            skip = True
            continue
        if x.startswith("-I") or (x.startswith("-W") and not x.startswith(("-Wa,", "-Wl,", "-Wp,"))):
            continue
        out.add(x)
    return frozenset(out)


IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def ids_of(depfile):
    """Every identifier in the text of the files a precompile read."""
    with open(depfile) as f:
        names = f.read().replace("\\\n", " ").split(":", 1)[1].split()
    ids = set()
    for h in names:
        try:
            with open(h, errors="replace") as f:
                ids.update(IDENT.findall(f.read()))
        except OSError:
            pass
    return ids


def scan_source(path):
    """Macros a file defines or undefines before its first and before its last #include.
    Text scan of the top-level file only (comments removed, conditionals not evaluated)."""
    try:
        with open(path, errors="replace") as f:
            body = COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), f.read())
    except OSError:
        return None
    seq = [(m.group(1), m.group(2)) for m in DIRECTIVE.finditer(body)]
    inc = [i for i, (k, _) in enumerate(seq) if k == "include"]
    if not inc:
        return {"first": [], "last": [], "includes": 0}
    first = [n for k, n in seq[: inc[0]] if k != "include"]
    last = [n for k, n in seq[: inc[-1]] if k != "include"]
    return {"first": first, "last": last, "includes": len(inc)}


def read_deps(path, cwd):
    """Why joined with cwd: Clang lists the headers that came in through the precompiled
    file with absolute paths, the normal compile lists object-tree headers relatively."""
    try:
        with open(path) as f:
            text = f.read().replace("\\\n", " ")
    except OSError:
        return None
    return set(os.path.normpath(os.path.join(cwd, p)) for p in text.split(":", 1)[-1].split())


# Why the dot as well: GCC numbers its own static objects from a counter that every
# declaration advances (CSWTCH.714 for a switch table), so with the prelude in front the
# number is higher, exactly like __COUNTER__ in __UNIQUE_ID_x_337.
NAME_NUM = re.compile(r"[_.]\d+")


def norm_sha(path, objdump):
    """Hash of everything in the object except the counter-derived digits in symbol names.
    Why: __COUNTER__ is higher after the prelude whenever the file did not itself include
    every prelude header, so names like __UNIQUE_ID_x_463 become __UNIQUE_ID_x_538. All
    section contents (code, data, strings), every relocation and the symbol table must
    still match exactly; only "_<digits>" and ".<digits>" inside symbol names are ignored."""
    try:
        p = subprocess.run([objdump, "-s", "-r", "-t", path], capture_output=True)
    except OSError:
        return None
    if p.returncode:
        return None
    out, skip = [], False
    for line in p.stdout.decode("utf-8", "replace").split("\n")[2:]:
        if line.startswith("Contents of section "):
            skip = line.startswith(("Contents of section .strtab", "Contents of section .symtab"))
        elif line.startswith(("SYMBOL TABLE", "RELOCATION RECORDS")):
            skip = False
        if skip:
            continue
        if line[:1] in "0123456789abcdef" and not line.startswith(" "):
            head, _, name = line.rpartition(" ")
            if "\t" in name:
                head2, _, name = line.rpartition("\t")
                head = head2
            line = head + " " + NAME_NUM.sub(lambda m: m.group(0)[0] + "#", name)
        out.append(line)
    return hashlib.sha256("\n".join(out).encode()).hexdigest()[:16]


RENAME = re.compile(r"^-D(KBUILD_BASENAME|KBUILD_MODNAME|__KBUILD_MODNAME|KBUILD_MODFILE)=", re.S)
REGS_MSG = "used for multiple global register variables"


class HelperError(Exception):
    pass


def run_ok(cmd, cwd, what, env=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env)
    if p.returncode:
        raise HelperError(f"{what}: rc={p.returncode}: {p.stderr.decode('utf-8', 'replace')[-800:]}")
    return p


def helper_setup(helper, sd, cc, cwd, pf, ref_flags, gcc):
    """Make, next to the precompiled prelude SD/prelude.{pch,h.gch}, the files the kernel
    build makes there (top-level Kbuild, cmd_cc_pch), with the kernel's own helper:
    prelude.ids, prelude.undef-<macro>.h and, for GCC, prelude.post.h (and a copy without
    the register lines for the plain-text variant, txt/prelude.post.h).
    pf: the flags the prelude was precompiled with. ref_flags: the reference object's flags
    with the forced includes still in (the build's c_flags), for the GCC load test.
    Raises HelperError where the build would stop."""
    with open(sd + "/prelude.d") as f:
        hdrs = f.read().replace("\\\n", " ").split(":", 1)[1].split()
    p = run_ok([helper, "--ids"] + hdrs, cwd, "prelude-ok --ids")
    ids = sorted(set(p.stdout.split(b"\n")) - {b""})
    if not ids:
        raise HelperError("empty name list")
    with open(sd + "/prelude.ids", "wb") as f:
        f.write(b"\n".join(ids) + b"\n")
    info = {"ids": len(ids), "headers": len(hdrs), "undef": []}
    for m in sorted(FMT):
        # Why: only if no code in the prelude's headers expands the macro may a file's own
        # definition replace the default (the build's prelude-undef).
        r = subprocess.run([cc] + pf + ["-fsyntax-only", f"-D{m}(fmt)=__prelude_must_not_use_{m}(fmt)", "-x", "c-header", sd + "/prelude.h"],
                           cwd=cwd, capture_output=True)
        if r.returncode == 0:
            with open(f"{sd}/prelude.undef-{m}.h", "w") as f:
                f.write(f"#undef {m}\n")
            info["undef"].append(m)
    if gcc:
        env = dict(os.environ, LC_ALL="C")
        run_ok([cc] + pf + ["-E", "-x", "c", "-o", sd + "/post.i", sd + "/prelude.h"], cwd, "preprocess the prelude")
        regs = run_ok([helper, "--regs", sd + "/post.i"], cwd, "prelude-ok --regs").stdout.decode()
        want = sum(1 for line in regs.split("\n") if line.strip())
        with open(sd + "/post.regs", "w") as f:
            f.write(regs)
        with open(sd + "/post.i") as f, open(sd + "/chk.i", "w") as g:
            g.write(f.read() + regs)
        r = run_ok([cc] + pf + ["-Wno-error", "-fsyntax-only", sd + "/chk.i"], cwd, "register lines as text", env)
        got = r.stderr.decode("utf-8", "replace").count(REGS_MSG)
        if got != want:
            raise HelperError(f"{want} global register variable(s) found, the compiler confirms {got}")
        open(sd + "/e.c", "w").close()
        r = run_ok([cc, "-include", sd + "/prelude.h"] + ref_flags + ["-include", sd + "/post.regs", "-H", "-Winvalid-pch", "-Wno-error", "-fsyntax-only", sd + "/e.c"],
                   cwd, "register lines after the precompiled header", env)
        err = r.stderr.decode("utf-8", "replace")
        if not re.search(r"^! .*\.gch$", err, re.M):
            raise HelperError("the compiler does not load the precompiled prelude")
        got = err.count(REGS_MSG)
        if got not in (0, want):
            raise HelperError(f"after the precompiled header the compiler knows {got} of {want} global register variable(s)")
        names = "".join(f"#ifdef __prelude_{n}\n#define {n} __prelude_{n}\n#endif\n" for n in ("KBUILD_BASENAME", "KBUILD_MODNAME", "__KBUILD_MODNAME", "KBUILD_MODFILE"))
        with open(sd + "/prelude.post.h", "w") as f:
            f.write((regs if got == 0 else "") + names)
        os.makedirs(sd + "/txt", exist_ok=True)
        with open(sd + "/txt/prelude.post.h", "w") as f:
            f.write(names)
        info["regs"] = want
        info["regs_needed"] = got == 0
        for n in ("post.i", "chk.i", "e.c"):
            os.remove(f"{sd}/{n}")
    return info


def sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16], os.path.getsize(path)
    except OSError:
        return None, 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prelude", required=True)
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--clang", action="store_true")
    ap.add_argument("--text", action="store_true", help="also time the prelude as plain text")
    ap.add_argument("--only", help="substring: only outputs containing it")
    ap.add_argument("--only-file", help="file with one output path per line: only those")
    ap.add_argument("--keep", help="directory to keep the precompiled preludes in")
    ap.add_argument("--extra", default="", help="extra options added to the pch variant, space separated")
    ap.add_argument("--tail", default="", help="text appended to the prelude header (use \\n)")
    ap.add_argument("--keep-objs", help="directory to copy each file's base.o and pch.o into (for looking at differences)")
    ap.add_argument("--kbuild-rule", action="store_true", help="act like the Kbuild integration: one prelude for built-in objects and one for module objects, built with the most common flag set of each; a file takes it only if Kbuild's rule lets it")
    ap.add_argument("--fmt-undef", action="store_true", help="files that define pr_fmt or dev_fmt before their last #include get a second forced header after the prelude that #undefs both")
    ap.add_argument("--only-fmt", action="store_true", help="only such files")
    ap.add_argument("--gcc-shape", action="store_true", help="GCC: the shape a Kbuild integration needs. The precompiled file holds kconfig.h, compiler_types.h and the prelude and is the FIRST forced include; the four per-file -D names are taken off the command line and given in a second forced header after the others. With --text the txt variant is the same command without a .gch file next to the header")
    ap.add_argument("--names", choices=("header", "alias", "indirect"), default="header", help="GCC shape, how the per-file names reach the file: 'header' = a second forced header with four #define lines; 'indirect' = each object gets -D__prelude_KBUILD_MODNAME=<its value> (a name the precompiled file never mentions) and one SHARED forced header after the prelude says '#define KBUILD_MODNAME __prelude_KBUILD_MODNAME'; 'alias' = the precompiled file is made with -DKBUILD_MODNAME=__kbuild_v_KBUILD_MODNAME (and so on) and each object adds -D__kbuild_v_KBUILD_MODNAME=<its value>")
    ap.add_argument("--helper", help="path of the kernel's scripts/basic/prelude-ok, built for this machine. With --kbuild-rule the tool then does what the build does instead of its own simpler copy: the name list, the pr_fmt/dev_fmt helpers and (GCC) post.h are made with it, it says yes or no for each source file, its options are used, and the attempt gets the build's flags. --extra, --fmt-undef, --names and --attempt-flags are then unused")
    ap.add_argument("--src-map", help="OLD=NEW: replace OLD by NEW in every recorded argument (to run recorded commands against another source tree)")
    ap.add_argument("--ref-add", default="", help="with --kbuild-rule: options added to the flags the prelude is built with (space separated), as if the build had a second prelude for objects with exactly these extra options (\"-DDEBUG\"). Objects without them are then turned away, so use it with --only-file")
    ap.add_argument("--decide-only", action="store_true", help="with --helper: compile nothing but the prelude; record for each file whether the rule lets it take the prelude")
    ap.add_argument("--attempt-flags", default="-Winvalid-pch -Werror=invalid-pch", help="GCC shape: options added to the pch variant")
    # Why an environment variable too: classify.py, est_differ.py and est-classify.sh run
    # this tool for a list of files and must pass on a changed rule (--ref-add=-DDEBUG).
    args = ap.parse_args(sys.argv[1:] + os.environ.get("KFH_PCHCLI_ARGS", "").split())
    prelude = args.prelude.split(",")
    if args.helper and not args.kbuild_rule:
        ap.error("--helper needs --kbuild-rule")
    if args.helper:
        args.helper = os.path.abspath(args.helper)
        args.gcc_shape = not args.clang
    entries = load_cmds(args.logdir)
    if args.src_map:
        old, new = args.src_map.split("=", 1)
        for e in entries:
            e["argv"] = [a.replace(old, new) for a in e["argv"]]
            e["src"] = e["src"].replace(old, new)
    ref = {}
    if args.kbuild_rule:
        import collections
        for mod in (False, True):
            grp = [e for e in entries if ("-DMODULE" in e["argv"]) == mod]
            if grp:
                key, n = collections.Counter(kbuild_key(e["argv"], bool(args.helper)) for e in grp).most_common(1)[0]
                first = next(e for e in grp if kbuild_key(e["argv"], bool(args.helper)) == key)
                if args.ref_add:
                    # a copy: the reference entry is also one of the files to compile
                    first = dict(first, argv=first["argv"][:-1] + args.ref_add.split() + first["argv"][-1:])
                    key = kbuild_key(first["argv"], bool(args.helper))
                ref[mod] = {"key": key, "entry": first, "n": n, "of": len(grp), "ids": None, "lock": threading.Lock()}
                print(f"kbuild rule: {'module' if mod else 'built-in'} objects: {len(grp)}; most common flag set covers {n} ({n / len(grp):.1%})")
    if args.only:
        entries = [e for e in entries if args.only in e["out"]]
    if args.only_file:
        with open(args.only_file) as f:
            wanted = {line.strip() for line in f if line.strip()}
        entries = [e for e in entries if e["out"] in wanted]
    if args.sample and args.sample < len(entries):
        entries = random.Random(args.seed).sample(entries, args.sample)
    if args.only_fmt:
        entries = [e for e in entries if set((scan_source(os.path.normpath(os.path.join(e["cwd"], e["src"]))) or {}).get("last", [])) & FMT]
    done = set()
    if os.path.exists(args.out):
        done = {json.loads(line)["out"] for line in open(args.out)}
    entries = [e for e in entries if e["out"] not in done]
    tmpdir = os.path.abspath(tempfile.mkdtemp(prefix="kfh-pchcli-", dir=os.environ.get("KFH_TMP")))
    keep = os.path.abspath(args.keep) if args.keep else os.path.join(tmpdir, "shared")
    os.makedirs(keep, exist_ok=True)
    text = "".join(f"#include <{h}>\n" for h in prelude) + args.tail.replace("\\n", "\n")
    shared, shared_lock, lock = {}, threading.Lock(), threading.Lock()
    # Why an #undef is enough: both macros are only expanded where a print macro is used,
    # so a file that defines them later behaves as if it had defined them first. One
    # header per macro: undefining the one a file does NOT define would remove the default.
    undef_h = {m: os.path.join(keep, f"prelude-undef-{m}.h") for m in FMT}
    for m, path in undef_h.items():
        with open(path, "w") as f:
            f.write(f"#undef {m}\n")
    objdump = os.path.join(os.path.dirname(entries[0]["argv"][0]), "llvm-objdump") if args.clang and entries else "objdump"

    def get_pch(e):
        key = flag_key(e["argv"])
        if args.kbuild_rule:
            r = ref[("-DMODULE" in e["argv"])]
            key, e = ("ref", "-DMODULE" in e["argv"]), r["entry"]
        with shared_lock:
            slot = shared.setdefault(key, [threading.Lock(), None, len(shared)])
        with slot[0]:
            first = slot[1] is None
            if first:
                sd = os.path.join(keep, "set-%d" % slot[2])
                os.makedirs(sd, exist_ok=True)
                pf = pch_flags(e["argv"])
                mytext = text
                if args.gcc_shape:
                    # Why: GCC takes a precompiled header only as the first thing it reads,
                    # so kconfig.h and compiler_types.h move inside it. compiler-version.h
                    # stays outside: it refuses to be included twice.
                    forced = [pf[j + 1] for j, a in enumerate(pf) if a == "-include"]
                    inside = [h for h in forced if not h.endswith("compiler-version.h")]
                    mytext = "".join(f'#include "{h}"\n' for h in inside) + text
                    pf = drop_forced(pf)
                    if args.names == "alias":
                        pf = pf + alias_defs()
                    os.makedirs(sd + "/txt", exist_ok=True)
                    with open(sd + "/txt/prelude.h", "w") as f:
                        f.write(mytext)
                with open(sd + "/prelude.h", "w") as f:
                    f.write(mytext)
                sp = sd + ("/prelude.pch" if args.clang else "/prelude.h.gch")
                cmd = [e["argv"][0]] + pf + ["-Wp,-MMD," + sd + "/prelude.d", "-x", "c-header", sd + "/prelude.h", "-o", sp]
                r = run_timed(cmd, e["cwd"], keep_err=True)
                r["pch_bytes"] = os.path.getsize(sp) if os.path.exists(sp) else 0
                r["err"] = r["err"][-600:]
                if args.helper and r["rc"] == 0:
                    r["helper"] = helper_setup(args.helper, sd, e["argv"][0], e["cwd"], pf, pch_flags(e["argv"]), not args.clang)
                    print(f"helper setup, set {slot[2]}: {r['helper']}", flush=True)
                with open(sd + "/cmd.json", "w") as f:
                    json.dump({"cwd": e["cwd"], "argv": cmd, "for": e["out"]}, f)
                slot[1] = (sd, sp, r)
            sd, sp, r = slot[1]
        r = dict(r)
        r["first"] = first
        r["set"] = slot[2]
        return sd, sp, r

    def work(item):
        i, e = item
        d = os.path.join(tmpdir, hashlib.sha1(e["out"].encode()).hexdigest()[:16])
        os.makedirs(d)
        argv = e["argv"]
        cc, src = argv[0], argv[-1]
        body = strip_out(argv)
        sd, sp, create = get_pch(e)
        rec = {"out": e["out"], "create": create, "scan": scan_source(os.path.normpath(os.path.join(e["cwd"], src)))}
        why = hopts = None
        if args.kbuild_rule and create["rc"] == 0:
            r = ref[("-DMODULE" in argv)]
            with r["lock"]:
                if r["ids"] is None:
                    r["ids"] = ids_of(sd + "/prelude.d")
            mine = kbuild_key(argv, bool(args.helper))
            extra, missing = mine - r["key"], r["key"] - mine
            names = {x[2:].split("=", 1)[0] for x in extra if x.startswith("-D")}
            early = set((rec["scan"] or {}).get("last", []))
            if missing:
                why = "flags: lacks " + " ".join(sorted(missing)[:3])
            elif any(not x.startswith("-D") for x in extra):
                why = "flags: extra " + " ".join(sorted(x for x in extra if not x.startswith("-D"))[:3])
            elif names & r["ids"]:
                why = "-D of a name in the prelude: " + " ".join(sorted(names & r["ids"])[:3])
            elif args.helper:
                pass
            elif rec["scan"] is None:
                why = "source unreadable"
            elif (early - (FMT if args.fmt_undef else set())) & r["ids"]:
                why = "source sets: " + " ".join(sorted(early & r["ids"])[:3])
            if args.helper and not why:
                # Why the same arguments as scripts/Makefile.lib: the answer has to be the
                # build's answer. -v only adds the reason on stderr.
                hp = subprocess.run([args.helper, "-v"] + ([] if args.clang else ["--gcc"]) + [sd + "/prelude", src] + sorted(names),
                                    cwd=e["cwd"], capture_output=True)
                hopts = hp.stdout.decode().split()
                if hp.returncode or not hopts:
                    hopts = None
                    msg = hp.stderr.decode("utf-8", "replace").strip().split("\n")[-1]
                    why = "helper: " + (msg.replace("prelude-ok: ", "") or "no")
            rec["inelig"] = why
        if args.clang:
            use = ["-include-pch", sp]
        else:
            use = ["-Winvalid-pch", "-include", sd + "/prelude.h"]
        extra = args.extra.split()
        if args.fmt_undef and rec["scan"] and set(rec["scan"]["last"]) & FMT:
            for m in sorted(set(rec["scan"]["last"]) & FMT):
                extra += ["-include", undef_h[m]]
            rec["fmt_undef"] = True

        def cmd(name, pre, after=()):
            b = list(body)
            if after:
                # Why after the last forced include: the prelude needs kconfig.h and
                # compiler_types.h first, exactly as when it is precompiled.
                at = max(j for j, a in enumerate(b) if a == "-include") + 2
                b[at:at] = list(after)
            return [cc] + pre + b + extra * (name != "base") + ["-Wp,-MMD," + f"{d}/{name}.d", "-c", "-o", f"{d}/{name}.o", src]

        cmds = {"base": cmd("base", []), "pch": cmd("pch", use)}
        if args.gcc_shape:
            with open(d + "/names.h", "w") as f:
                f.write(names_header(argv))

            def gcmd(name, hdr, pre, more):
                b = [a for a in body if not PERFILE.match(a)]
                if args.names == "alias":
                    b += alias_defs() + alias_values(argv)
                elif args.names == "indirect":
                    mine = [a[2:].split("=", 1)[0] for a in argv if PERFILE.match(a)]
                    ind = d + "/names-indirect.h"
                    with open(ind, "w") as f:
                        f.write("".join(f"#define {n} __prelude_{n}\n" for n in mine))
                    b += ["-D__prelude_" + a[2:] for a in argv if PERFILE.match(a)]
                    at = max(j for j, a in enumerate(b) if a == "-include") + 2
                    b[at:at] = ["-include", ind]
                else:
                    at = max(j for j, a in enumerate(b) if a == "-include") + 2
                    b[at:at] = ["-include", d + "/names.h"]
                return [cc] + pre + ["-include", hdr] + b + more + ["-Wp,-MMD," + f"{d}/{name}.d", "-c", "-o", f"{d}/{name}.o", src]

            cmds["pch"] = gcmd("pch", sd + "/prelude.h", args.attempt_flags.split(), extra)
        if hopts:
            rec["fmt_undef"] = any(".undef-" in o for o in hopts)
            dep = lambda name: ["-Wp,-MMD," + f"{d}/{name}.d", "-c", "-o", f"{d}/{name}.o", src]
            if args.clang:
                # scripts/Makefile.lib: $(CC) $(c_flags) <prelude-ok's options> -Werror=macro-redefined
                cmds["pch"] = [cc] + body + hopts + ["-Werror=macro-redefined"] + dep("pch")
            else:
                # $(CC) -include <prelude>.h <c_flags, per-file names renamed> <options> -Werror -Winvalid-pch -Wfatal-errors
                ren = [RENAME.sub(lambda m: "-D__prelude_" + m.group(1) + "=", a) for a in body]
                cmds["pch"] = [cc, "-include", sd + "/prelude.h"] + ren + hopts + ["-Werror", "-Winvalid-pch", "-Wfatal-errors"] + dep("pch")
        if why:
            # Not eligible: Kbuild would compile it the normal way. Only the base is run.
            cmds = {"base": cmds["base"]}
        if args.text and not why:
            with open(d + "/prelude_txt.h", "w") as f:
                f.write(text)
            cmds["txt"] = cmd("txt", [], ["-include", d + "/prelude_txt.h"])
            if args.gcc_shape:
                cmds["txt"] = gcmd("txt", sd + "/txt/prelude.h", [], [])
            if hopts and args.clang:
                rest = [o for j, o in enumerate(hopts) if o != "-include-pch" and (j == 0 or hopts[j - 1] != "-include-pch")]
                cmds["txt"] = [cc] + body + ["-include", d + "/prelude_txt.h"] + rest + ["-Werror=macro-redefined"] + dep("txt")
            elif hopts:
                rest = [o.replace(sd + "/prelude.post.h", sd + "/txt/prelude.post.h") for o in hopts]
                cmds["txt"] = [cc, "-include", sd + "/txt/prelude.h"] + ren + rest + ["-Werror", "-Wfatal-errors"] + dep("txt")
        if args.decide_only:
            shutil.rmtree(d, ignore_errors=True)
            return rec
        names = list(cmds)
        if os.environ.get("KFH_KEEP_WORK"):
            # Why: to re-run one variant by hand with extra options (compiler dumps).
            with open(d + "/cmds.json", "w") as f:
                json.dump({"cwd": e["cwd"], "cmds": cmds}, f)
        k = i % len(names)
        for name in names[k:] + names[:k]:
            r = run_timed(cmds[name], e["cwd"], keep_err=True)
            r["refused"] = "invalid-pch" in r["err"] or "not used because" in r["err"]
            r["noise"] = bool(r["err"].strip())
            r["err"] = r["err"][-1500:]
            r["sha"], r["bytes"] = sha(f"{d}/{name}.o")
            r["nsha"] = norm_sha(f"{d}/{name}.o", objdump) if r["rc"] == 0 else None
            deps = read_deps(f"{d}/{name}.d", e["cwd"])
            r["deps"] = sorted(deps) if (deps is not None and name != "base") else None
            r["ndeps"] = len(deps) if deps is not None else -1
            if name == "base":
                base_deps = deps
            rec[name] = r
        for name in names[1:]:
            # Why next to nsha: nsha masks counter digits in every symbol name of a text
            # dump; strict_equiv only lets LOCAL symbol names differ and compares the
            # rest of the two files byte by byte (the stricter, final definition).
            if rec[name]["rc"] == 0 and rec["base"]["rc"] == 0 and rec[name]["sha"] != rec["base"]["sha"]:
                ok, why = strict_equiv(f"{d}/base.o", f"{d}/{name}.o")
                rec[name]["strict"] = ok
                if not ok:
                    rec[name]["strict_why"] = why[:120]
        for name in names[1:]:
            got = set(rec[name]["deps"] or [])
            rec[name]["deps_missing"] = sorted((base_deps or set()) - got)[:20]
            rec[name]["deps_extra"] = len(got - (base_deps or set()))
            rec[name]["deps_has_pch"] = any(p.endswith((".pch", ".gch")) for p in got)
            del rec[name]["deps"]
        if args.keep_objs:
            dest = os.path.join(os.path.abspath(args.keep_objs), e["out"].replace("/", "__"))
            os.makedirs(dest, exist_ok=True)
            for name in names:
                if os.path.exists(f"{d}/{name}.o"):
                    shutil.copy(f"{d}/{name}.o", f"{dest}/{name}.o")
        if not os.environ.get("KFH_KEEP_WORK"):
            shutil.rmtree(d, ignore_errors=True)
        return rec

    t0 = time.monotonic()
    try:
        with open(args.out, "a") as f, ThreadPoolExecutor(args.jobs) as pool:
            for rec in pool.map(work, enumerate(entries)):
                with lock:
                    f.write(json.dumps(rec) + "\n")
                    f.flush()
    finally:
        if not args.keep:
            shutil.rmtree(tmpdir, ignore_errors=True)
        else:
            for name in os.listdir(tmpdir):
                if name != "shared" and not os.environ.get("KFH_KEEP_WORK"):
                    shutil.rmtree(os.path.join(tmpdir, name), ignore_errors=True)
    print(f"pchcli: {len(entries)} files in {time.monotonic() - t0:.0f}s -> {args.out}")


if __name__ == "__main__":
    main()
