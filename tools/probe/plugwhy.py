#!/usr/bin/env python3
"""plugwhy.py TREE OBJ...: why did the attempt with the prelude fail for OBJ?

The build rule (cmd_cc_o_c_prelude) throws the attempt's messages away when the attempt
fails and compiles the normal way. This takes the saved command of TREE/OBJ, runs only
its first part (the helper's answer) and the attempt itself, with the object and its
dot-files written to a scratch folder, and prints the helper's answer, the attempt's exit
code and the first lines of its messages. By hand only: not a class of the judge.
Run it where the build ran (same compiler, same paths)."""
import os, re, subprocess, sys, tempfile

INTREE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "intree.sh")


def run_in(tree, cmd):
    """As objcmp.run_in (objcmp.py is a script and cannot be imported): run CMD in the
    folder under the common path of TREE's chain if the build used one, else in TREE."""
    fixed = subprocess.run([INTREE, "--path", tree], capture_output=True, text=True).stdout.strip() if os.access(INTREE, os.X_OK) else ""
    if fixed and fixed != os.path.abspath(tree) and os.path.exists(os.path.join(tree, ".kfh-intree")):
        return subprocess.run([INTREE, tree, "sh", "-c", 'cd "$0" && ' + cmd, fixed], capture_output=True)
    return subprocess.run(["sh", "-c", cmd], cwd=tree, capture_output=True)


def saved_cmd(tree, rel):
    d, b = os.path.split(rel)
    try:
        with open(os.path.join(tree, d, "." + b + ".cmd")) as f:
            first = f.readline().rstrip("\n")
    except OSError:
        return None
    if " := " not in first:
        return None
    return first.split(" := ", 1)[1].replace("$(pound)", "#").replace("$$", "$")


def main():
    tree = os.path.abspath(sys.argv[1])
    scratch = tempfile.mkdtemp(prefix="plugwhy.")
    # PLUGWHY_GREP=RE: one line per object, the lines of the attempt's output that match RE
    only = re.compile(os.environ["PLUGWHY_GREP"]) if os.environ.get("PLUGWHY_GREP") else None
    for n, rel in enumerate(sys.argv[2:]):
        cmd = saved_cmd(tree, rel)
        m = cmd and re.search(r"^(.*?)if \[ -z \"\$prelude\" \]; then .*?elif prelude_msg=`(.*?) 2>&1`; then ", cmd, re.S)
        if not m:
            print(f"{rel}: the saved command is not the prelude rule")
            continue
        head, attempt = m.group(1), m.group(2)
        dest = os.path.join(scratch, f"{n}.o")
        d, b = os.path.split(rel)
        dot = os.path.join(d, "." + b)
        edge = r"(?<![A-Za-z0-9_./-])(?:\./)?"
        attempt = re.sub(edge + re.escape(dot), lambda _: dest + ".dot", attempt)
        attempt = re.sub(edge + re.escape(rel) + r"(?![A-Za-z0-9_])", lambda _: dest, attempt)
        script = head + ' echo "helper: $prelude"; ' + attempt + '; echo "attempt: exit $?"'
        # Why run_in: a chain's trees are built under one common path (intree.sh),
        # and a saved command only means the same thing when it is run there
        r = run_in(tree, script)
        out = (r.stdout + r.stderr).decode(errors="replace").splitlines()
        if only:
            print(f"{rel}: " + " | ".join(x.strip()[:160] for x in out if only.search(x)))
            continue
        print(f"== {rel}")
        for line in out[:14]:
            print("   " + line[:400])
        if len(out) > 14:
            print(f"   ... {len(out) - 14} more line(s)")


main()
