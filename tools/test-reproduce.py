#!/usr/bin/env python3
"""Offline failure injection for reproduce.py. No compilers or kernel required."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent

# These stand-ins exercise the real s2build.sh, including how often make is called.
MAKE = r"""#!/bin/bash
set -eu
FAULT=$(cat "$HOME/fault")
test -z "${LLVM-}${CROSS_COMPILE-}${KBUILD_OUTPUT-}${KFH_NO_INTREE-}"
for arg in "$@"; do
    case $arg in
        O=*) dest=${arg#O=};;
        KBUILD_PRELUDE=*) pre=${arg#*=};;
        prepare|modules_prepare) exit 31;;
    esac
done
if [ "$1" = "--make" ]; then dest=$2; fi
echo "$*" >> "$HOME/history"
if [ "${!#}" = defconfig ]; then
    compiler=$(echo "$KFH_CC" | tr a-z A-Z)
    [ "$FAULT" != compiler ] || compiler=OTHER
    printf 'CONFIG_X86_64=y\nCONFIG_CC_IS_%s=y\nCONFIG_CC_VERSION_TEXT="test-compiler"\n' "$compiler" >"$dest/.config"
    if [ "$FAULT:$pre" = config:1 ]; then echo changed >>"$dest/.config"; fi
    if [ "$FAULT" != noalias ]; then touch "$dest/.kfh-intree"; fi
    echo '  HOSTCC  host.o'
    echo host > "$dest/.host.o.cmd"
    if [ "$FAULT" = early ]; then echo '  PCH  early.pch'; fi
    exit 0
fi
if [ -z "${KFH_SEED_FROM:-}" ]; then
    mkdir -p "$dest/scripts/basic" "$dest/include/generated"
    echo seed >"$dest/scripts/basic/randstruct.seed"
    touch "$dest/scripts/basic/.randstruct.seed.cmd" "$dest/include/generated/randstruct_hash.h"
else
    test -f "$dest/include/generated/randstruct_hash.h"
    if [ "$FAULT" = seed ]; then echo mismatch >"$dest/scripts/basic/randstruct.seed"; fi
fi
[ "$KFH_ONE_MAKE" = 1 ] && [ "$CCACHE_DISABLE" = 1 ] || exit 90
if [ "$FAULT:$pre" = fail:1 ]; then exit 7; fi
if [ "$FAULT" = warn ]; then echo "warning: fake"; fi
if [ "$FAULT" = changed ]; then echo modified >> "$HOME/src/include/linux/prelude.h"; fi
if [ "$FAULT" = staged ]; then
    echo modified >> "$HOME/src/include/linux/prelude.h"
    git -C "$HOME/src" add -- include/linux/prelude.h
fi
if [ "$FAULT" = extra ]; then touch "$HOME/src/ignored.o"; fi
if [ "$pre" = 1 ] && [ "$FAULT" != nopch ]; then
    suffix=pch
    if [ "$KFH_CC" = gcc ]; then suffix=h.gch; fi
    for variant in kernel module kernel-debug module-debug; do
        if [ "$FAULT" = duplicate ]; then variant=kernel; fi
        echo "  PCH  include/generated/prelude-$variant.$suffix"
        pch="$dest/include/generated/prelude-$variant.$suffix"
        if [ "$FAULT" != phantom ]; then echo data > "$pch"; fi
        if [ "$FAULT" = zero ]; then : > "$pch"; fi
    done
fi
mkdir -p "$dest/kernel/dma"
for obj in kernel/dma/mapping.o other.o; do
    echo "  CC      $obj"
    cmd="$dest/$(dirname "$obj")/.$(basename "$obj").cmd"
    echo command > "$cmd"
    if [ "$pre" = 1 ] && [ "$FAULT" != coverage ]; then echo include/linux/prelude.h >> "$cmd"; fi
done
if [ "$FAULT" = host ]; then echo include/linux/prelude.h >> "$dest/.host.o.cmd"; fi
if [ "$FAULT" = missing ]; then rm "$dest/.host.o.cmd"; fi
if [ "$FAULT:$pre" = blank:0 ]; then : > "$dest/.host.o.cmd"; fi
if [ "$FAULT" != nolink ]; then echo linked > "$dest/vmlinux.o"; fi
file=arch/x86/boot/bzImage
if [ "${!#}" = kernel/time/ ]; then file=kernel/time/timekeeping.o; fi
if [ "$FAULT" != noimage ]; then mkdir -p "$dest/$(dirname "$file")"; echo image > "$dest/$file"; fi
"""

TIMER = """
import subprocess, sys
rc = subprocess.call(sys.argv[2:])
wall = 5 if "KBUILD_PRELUDE=1" in sys.argv else 10
print(f"rusage {sys.argv[1]}: rc={rc} wall={wall}s user=1s sys=0s cpu=2s")
sys.exit(rc)
"""

JUDGE = """
import os,sys
fault = open(os.path.expanduser("~/fault")).read()
if fault == "empty":
    sys.exit(0)
print("class kernel/dma/mapping.o differ" if fault == "moved" else "class kernel/dma/mapping.o same")
print("class other.o same")
print("class host.o same")
if fault != "short":
    print("class vmlinux.o link-time")
if fault in ("moved", "bad-move", "other"):
    path = "unexpected.o" if fault == "other" else "kernel/dma/mapping.o"
    print(f"    differ {path} (took the prelude) | layout: section .data")
    print("objcmp: 1 unexplained, 0 not equal but named (4 objects, 3 compiled from C, 2 took the prelude)")
    sys.exit(1)
n = 1 if fault == "named" else 0
t = 0 if fault == "unused" else 2
print(f"objcmp: 0 unexplained, {n} not equal but named (4 objects, 3 compiled from C, {t} took the prelude)")
sys.exit(42 if fault == "crash" else 0)
"""

LINK = """
import os, sys
fault = open(os.path.expanduser("~/fault")).read()
if fault == "link-differ":
    print("vmocmp: DIFFER (1 reason(s)):")
    sys.exit(1)
if fault != "silent":
    print("vmocmp: equal apart from counter digits and the places of merged strings")
sys.exit(1 if fault == "link-error" else 0)
"""


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.src = self.d / "src"
        (self.src / "include/linux").mkdir(parents=True)
        (self.src / "include/linux/prelude.h").write_text("headers")
        (self.d / "defconfig").write_text("wrong configuration")
        for name in ("reproduce.py", "s2build.sh", "s2tc.sh"):
            shutil.copy(HERE / name, self.d)
        compiler = "#!/bin/sh\necho test-compiler\n"
        for name, content in (("intree.sh", MAKE), ("clang", compiler), ("gcc", compiler)):
            (self.d / name).write_text(content)
            (self.d / name).chmod(0o755)
        (self.d / "objcmp.py").write_text(JUDGE)
        (self.d / "vmocmp.py").write_text(LINK)
        (self.d / "rusage-run.py").write_text(TIMER)
        (self.d / "probe").mkdir()
        (self.d / "probe/datashift.py").write_text(
            'import os, sys\nprint("datashift: nothing else differs")\nsys.exit(int(open(os.path.expanduser("~/fault")).read() != "moved"))\n')
        self.history = self.d / "history"

    def check(self, fault, success, *flags):
        output = self.d / (fault or "normal")
        cmd = [sys.executable, self.d / "reproduce.py", self.src, "--out", output, "-j", "2", *flags]
        (self.d / "fault").write_text(fault)
        env = dict(os.environ, KFH_LLVM=str(self.d), HOME=str(self.d), LLVM="1", CROSS_COMPILE="wrong-",
                   KBUILD_OUTPUT="wrong", KFH_NO_INTREE="1", PATH=str(self.d) + ":" + os.environ["PATH"])
        result = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=self.d)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        if not success or flags:
            self.assertFalse((output / "summary.json").exists())
        return output

    def test_balanced(self):
        output = self.check("", True)
        self.assertEqual(json.loads((output / "summary.json").read_text())["speedup"], 2)
        lines = self.history.read_text().splitlines()
        self.assertEqual(len(lines), 12)
        self.assertEqual([int("KBUILD_PRELUDE=1" in l) for l in lines[1::2]], [0, 1, 1, 0, 0, 1])
        self.assertFalse((output / "round-1/build-base").exists())
        row = json.loads((output / "round-1/pair.json").read_text())
        self.assertEqual((row["comparison"]["cc"], row["comparison"]["hostcc"]), (2, 1))
        self.assertTrue(row["linked"].startswith("equal apart"))
        self.assertEqual((output / "round-1/prelude-objects.txt").read_text().splitlines(),
                         ["kernel/dma/mapping.o", "other.o"])

    def test_failures(self):
        for mode in ("fail", "config", "nopch", "noimage", "warn", "crash", "empty",
                     "named", "unused", "bad-move", "other", "compiler", "noalias", "seed",
                     "nolink", "silent", "link-error", "duplicate", "coverage", "host", "missing", "short",
                     "early", "phantom", "zero", "blank"):
            with self.subTest(mode=mode):
                out = self.check(mode, False)
                if mode in ("silent", "crash", "link-error"):
                    self.assertTrue((out / "round-1/builds.json").is_file())
                    self.assertFalse((out / "round-1/pair.json").exists())

    def test_separate_and_partial(self):
        run = self.check("moved", True, "--rounds", "1")
        self.assertIn("checked_separately", json.loads((run / "round-1/pair.json").read_text())["comparison"])
        quick = self.check("quick", True, "--smoke")
        self.assertFalse((quick / "round-1/linked.txt").exists())
        failed = self.check("link-differ", False)
        self.assertIn("DIFFER", json.loads((failed / "round-1/pair.json").read_text())["linked"])
        self.assertTrue((failed / "round-1/build-base/vmlinux.o").exists())
        self.check("gcc-run", True, "--cc", "gcc", "--rounds", "1")

    def test_no_overwrite(self):
        (self.d / "exists").mkdir()
        self.check("exists", False)
        self.assertFalse(self.history.exists())

    def test_source_pin(self):
        # Use a real index and working tree. Stub only the absent commit ID.
        def git(*args):
            return subprocess.check_output(["git", "-C", self.src, *args], text=True).strip()

        git("init", "-q")
        wrapper = self.d / "git"
        wrapper.write_text('#!/bin/sh\nif [ "$3" = rev-parse ]; then echo test-commit; exit 0; fi\n'
                           f'exec {shlex.quote(shutil.which("git"))} "$@"\n')
        wrapper.chmod(0o755)
        for mode in ("clean", "extra", "changed", "staged"):
            with self.subTest(mode=mode):
                (self.src / "ignored.o").unlink(missing_ok=True)
                (self.src / "include/linux/prelude.h").write_text("headers")
                git("add", "--", "include/linux/prelude.h")
                self.history.unlink(missing_ok=True)
                self.check(mode, mode == "clean", "--expect-tree", git("write-tree"), "--rounds", "1")
                self.assertEqual(len(self.history.read_text().splitlines()), 4 if mode == "clean" else 2)


if __name__ == "__main__":
    unittest.main()
