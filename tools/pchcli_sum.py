#!/usr/bin/env python3
"""pchcli_sum.py RES.jsonl [--list N]: summary of a pchcli.py run.

Classes of outcome for the pch (and txt) variant against the normal compile:
  same      compiled, object byte-identical
  equiv     compiled, object identical except counter digits in symbol names
  differ    compiled, object differs in code, data, relocations or symbols
  fail      normal compile works, this one does not
  refused   the compiler ignored the precompiled file (GCC)
and how each class relates to "the file defines a macro before its first #include".
"""
import argparse
import collections
import json
import random
import re

ap = argparse.ArgumentParser()
ap.add_argument("res")
ap.add_argument("--list", type=int, default=12)
args = ap.parse_args()
rows = [json.loads(line) for line in open(args.res)]
cpu = lambda r: r["user"] + r["sys"]
print(f"{len(rows)} files")
sets = collections.Counter(r["create"]["set"] for r in rows)
bad_create = {r["create"]["set"]: r for r in rows if r["create"]["rc"] != 0}
firsts = [r for r in rows if r["create"]["first"]]
print(f"flag sets: {len(sets)}; precompiling failed for {len(bad_create)} of them ({sum(sets[s] for s in bad_create)} files)")
for s, r in list(bad_create.items())[:3]:
    print("   set", s, r["out"], repr(r["create"]["err"][-300:]))
ok_first = [r for r in firsts if r["create"]["rc"] == 0]
if ok_first:
    print(f"precompile cost: mean {sum(cpu(r['create']) for r in ok_first) / len(ok_first):.2f} CPU s, mean size {sum(r['create']['pch_bytes'] for r in ok_first) / len(ok_first) / 1e6:.1f} MB")
def boot(pairs, n=2000):
    rnd = random.Random(1)
    vals = []
    for _ in range(n):
        s = [pairs[rnd.randrange(len(pairs))] for _ in pairs]
        vals.append(sum(b for _, b in s) / sum(a for a, _ in s) - 1)
    vals.sort()
    return vals[int(0.025 * n)], vals[int(0.975 * n)]


rows = [r for r in rows if r["create"]["rc"] == 0 and r["base"]["rc"] == 0]
print(f"{len(rows)} files with a precompiled prelude and a working normal compile")
if any("inelig" in r for r in rows):
    # --kbuild-rule run: files the rule turned away were compiled the normal way only
    out = [r for r in rows if r.get("inelig")]
    took = [r for r in rows if not r.get("inelig")]
    tb, ob = sum(cpu(r["base"]) for r in took), sum(cpu(r["base"]) for r in out)
    print(f"\n== Kbuild rule ==\n  take the prelude: {len(took)} files ({len(took) / len(rows):.1%} of files, {tb / (tb + ob):.1%} of normal compile CPU)")
    why = collections.Counter(re.sub(r"(: ).*", r"\1...", r["inelig"]) if r["inelig"].startswith("flags") else r["inelig"].split(":")[0] for r in out)
    for k, n in why.most_common():
        print(f"  turned away x{n}: {k}")
    detail = collections.Counter(r["inelig"] for r in out)
    for k, n in detail.most_common(args.list):
        print(f"      x{n} {k}")
    if took and "pch" in took[0]:
        tp = sum(cpu(r["pch"]) if r["pch"]["rc"] == 0 else cpu(r["base"]) for r in took)
        pairs = [(cpu(r["base"]), cpu(r["pch"]) if (not r.get("inelig") and r["pch"]["rc"] == 0) else cpu(r["base"])) for r in rows]
        lo, hi = boot(pairs) if len(pairs) > 1 else (0, 0)
        print(f"  compile CPU of ALL files under the rule: {(tp + ob) / (tb + ob) - 1:+.1%} (95% range {lo:+.1%} to {hi:+.1%})")
        # Why a second number: in the build a file whose attempt with the prelude fails is
        # compiled again the normal way, so the failed attempt is paid on top.
        paid = [(cpu(r["base"]), cpu(r["base"]) if r.get("inelig") else (cpu(r["pch"]) if r["pch"]["rc"] == 0 else cpu(r["base"]) + cpu(r["pch"]))) for r in rows]
        lo, hi = boot(paid) if len(paid) > 1 else (0, 0)
        nf = sum(1 for r in took if r["pch"]["rc"] != 0)
        print(f"  the same with the {nf} failed attempts paid for: {sum(b for _, b in paid) / sum(a for a, _ in paid) - 1:+.1%} (95% range {lo:+.1%} to {hi:+.1%})")
    rows = took
    print(f"  the classes below are for the {len(rows)} files that take the prelude")


def klass(r, name):
    v = r[name]
    if v["rc"] != 0:
        return "fail"
    if v.get("refused"):
        return "refused"
    if v["sha"] == r["base"]["sha"]:
        return "same"
    if "strict" in v:
        # the strict rule (elfcmp.strict_equiv): every byte outside the symbol table and
        # its strings equal, only LOCAL symbol names may differ in counter digits
        return "equiv" if v["strict"] else "differ"
    if v.get("nsha") and v["nsha"] == r["base"].get("nsha"):
        return "equiv"
    return "differ"


for name in ("pch", "txt"):
    if name not in rows[0]:
        continue
    cls = collections.defaultdict(list)
    for r in rows:
        cls[klass(r, name)].append(r)
    print(f"\n== {name} ==")
    for k in ("same", "equiv", "differ", "fail", "refused"):
        v = cls.get(k, [])
        d1 = sum(1 for r in v if r["scan"] and r["scan"]["first"])
        print(f"  {k:8} {len(v):5} ({len(v) / len(rows):.1%}); of these {d1} define a macro before their first #include")
    used = cls["same"] + cls["equiv"] + cls["differ"]
    if used:
        pairs = [(cpu(r["base"]), cpu(r[name])) for r in used]
        b, v = sum(a for a, _ in pairs), sum(x for _, x in pairs)
        lo, hi = boot(pairs)
        print(f"  compile CPU, files that compiled: {v / b - 1:+.1%} (95% range {lo:+.1%} to {hi:+.1%}); {b:.0f}s -> {v:.0f}s; peak memory {sum(r[name]['rss_kb'] for r in used) / sum(r['base']['rss_kb'] for r in used) - 1:+.0%}")
        # every file: failures and refusals fall back to the normal compile
        allp = [(cpu(r["base"]), cpu(r[name]) if klass(r, name) in ("same", "equiv", "differ") else cpu(r["base"])) for r in rows]
        print(f"  compile CPU, all files (failures compiled the normal way): {sum(x for _, x in allp) / sum(a for a, _ in allp) - 1:+.1%}")
        if cls["same"] or cls["equiv"]:
            alls = [(cpu(r["base"]), cpu(r[name]) if klass(r, name) in ("same", "equiv") else cpu(r["base"])) for r in rows]
            print(f"  compile CPU, all files, only same/equiv ones take the prelude: {sum(x for _, x in alls) / sum(a for a, _ in alls) - 1:+.1%}")
            clean = [r for r in rows if not (r["scan"] and r["scan"]["first"])]
            rule = [(cpu(r["base"]), cpu(r[name]) if (r in clean and klass(r, name) in ("same", "equiv", "differ")) else cpu(r["base"])) for r in rows]
            bad = sum(1 for r in clean if klass(r, name) not in ("same", "equiv"))
            print(f"  rule 'no #define before the first #include': {len(clean)} files take the prelude ({len(clean) / len(rows):.1%}), {bad} of them not same/equiv; compile CPU all files {sum(x for _, x in rule) / sum(a for a, _ in rule) - 1:+.1%}")
        noise = [r for r in used if r[name]["noise"] and not r["base"]["noise"]]
        print(f"  new compiler messages on files that compiled: {len(noise)}")
        for r in noise[:3]:
            print("     ", r["out"], repr(r[name]["err"][:200]))
        miss = [r for r in used if r[name]["deps_missing"]]
        print(f"  dependency file: {len(miss)} files lost a dependency; mean extra dependencies {sum(r[name]['deps_extra'] for r in used) / len(used):.0f}; lists the precompiled file itself: {sum(1 for r in used if r[name]['deps_has_pch'])}")
        for r in miss[:3]:
            print("     ", r["out"], r[name]["deps_missing"][:5])
    kinds = collections.Counter()
    for r in cls.get("fail", []):
        err = r[name]["err"]
        m = re.search(r"(error: .*)", err)
        msg = m.group(1) if m else err[-120:]
        msg = re.sub(r"'[^']*'|\"[^\"]*\"", "X", msg)[:110]
        kinds[msg] += 1
    for msg, n in kinds.most_common(args.list):
        print(f"    fail x{n}: {msg}")
    for k in ("differ", "fail"):
        for r in cls.get(k, [])[: args.list]:
            sc = r["scan"] or {}
            print(f"    {k}: {r['out']}  first={sc.get('first', [])[:4]} last={sc.get('last', [])[:6]}")
    # which early-defined macros matter
    macros = collections.Counter()
    for k in ("differ", "fail"):
        for r in cls.get(k, []):
            for m in set((r["scan"] or {}).get("last", [])):
                macros[m] += 1
    okm = collections.Counter()
    for r in cls.get("same", []):
        for m in set((r["scan"] or {}).get("last", [])):
            okm[m] += 1
    print("  macros defined before the last #include: in differ/fail files | in identical files")
    for m, n in macros.most_common(args.list):
        print(f"    {m:28} {n:5} | {okm.get(m, 0)}")
