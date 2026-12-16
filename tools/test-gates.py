#!/usr/bin/env python3
"""Force individual failures in the real build checks using tiny offline fixtures."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parent

# No network, privilege, kernel, QEMU or compilers required. intree.sh stands in for make.
INTREE = r"""
if [ "$1" != --make ]; then shift; exec "$@"; fi
dest=$2
case " $* " in
    *' compile_commands.json '*)
        echo '[{"file":"kernel/pid.c","command":"true -c pid.c","directory":"."}]' > "$dest/compile_commands.json"
        [ "$FAULT" != compdb ];;
    *' W=1 '*)
        echo 'warning: common'
        [ "$FAULT" != w1 ] || { echo 'error: identical'; exit 2; };;
    *' modules '*)
        dir=$dest.extmod
        for file in kfhmod.ko main.o util.o .main.o.cmd .util.o.cmd; do
            echo data > "$dir/$file"
        done
        case $FAULT in
            ext) exit 3;;
            meta) rm "$dir/.main.o.cmd";;
            empty) : > "$dir/util.o";;
            took) echo include/linux/prelude.h > "$dir/.util.o.cmd";;
        esac;;
    *' clean '*)
        if [ "$FAULT" != left ]; then rm -f "$dest"/include/generated/prelude-*; fi
        [ "$FAULT" != clean ];;
    *' kernel/pid.i '*)
        echo preprocessed > "$dest/kernel/pid.i"
        echo assembly > "$dest/kernel/pid.s"
        if [ "$FAULT" = single ] && [[ $dest = *base ]]; then exit 2; fi;;
    *)
        [ "$FAULT" != undo ] || exit 2
        [ -e "$HOME/rebuild" ] || exit 0
        n=$(cat "$dest/count" 2>/dev/null || echo 0)
        n=$((n+1))
        echo "$n" > "$dest/count"
        case $n in
            2|3) echo '  CC  kernel/pid.o';;
            4)
                grep -q '^#define DEBUG' "$HOME/src/kernel/pid.c" || exit 5
                ! grep -q '^#define DEBUG' "$HOME/linked" || exit 6
                echo other > "$dest/kernel/.pid.o.cmd";;
            5) echo include/linux/prelude.h > "$dest/kernel/.pid.o.cmd";;
            6) echo '  CC  kernel/pid.o'; echo '  PCH  header';;
        esac;;
esac
"""

JUDGE = """
import os, sys
fault = os.environ["FAULT"]
n = int(fault == "named")
t = int("--none-took-ok" not in sys.argv)
if "--classes" in sys.argv and fault != "noclass":
    print("class kernel/pid.o same")
print(f"objcmp: 0 unexplained, {n} not equal but named (2 objects, 2 compiled from C, {t} took the prelude)")
sys.exit(4 if fault == "judge" else 0)
"""


class Checks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.k = self.home / "kfh"
        self.alt = self.k / "alt"
        self.alt.mkdir(parents=True)
        self.src = self.home / "src"
        for path in ("kernel", "scripts", "include/linux"):
            (self.src / path).mkdir(parents=True)
        for name in ("s2full.sh", "s2sub.sh", "s2gate.sh", "s2gate2.sh", "s2boot.sh"):
            shutil.copy(TOOLS / name, self.alt)
        self.script("intree.sh", INTREE)
        (self.alt / "s2tc.sh").write_text("TC=(CC=test)\nccver=test\n")
        (self.alt / "objcmp.py").write_text(JUDGE)
        self.base, self.pre = self.home / "test-base", self.home / "test-prel"
        for tree in (self.base, self.pre):
            for path in ("lib", "kernel/time", "include/generated"):
                (tree / path).mkdir(parents=True)
            (tree / ".config").write_text("CONFIG_PRINTK_TIME=y")
        for var in ("kernel", "module", "kernel-debug", "module-debug"):
            (self.pre / f"include/generated/prelude-{var}.pch").write_text("data")
        self.env = dict(PATH=str(self.alt) + ":" + os.environ["PATH"], HOME=str(self.home),
                        KFH=str(self.k), KFH_QEMU_TCG="1", KFH_QEMU_DIRECT="1")

    def script(self, file, content):
        path = self.alt / file
        path.write_text("#!/bin/bash\nset -eu\n" + content + "\n")
        path.chmod(0o755)

    def check(self, name, fault, *args):
        run = subprocess.run([self.alt / name, *args], env=dict(self.env, FAULT=fault),
                             cwd=self.home, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode == 0, not fault, run.stdout + run.stderr)
        return run.stdout

    def test_second_checks(self):
        for fault in ("", "compdb", "w1", "undo", "ext", "meta", "empty", "took", "judge",
                      "named", "clean", "left", "missing"):
            with self.subTest(fault=fault):
                if fault == "missing":
                    (self.pre / "include/generated/prelude-kernel.pch").unlink()
                out = self.check("s2gate2.sh", fault, self.src, self.base, self.pre)
                if fault == "w1":
                    self.assertIn("FAIL w1 kernel/time/", out)
                    self.assertIn("FAIL w1 lib/", out)

    def test_rebuild(self):
        self.script(self.src / "scripts/config", "exit 0")
        (self.home / "rebuild").touch()
        pid = self.src / "kernel/pid.c"
        pid.write_text("original\n")
        os.link(pid, self.home / "linked")
        for fault in ("", "named", "judge", "single"):
            with self.subTest(fault=fault):
                for tree in (self.base, self.pre):
                    (tree / "count").write_text("0")
                    (tree / "kernel/.pid.o.cmd").write_text("include/linux/prelude.h")
                self.check("s2gate.sh", fault, self.src, self.base, self.pre)
                self.assertTrue(pid.samefile(self.home / "linked"))
                self.assertEqual(pid.read_text(), "original\n")

    def test_subset(self):
        for header in ("input.h", "kernel.h"):
            (self.src / "include/linux" / header).touch()
        shutil.copy(TOOLS / "rusage-run.py", self.alt)
        self.script("intree.sh", r"""
if [ "$1" = --path ]; then echo "$2"; exit 0; fi
mkdir -p "$2/kernel"
echo 'cmd := ./scripts/basic/prelude-ok  ./include/generated/prelude-kernel file.c' > "$2/kernel/.pid.o.cmd"
echo include/linux/prelude.h >> "$2/kernel/.pid.o.cmd"
echo object > "$2/kernel/pid.o"
case ${!#} in
    kernel/pid.o)
        if [ "$FAULT" = stale ]; then exit 3; fi
        if [ "$FAULT" = fallback ]; then echo other > "$2/kernel/.pid.o.cmd"; fi
        if [ "$FAULT" = switched ]; then
            echo 'cmd := ./scripts/basic/prelude-ok ./include/generated/prelude-module file.c' > "$2/kernel/.pid.o.cmd"
            echo include/linux/prelude.h >> "$2/kernel/.pid.o.cmd"
        fi
        if [ "$FAULT" = variant ]; then echo '  PCH  include/generated/prelude-module.pch'
        else echo '  PCH  include/generated/prelude-kernel.pch'; fi
        echo '  CC  kernel/pid.o';;
    kernel/)
        if [ "$FAULT" = build ]; then exit 4; fi;;
esac
""")
        for fault in ("", "named", "judge", "stale", "build", "noclass", "variant", "switched", "fallback", "touch"):
            with self.subTest(fault=fault):
                if fault == "touch":
                    self.script("touch", "exit 5")
                self.check("s2sub.sh", fault, self.src, "sub", "defconfig", "2", "kernel/")

    def test_chain(self):
        # Only alt/ exists. An accidental call to tools/ must fail.
        (self.k / "res").mkdir()
        self.script("df", "echo 100000000")
        self.script("s2build.sh", r"""
mkdir -p "$2/include/generated"
echo pch >"$2/include/generated/prelude-test.pch"
[ "$FAULT" != "build$4" ]
""")
        for tool in ("savepairs", "vmocmp", "seccmp", "overdep"):
            (self.alt / (tool + ".py")).write_text(
                'import os, sys\nsys.exit(int(os.environ["FAULT"] == "' + tool + '"))\n')
        for tool in ("s2gate", "s2gate2", "s2boot"):
            self.script(tool + ".sh", '[ "$FAULT" != "' + tool + '" ]')
        for fault in ("", "build0", "build1", "savepairs", "named", "judge", "s2boot",
                      "vmocmp", "seccmp", "overdep", "s2gate", "s2gate2"):
            with self.subTest(fault=fault):
                out = self.check("s2full.sh", fault, self.src, "case", "defconfig")
                if fault == "s2gate2":
                    self.assertIn("FAIL gate2", out)
                    self.assertFalse((self.k / "out/case-base").exists())

    def test_software_boot(self):
        boot = self.pre / "arch/x86/boot"
        boot.mkdir(parents=True)
        (boot / "bzImage").write_text("stub")
        self.script("gcc", r"""grep -Fq 'KFH-VERSION %s\n' "$5" """)
        self.script("cpio", "cat")
        self.script("timeout", r"""
case " $* " in *' -accel tcg -cpu max '*) ;; *) exit 3;; esac
echo 'Linux version test'
echo 'KFH-BOOT-OK test'
if [ "$FAULT" = warning ]; then echo 'WARNING: oops'; fi
if [ "$FAULT" = timeout ]; then exit 124; fi
""")
        for fault in ("", "warning", "timeout"):
            self.check("s2boot.sh", fault, self.pre)


if __name__ == "__main__":
    unittest.main()
