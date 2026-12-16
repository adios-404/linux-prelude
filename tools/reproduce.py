#!/usr/bin/env python3
"""Time and check a defconfig build of a patched kernel source tree, offline.

x86_64 by default; --arch arm64 builds the arm64 kernel image with the same Clang.

Each pair uses the same source, once with KBUILD_PRELUDE=0 and once with 1.
Only the defconfig step is outside the clock. Use a quiet Linux machine.
See the per-round logs, including objcmp, before interpreting any speedup.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys

TOOLS = Path(__file__).resolve().parent
TIMES = re.compile(r"^rusage build: rc=0 wall=([\d.]+)s user=[\d.]+s sys=[\d.]+s cpu=([\d.]+)s$", re.M)
# Why arm64 builds only the kernel image: its defconfig also builds thousands of module
# objects (about 11,600 objects in all, against about 3,100 for x86_64), and three pairs of
# that do not fit in one 6-hour hosted job. The image still holds all of vmlinux.
# Why arm64 turns debug info off: x86_64 defconfig has none, arm64 defconfig has reduced
# DWARF. With it, an object that used the prelude describes more types (kernel/time/ntp.o:
# .debug_info 46.7 KB against 56.2 KB, code and symbols identical; 16 Dec 2026), which the
# linked check cannot call equal. Debug info is a separate question, not this timing.
ARCHES = {
    "x86_64": dict(config=("CONFIG_X86_64=y",), set="", target="", artifact="arch/x86/boot/bzImage"),
    "arm64": dict(config=("CONFIG_ARM64=y", "CONFIG_DEBUG_INFO_NONE=y"),
                  set="-d DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT -d DEBUG_INFO_REDUCED -e DEBUG_INFO_NONE",
                  target="Image", artifact="arch/arm64/boot/Image"),
}
SUMMARY = re.compile(r"^objcmp: (\d+) unexplained, (\d+) not equal but named "
                     r"\((\d+) objects, (\d+) compiled from C, (\d+) took the prelude\)$", re.M)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cmd, log, env):
    with log.open("x") as f:
        result = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.STDOUT)
    return result.returncode, log.read_text(errors="replace")


def build(args, env, folder, on, version, first):
    name = "prel" if on else "base"
    dest = folder / ("build-" + name)
    log = folder / (name + ".txt")
    if first:
        env = dict(env, KFH_SEED_FROM=str(first))
    cmd = [TOOLS / "s2build.sh", args.source, dest, "defconfig", str(int(on)), str(args.jobs)]
    if args.target:
        cmd.extend(["", args.target])
    rc, text = run(cmd, log, env)
    times = TIMES.findall(text)
    require(rc == 0 and len(times) == 1 and "rusage prepare:" not in text,
            f"expected one complete make, see {log}")
    require(re.findall(r"^s2build: warnings: (\d+)$", text, re.M) == ["0"], f"check warnings in {log}")
    require((dest / ".kfh-intree").is_file(), "both builds require a common path via bubblewrap")
    config = (dest / ".config").read_text().splitlines()
    require(all(line in config for line in ARCHES[args.arch]["config"]) and f"CONFIG_CC_IS_{args.cc.upper()}=y" in config
            and f'CONFIG_CC_VERSION_TEXT="{version.replace("#", "")}"' in config,
            f"wrong architecture or compiler in {dest}/.config")
    if first:
        for rel in ("scripts/basic/randstruct.seed", "include/generated/randstruct_hash.h"):
            if (first / rel).exists() or (dest / rel).exists():
                require(digest(first / rel) == digest(dest / rel), f"layout seeds differ ({rel})")
    require((dest / args.artifact).stat().st_size > 0, f"missing or empty {args.artifact}")
    config_log = folder / (dest.name + ".config.log")
    require(not re.search(r"^\s*PCH\s+", config_log.read_text(errors="replace"), re.M),
            f"precompile outside the timer in {config_log}")
    with (folder / (dest.name + ".build.log")).open(errors="replace") as f:
        made = [line.split()[-1] for line in f if re.match(r"^\s*PCH\s+", line)]
    suffix = "pch" if args.cc == "clang" else "h.gch"
    variants = ("kernel", "kernel-debug", "module", "module-debug")
    expected = [f"include/generated/prelude-{v}.{suffix}" for v in variants] if on else []
    require(sorted(made) == sorted(expected), f"unexpected precompiles {made}, see {log}")
    found = [str(path.relative_to(dest)) for ext in ("pch", "h.gch")
             for path in (dest / "include/generated").glob(f"prelude-*.{ext}")]
    require(sorted(found) == sorted(expected) and all((dest / name).stat().st_size for name in found),
            f"missing, empty or extra precompiled files in {dest}")
    pch = len(made)
    wall, cpu = map(float, times[0])
    require(wall > 0 and cpu > 0, f"invalid timing in {log}")
    print(f"  {name}  {wall:.1f}s elapsed, {cpu:.1f}s CPU, {pch} precompiles", flush=True)
    return dict(wall_s=wall, cpu_s=cpu, pch=pch, config_sha256=digest(dest / ".config"))


def coverage(folder, text, result):
    """Reconcile the C denominator with Kbuild's CC and HOSTCC labels."""
    names = re.findall(r"^class (\S+) \S+$", text, re.M)
    objects = set(names)
    require(len(names) == len(objects) == result["objects"], "incomplete or duplicate object list")
    previous = None
    for side in ("base", "prel"):
        logs = "\n".join((folder / f"build-{side}.{kind}.log").read_text(errors="replace")
                         for kind in ("config", "build"))
        # tools/ is outside objcmp's scope. Count only objects it actually compared.
        # CC32: arm64's 32-bit compat vDSO (arch/arm64/kernel/vdso32/), compiled by the same
        # Clang for 32-bit ARM; it is part of the kernel, so it counts as a target compile.
        # normpath: arm64 builds arch/arm/xen/ and the KVM hyp objects under paths such as
        # arch/arm64/xen/../../arm/xen/enlighten.o, which Kbuild logs as written.
        commands = [(kind, os.path.normpath(name)) for kind, name in
                    re.findall(r"^\s*(CC|CC32|HOSTCC)\s+(?:\[M\]\s+)?(\S+\.o)$", logs, re.M)]
        target = {name for kind, name in commands if kind in ("CC", "CC32")} & objects
        host = {name for kind, name in commands if kind == "HOSTCC"} & objects
        require(target.isdisjoint(host) and len(target | host) == result["c_objects"],
                f"cannot reconcile CC and HOSTCC with C count in {side}")
        require(previous is None or previous == (target, host), "different C compile lists")
        previous = target, host
        used = []
        for name in sorted(target | host):
            obj = folder / f"build-{side}" / name
            cmd = obj.with_name("." + obj.name + ".cmd")
            metadata = cmd.read_bytes()
            require(metadata.strip(), f"empty compile record in {cmd}")
            if b"include/linux/prelude.h" in metadata:
                require(name in target, f"host object used prelude: {name}")
                used.append(name)
        require(len(used) == (0 if side == "base" else result["used"]), f"wrong coverage in {side}")
    (folder / "prelude-objects.txt").write_text("".join(name + "\n" for name in used))
    result.update(cc=len(target), hostcc=len(host))


def linked(folder, env):
    """Require a real verdict from the unmodified, pre-final-link objects."""
    log = folder / "linked.txt"
    files = [folder / ("build-" + side) / "vmlinux.o" for side in ("base", "prel")]
    require(all(f.stat().st_size for f in files), "empty linked object")
    rc, text = run([sys.executable, TOOLS / "vmocmp.py", *files], log, env)
    verdicts = re.findall(r"^vmocmp: (.+)$", text, re.M)
    require(len(verdicts) == 1, f"missing or ambiguous linked verdict in {log}")
    verdict = verdicts[0]
    require((rc == 0 and verdict.startswith("equal apart from counter digits")) or
            (rc == 1 and verdict.startswith("DIFFER (")), f"linked comparison failed, see {log}")
    print(f"  vmlinux.o: {verdict}", flush=True)
    return verdict


def compare(folder, env):
    base, pre = folder / "build-base", folder / "build-prel"
    log = folder / "objects.txt"
    rc, text = run([sys.executable, TOOLS / "objcmp.py", base, pre, "--classes"], log, env)
    counts = SUMMARY.findall(text)
    require(len(counts) == 1, f"missing comparison in {log}")
    bad, named, total, compiled, took = map(int, counts[0])
    require(total >= compiled >= took > 0, f"missing prelude coverage in {log}")
    result = dict(objects=total, c_objects=compiled, used=took, unexplained=bad, named=named)
    # Keep the primary result visible. The 30-header case has one separate check
    # for a tracepoint format growing in writable data. No other exception.
    obj = "kernel/dma/mapping.o"
    if (rc, bad, named) == (1, 1, 0) and re.search(
            r"^ +differ kernel/dma/mapping\.o \(took the prelude\) \| layout: section \.data$", text, re.M):
        extra = folder / "mapping.txt"
        rc, report = run([sys.executable, TOOLS / "probe/datashift.py", base / obj, pre / obj], extra, env)
        require(rc == 0 and report.rstrip().endswith("datashift: nothing else differs"), f"check {extra}")
        result["checked_separately"] = obj
        print(f"  objcmp flagged {obj}, separate format-string check passed", flush=True)
    else:
        require((rc, bad, named) == (0, 0, 0), f"object differences or comparison failure, see {log}")
    coverage(folder, text, result)
    print(f"  {took} of {result['cc']} CC objects used the prelude "
          f"({result['hostcc']} HOSTCC, {compiled} C overall), see {log}", flush=True)
    return result


def check_source(src, expected):
    if expected is None:
        return
    git = ["git", "-C", src]
    tree = subprocess.check_output([*git, "write-tree"], text=True).strip()
    require(tree == expected, "unexpected Git tree")
    subprocess.run([*git, "diff", "--exit-code", "--quiet"], check=True)
    others = subprocess.check_output([*git, "ls-files", "--others"], text=True).split()
    require(not others, "unexpected files in source: " + " ".join(others[:5]))


def benchmark(args):
    require(args.jobs > 0 and args.rounds > 0, "jobs and rounds must be positive")
    src = args.source.resolve()
    header = src / "include/linux/prelude.h"
    require(header.is_file(), "apply the prelude patches to the source first")
    require(not (src / ".config").exists(), "use a clean source tree without an in-tree .config")
    require(args.arch == "x86_64" or args.cc == "clang", "other architectures are built with Clang")
    arch = ARCHES[args.arch]
    args.target, args.artifact = (("kernel/time/", "kernel/time/timekeeping.o") if args.smoke
                                  else (arch["target"], arch["artifact"]))
    # Inherited make, toolchain and configuration settings can silently change what is timed.
    keep = ("PATH", "HOME", "TMPDIR", "KFH", "KFH_LLVM", "LD_LIBRARY_PATH", "BISON_PKGDATADIR",
            "PKG_CONFIG_PATH")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    # Why PYTHONDONTWRITEBYTECODE: where pigz is installed, Kbuild's gzip step runs
    # scripts/jobserver-exec, whose import writes tools/lib/python/__pycache__ into the
    # source tree (Kbuild's own Python steps set it too). Same for both builds.
    env.update(KFH_ONE_MAKE="1", KFH_CONFIG_TARGET_ONLY="1", KFH_CC=args.cc,
               KFH_ARCH=args.arch, CCACHE_DISABLE="1", LC_ALL="C", PYTHONDONTWRITEBYTECODE="1")
    env.setdefault("KFH", str(Path.home() / "kfh"))
    if arch["set"]:
        env["KFH_CONFIG_SET"] = arch["set"]
    compiler = args.cc
    if compiler == "clang":
        if "KFH_LLVM" not in env:
            clang = shutil.which("clang")
            require(clang, "install Clang or set KFH_LLVM to its bin directory")
            env["KFH_LLVM"] = str(Path(clang).parent)
        env["KFH_LLVM"] = env["KFH_LLVM"].rstrip("/") + "/"
        compiler = env["KFH_LLVM"] + "clang"
    version = subprocess.check_output([compiler, "--version"], env=env, text=True).splitlines()[0]
    root = args.out.resolve()
    require(root != src and src not in root.parents, "output must be outside the kernel tree")
    root.mkdir()
    info = dict(config=f"{args.arch} defconfig" + (", " + arch["set"] if arch["set"] else ""), target=args.target or "default",
                compiler=version, jobs=args.jobs, prelude_sha256=digest(header), rounds=args.rounds,
                clock="one make after defconfig, including preparation")
    if (src / ".git").exists():
        info["commit"] = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
        info["modified"] = bool(subprocess.check_output(["git", "-C", src, "status", "--porcelain"]))
    if args.expect_tree:
        check_source(src, args.expect_tree)
        info["tree"] = args.expect_tree
    (root / "setup.json").write_text(json.dumps(info, indent=2) + "\n")
    records = []
    config = None
    for n in range(1, args.rounds + 1):
        folder = root / f"round-{n}"
        folder.mkdir()
        print(f"Pair {n} of {args.rounds} ({version})", flush=True)
        row = {}
        first = None
        for on in ((False, True) if n % 2 else (True, False)):
            data = build(args, env, folder, on, version, first)
            check_source(src, args.expect_tree)
            first = folder / ("build-prel" if on else "build-base")
            config = config or data["config_sha256"]
            require(data["config_sha256"] == config, "configuration changed between builds")
            row["prelude" if on else "normal"] = data
        # Keep the raw build measurements if a later checker fails. Only a
        # completed comparison can produce pair.json and enter the median.
        (folder / "builds.json").write_text(json.dumps(row, indent=2) + "\n")
        if not args.smoke:
            row["linked"] = linked(folder, env)
        row["comparison"] = compare(folder, env)
        records.append(row)
        (folder / "pair.json").write_text(json.dumps(row, indent=2) + "\n")
        require(not row.get("linked", "").startswith("DIFFER"),
                f"linked objects differ, no summary. Inspect {folder / 'linked.txt'}")
        if not args.keep:
            for name in ("build-base", "build-prel"):
                shutil.rmtree(folder / name)
    if args.smoke or args.rounds < 3:
        print("Validation only. No headline speedup for a partial build or fewer than three pairs.")
        return
    times = {side: statistics.median(row[side]["wall_s"] for row in records) for side in ("normal", "prelude")}
    ratio = times["normal"] / times["prelude"]
    summary = dict(median_s=times, speedup=ratio, pairs=len(records))
    (root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Median of {len(records)} pairs  {times['normal']:.1f}s → {times['prelude']:.1f}s  ({ratio:.2f}x)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="clean, patched kernel source")
    parser.add_argument("--out", type=Path, required=True, help="new directory for evidence and build folders")
    parser.add_argument("--expect-tree", help="require this patched Git tree before and after each build")
    jobs = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    parser.add_argument("-j", "--jobs", type=int, default=jobs or 1)
    parser.add_argument("--cc", choices=["clang", "gcc"], default="clang")
    parser.add_argument("--arch", choices=sorted(ARCHES), default="x86_64",
                        help="kernel architecture; arm64 times the kernel image (Image), built by the same Clang")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--smoke", action="store_true", help="build only kernel/time/, no headline ratio")
    parser.add_argument("--keep", action="store_true", help="keep successful build trees too")
    args = parser.parse_args()
    try:
        benchmark(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"reproduce: {exc}")


if __name__ == "__main__":
    main()
