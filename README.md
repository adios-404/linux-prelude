# Faster clean Linux builds with precompiled headers

**Aditya Merchant** · Experimental kbuild changes for Linux v7.4-rc6

Thousands of C files make the compiler parse the same kernel headers. This experiment asks how much time a clean build can save by parsing those headers once, and what changes in the compiled kernel.

`make KBUILD_PRELUDE=1` builds four precompiled versions of a shared header list, called the prelude. Built-in and module code each get versions with and without `DEBUG`. The build checks each file's flags and macros before trying the prelude. If compilation fails, it retries normally. Setup costs can make small builds slower.

**Scope** — x86_64 defconfig with Clang 23.1.7. Both sides use the same patched source. Some patches also affect ordinary builds, so the ratio measures the switch alone.

## Result

On GitHub's standard Linux runner (ubuntu-24.04, 4 vCPUs), a clean x86_64 defconfig build of
v7.4-rc6 with Clang 23.1.7 and the `30-trace` list took **525.0 s** normally and **241.0 s** with `KBUILD_PRELUDE=1`:
**2.18x faster** (median of three alternating pairs; the timer includes host tools, generated files
and every precompile). [The run and its evidence](https://github.com/adios-404/linux-prelude/actions/runs/49745075709). Objects: 842 byte-identical,
1,716 with only counter digits in local names, 0 unexplained.

The smaller `23` list, the eight patches planned for review, took **687.0 s** normally and
**348.1 s** with the prelude in a second run: **1.97x faster** (same method).
[The run and its evidence](https://github.com/adios-404/linux-prelude/actions/runs/49755492603). Objects: 869 byte-identical,
1,821 with only counter digits in local names, 7 with counter digits in strings (one is a DMA trace
format), 0 unexplained. The two runs got machines of different speed, so compare ratios, not seconds.

## Run the comparison

Use a quiet x86-64 Linux machine with Bash, GNU make, Python 3.12 or newer, Git and bubblewrap. Allow space for the source, compiler and two simultaneous output trees. Run as an ordinary user in a path without spaces. Nothing installs a kernel or changes your boot configuration.

```sh
# Ubuntu build dependencies
sudo apt-get install bc bison bubblewrap build-essential cpio curl flex git kmod libelf-dev libssl-dev perl python3 xz-utils zstd

# Check that private mounts work, then build only kernel/time/ both ways
bwrap --dev-bind / / true
./run.sh check 30-trace --smoke

# Use a new directory for three pairs of full clean builds
./run.sh measure 30-trace
cat measure/evidence/summary.json
```

If bubblewrap fails, use a Linux environment that permits private user and mount namespaces. Both builds must see their output at the same path. The smoke test checks the setup and produces no speedup figure.

The script fetches Linux and Clang, checks the source commit and compiler archive checksum, and applies the [base changes](patches/base.diff) plus the selected additions. It checks the patched Git tree before and after each build. The index contains the patches, so `modified: true` in `setup.json` is expected.

| Variant | What it includes | When to use it |
|---|---|---|
| `30-trace` (default) | Base, [seven more headers](patches/extra.diff) and a [tracepoint check](patches/trace.diff) | Main clean-build experiment |
| `23` | Eight base patches with 23 headers | Smaller series for review |
| `30` | Base and seven more headers, without the tracepoint check | Reproduce the original linked-object difference. Expect the full run to stop without a summary. |

Add `--arm64` to build the arm64 defconfig kernel image (`Image`, without modules, debug info off as in x86_64 defconfig) with the same Clang on the same x86-64 machine, for example `./run.sh measure-arm64 23 --arm64`. The workflow's **arch** input does the same.

Set `KFH_JOBS` to cap parallel builds. To reuse existing downloads, set `KFH_LINUX_URL` to a Git URL such as `file:///absolute/path/to/linux` containing the tag and `KFH_LLVM` to the absolute path of a Clang 23.1.7 bin directory. A supplied compiler is version-checked only. The default download is checksum-checked. A manual workflow definition, **Verify kernel build**, defaults to the smoke test.

For an offline rerun, use a new output directory outside the kernel tree. The following uses the guarded source and compiler downloaded by the smoke test. If you supplied your own compiler, reuse that same absolute bin path. The Python command records the compiler it finds and accepts other versions.

```sh
KFH_LLVM="$PWD/check/llvm-23.1.7-x86_64/bin/" \
    python3 tools/reproduce.py check/linux -j 6 --out another-run \
    --expect-tree 72d10454c1735e03f5a1057d5f4f5a5e5d617645
```

Use `--keep` to retain all successful build directories. This needs space for six trees. Add `--cc gcc` only for a separate diagnostic run. Function and data ordering can change under GCC, so the linked check can stop that run.

## Read the evidence

Each build has a fresh output directory. One timed `make` after `defconfig` includes host tools, generated files, all precompiles, compilation and linking. Download, configuration and comparison are outside the timer. Pair order alternates off/on, on/off, off/on. The summary divides the median elapsed time with the switch off by the median with it on. A ratio of 2 means half the elapsed time.

| File under `evidence/` | What to inspect |
|---|---|
| `tree.txt`, `setup.json` | Source, compiler, parallelism, target and clock |
| `round-*/builds.json` | Both elapsed and CPU times, precompile counts and configuration hashes before comparison |
| `round-*/pair.json` | Build records with object counts and the full run's original linked verdict |
| `round-*/objects.txt`, `round-*/prelude-objects.txt` | Comparison classes and which objects used the prelude |
| `round-*/linked.txt` | Comparison of the two original `vmlinux.o` files before final linking, full builds only |
| `round-*/mapping.txt` if present | Extra diagnostic for a tracepoint format that changes length |
| `summary.json` | Ratio of medians after at least three successful full pairs |

Read all the rounds. Failed checks stop the run and leave the failing build trees available for inspection. Local logs can include private paths. Shared machines can vary even between adjacent runs.

[The object checker](tools/objcmp.py) skips the top-level `tools/` directory and handles link-time objects separately. Its C total includes some host programs from other directories. The runner reconciles that total with the build logs and reports target `CC` and host `HOSTCC` counts separately.

| Class | Meaning |
|---|---|
| `same` | Byte-identical |
| `equiv` | Differences limited to counter digits in local names under the checker's rules |
| `equiv-str`, `equiv-strlen` | Generated names also appear in strings. Warning or trace text can change. The second class permits changes in length. |
| `symorder` | Symbol table order changed |
| `reorder` and variants | GCC reordered functions or data. The checker reruns saved commands, requires the original objects back and compares assembly. |
| `shuffle`, `differ` | A named inequality or an unexplained difference. Inspect the object. |

### Why check tracepoints?

In the original 30-header build, the prelude advanced `__COUNTER__`. The DMA trace event spelled out macro expansions in its format string. Longer numbers made that string grow in writable data, moving other data in the linked object. The primary check flagged `kernel/dma/mapping.o`, and [the linked comparison](tools/vmocmp.py) reported **DIFFER**. The [separate diagnostic](tools/probe/datashift.py) checks that particular layout change. It cannot override a linked difference. A linked difference blocks the median.

The guarded experiment uses ordinary compilation when the macro scan detects a conflict with `CREATE_TRACE_POINTS`. It uses the same rule across the tree. Other generated names can still appear in strings. A successful linked check allows specific differences in local names, strings and their placement. It cannot establish runtime equivalence or byte identity of the final kernel.

## Limits

* The scan covers command-line macros, the source file and local quoted headers. Other headers can affect include order and escape the checks. Warnings from shared headers may appear only once. Module `srcversion` values can change.
* Each prelude user depends on every header in it. A header change can rebuild extra files. Directories using extra Clang context checks keep those checks and may skip the prelude.
* The base changes four diagnostic prefixes and moves x86 CFI references. The wider variant adds four supporting changes. Each needs independent review.
* Clang builds probe section flags for [LLVM issue 251824](https://github.com/llvm/llvm-project/issues/251824). GCC has a [global register variable issue](https://gcc.gnu.org/bugzilla/show_bug.cgi?id=129504). The GCC path disables the prelude for external modules and compiler plugins.
* The timing command does not boot kernels, test incremental rebuilds or enable extra warnings. For example, a separate Clang `W=1 kernel/time/` check failed on unmodified rc6 as well as both patched builds. Use disposable sources for additional rebuild checks because those scripts edit files.

To test the tools offline with a host C compiler, run

```sh
for t in tools/test-*.py; do python3 "$t" || exit 1; done
tools/test-regs.sh
tools/test-trace.sh
```

## Licence

GPL-2.0-only, the same as the Linux kernel. See [LICENSE](LICENSE).
