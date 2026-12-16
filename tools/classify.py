#!/usr/bin/env python3
"""classify.py --logdir DIR --prelude H1,H2,... [--extra OPTS] OUT.o...

For objects that differ between the normal compile and the GCC prelude compile (from a
pchcli.py --gcc-shape run): compile each three ways again (normal, prelude as plain
text, prelude precompiled), to an object and to assembly, and say for every pair whether
the objects are equal and whether the assembly holds the same functions in another order
(asmcmp.py). Tells "the precompiling changed something" from "the order of declarations
changed something" from "only the order of functions changed".
"""
import argparse
import glob
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from asmcmp import asm_equal  # noqa: E402
from elfcmp import loose_equal, same_layout, undefined_diff  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--logdir", required=True)
ap.add_argument("--prelude", required=True)
ap.add_argument("--extra", default="")
ap.add_argument("--names", default="header")
ap.add_argument("--helper", help="as pchcli.py --helper (with --kbuild-rule): the build's own rule and shape")
ap.add_argument("--src-map", help="as pchcli.py --src-map")
ap.add_argument("objs", nargs="+")
args = ap.parse_args()

for obj in args.objs:
    work = tempfile.mkdtemp(prefix="kfh-classify-", dir=os.environ.get("KFH_TMP"))
    try:
        env = dict(os.environ, KFH_TMP=work, KFH_KEEP_WORK="1")
        # Why a list file and not --only: --only matches a part of the name, and
        # "kernel/jump_label.o" is also a part of "arch/x86/kernel/jump_label.o" (on
        # 12 Dec 2026 the wrong one of the two was judged that way).
        with open(work + "/only", "w") as f:
            f.write(obj + "\n")
        cmd = [sys.executable, os.path.join(here, "pchcli.py"), "--logdir", args.logdir, "--out", work + "/r.jsonl",
               "--prelude", args.prelude, "--text", "--only-file", work + "/only", "--jobs", "1", "--keep", work + "/keep",
               "--keep-objs", work + "/objs"]
        if args.helper:
            cmd += ["--kbuild-rule", "--helper", args.helper]
        else:
            cmd += ["--gcc-shape", "--names", args.names]
        if args.src_map:
            cmd += ["--src-map", args.src_map]
        if args.extra:
            cmd += ["--extra", args.extra]
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, check=True)
        recs = [json.loads(l) for l in open(work + "/r.jsonl")]
        recs = [r for r in recs if r["out"] == obj]
        if len(recs) != 1:
            print(f"{obj}: no recorded compile with exactly this name", flush=True)
            continue
        rec = recs[0]
        if rec.get("inelig"):
            print(f"{obj}: the rule turns it away ({rec['inelig']})", flush=True)
            continue
        wd = next(d for d in glob.glob(work + "/kfh-pchcli-*/*/") if os.path.exists(d + "cmds.json"))
        j = json.load(open(wd + "cmds.json"))
        asm = {}
        for v, c in j["cmds"].items():
            c = [a for a in c if not a.startswith("-Wp,-MMD")]
            c[c.index("-o") + 1] = f"{wd}{v}.s"
            c[c.index("-c")] = "-S"
            r = subprocess.run(c, cwd=j["cwd"], capture_output=True, text=True)
            asm[v] = f"{wd}{v}.s" if r.returncode == 0 else None
            if asm[v] and os.environ.get("KFH_ASM_KEEP"):
                # to look at a verdict by hand afterwards
                os.makedirs(os.environ["KFH_ASM_KEEP"], exist_ok=True)
                dst = os.path.join(os.environ["KFH_ASM_KEEP"], obj.replace("/", "__") + "." + v + ".s")
                if os.environ.get("KFH_ASM_KEEP_GZ"):
                    # Why compressed: 431 objects in three versions are about a gigabyte
                    # as text, which the development machine's disk cannot spare
                    with open(asm[v], "rb") as fi, gzip.open(dst + ".gz", "wb", compresslevel=6) as fo:
                        shutil.copyfileobj(fi, fo)
                else:
                    shutil.copy(asm[v], dst)

        objdir = os.path.join(work, "objs", obj.replace("/", "__"))

        def pair(a, b):
            ra, rb = rec[a], rec[b]
            if ra["rc"] or rb["rc"]:
                return "fails"
            if ra["sha"] == rb["sha"]:
                return "same"
            # strict_equiv is recorded against the normal object only. Why "is not None":
            # the other digest is None when objdump could not be run, and None == None
            # would read as "equiv".
            if (a == "base" and rb.get("strict")) or (a != "base" and ra.get("nsha") is not None and ra.get("nsha") == rb.get("nsha")):
                return "equiv"
            # with debug info two compiles of different header text never match in the
            # debug sections: first the objects without them, then the assembly without
            oa, ob = os.path.join(objdir, a + ".o"), os.path.join(objdir, b + ".o")
            if os.path.exists(oa) and os.path.exists(ob) and loose_equal(oa, ob, ignore_debug=True)[0]:
                # as objcmp.py: an undefined symbol that only one object has is not
                # nothing for module code (the module loader resolves every one)
                extra = undefined_diff(oa, ob)
                if extra is None or ((extra[0] or extra[1]) and "-DMODULE" in j["cmds"].get(a, [])):
                    return "DIFFER (module code with undefined symbols that only one object has: " + " ".join((extra or ([], []))[0] + (extra or ([], []))[1])[:80] + ")"
                return "loose" if loose_equal(oa, ob)[0] else "nodebug"
            if asm[a] and asm[b]:
                verdict, why = asm_equal(asm[a], asm[b])
                if verdict == "differ" and asm_equal(asm[a], asm[b], strdigits=True)[0] == "reorder":
                    # counter digits inside the text of a macro expansion (asmcmp.py)
                    ok, lw = same_layout(oa, ob) if os.path.exists(oa) and os.path.exists(ob) else (False, "objects not kept")
                    if not ok and os.path.exists(oa) and same_layout(oa, ob, strings_free=True)[0]:
                        return "reorder-str-strlen"
                    return "reorder-str" if ok else "DIFFER (reorder with the digits rule, but the layout differs: " + lw[:80] + ")"
                nd = asm_equal(asm[a], asm[b], debug=False) if verdict == "differ" else ("", "")
                if nd[0] == "shuffle":
                    return "shuffle (without debug info: " + nd[1][:80] + ")"
                if nd[0] == "reorder":
                    ok, lw = same_layout(oa, ob, ignore_debug=True) if os.path.exists(oa) and os.path.exists(ob) else (False, "objects not kept")
                    if not ok and os.path.exists(oa):
                        ok, lw2 = same_layout(oa, ob, ignore_debug=True, strings_free=True)
                        if ok:
                            return "reorder-strlen-nodebug"
                        # data objects in another order with other padding (elfcmp.same_layout)
                        if same_layout(oa, ob, ignore_debug=True, pad_free=True)[0]:
                            return "reorder-pad-nodebug"
                        if same_layout(oa, ob, ignore_debug=True, strings_free=True, pad_free=True)[0]:
                            return "reorder-strlen-pad-nodebug"
                    return "reorder-nodebug" if ok else "DIFFER (reorder without debug info, but the layout differs: " + lw[:80] + ")"
                if verdict == "same":
                    # the objects differ, so something after the compiler made the difference
                    return "DIFFER (the same assembly, other objects)"
                if verdict == "reorder":
                    # as objcmp.py: the two objects must also have the same sections
                    # (sizes included) and symbols. A sanitizer string that changes
                    # length would show here.
                    oa, ob = os.path.join(objdir, a + ".o"), os.path.join(objdir, b + ".o")
                    if not (os.path.exists(oa) and os.path.exists(ob)):
                        return "DIFFER (reorder by the assembly, but the objects were not kept)"
                    ok, lw = same_layout(oa, ob)
                    if not ok and same_layout(oa, ob, strings_free=True)[0]:
                        return "reorder-strlen"
                    if not ok and same_layout(oa, ob, pad_free=True)[0]:
                        return "reorder-pad"
                    if not ok and same_layout(oa, ob, strings_free=True, pad_free=True)[0]:
                        return "reorder-strlen-pad"
                    return "reorder" if ok else "DIFFER (reorder by the assembly, but the layout differs: " + lw[:80] + ")"
                return ("shuffle (" if verdict == "shuffle" else "DIFFER (") + why[:90] + ")"
            return "DIFFER"
        print(f"{obj}: normal/precompiled: {pair('base', 'pch')}; normal/text: {pair('base', 'txt')}; text/precompiled: {pair('txt', 'pch')}", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
