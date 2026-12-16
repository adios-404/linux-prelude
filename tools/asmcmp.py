#!/usr/bin/env python3
r"""asmcmp.py A.s B.s: do two GCC assembly outputs hold the same functions and data, in
whatever order?

Why this exists: GCC decides the order in which it writes out the functions of a file by
a walk over the call graph, and that walk depends on the order in which inline functions
from headers were declared. With the prelude in front (precompiled or as plain text) a
few objects come out with the same functions in another order. Two such objects cannot
be compared byte by byte: calls between functions and references into sections change
with the positions. The assembly text names everything by symbol, so it can be compared
piece by piece.

"reorder" equality, checked here:
  - the file is cut into pieces. A function is one piece: its lead-in (alignment,
    .globl, and what the compiler puts in front of the entry point: the padding and the
    table entry of -fpatchable-function-entry, hot/cold start labels, with the section
    changes that go with them), its ".type NAME, @function" line, its text, its ".size"
    line. Outside functions a piece is a label with the directives in front of it and
    the lines after it, up to the next piece. Every piece carries the section it is in
    (.pushsection / .popsection / .previous are followed);
  - sections are compared by name; what a ".section" line says beyond the name (flags,
    type) must be the same set of lines in both files (the compiler writes the long form
    only where a section is first used, so the place of the long form moves);
  - both files must hold the same collection of pieces. Functions may come in any order.
    Other pieces (data, labels) may change order only inside plain data sections
    (.data*, .rodata*, .bss*, .init.data and the like), where the order of unrelated
    variables means nothing. In every other section they must come in the same order:
    the kernel walks sections such as .initcall6.init, .init.setup or __param as arrays,
    and code written in assembly at file level may fall through from one label to the
    next;
  - text that has no label of its own (padding, data after an alignment directive, and
    directives that change what later lines mean: .set, .equ, .arch, .intel_syntax)
    belongs to the piece before it in the same section, so it cannot move alone;
  - outside plain data sections a piece that is not a function is also tied to the
    function that follows it in its section, if one does (code at file level can fall
    through into it); only an empty compiler label is not;
  - a plain data section in which a piece computes a distance between labels
    (".long y - x") is compared in order like the others;
  - a function may put entries into another section from inside its text
    (.pushsection). For sections that are tables looked up by address or sorted before
    use (__bug_table, __ex_table, .altinstructions, __jump_table, ...), text and data
    sections, the order of such entries follows the order of the functions and means
    nothing. For any other section the functions that write to it must come in the
    same order in both files;
  - two things the address sanitizer (KASAN, with GCC) writes are read for what they
    stand for: a string that spells the name of a local symbol with counter digits, or
    "*" and a compiler label (the sanitizer stores the name of every variable it
    guards, "*.LC14" for the compiler's own), is compared like that name or label, and
    counts as a use of it; a string that spells a compiler label WITHOUT the "*" is
    text. And the sanitizer's list of guarded variables (.LASAN0: one record of eight
    words for each, handed to __asan_register_globals(), which takes them one by one)
    is compared as a collection of records, not in order, but only if the list is
    nothing but such words after its label;
  - directives in front of a label ("<lead>": alignment, .type, .size) are kept apart
    from the same directives after it: an alignment after the label pads the variable,
    one before it places it;
  - subsections (".text 1", ".subsection 1") are places of their own; sections that
    share a name but are different sections (comdat groups, "unique") are told apart by
    their whole declaration;
  - compiler-made local labels (.L123, .LC45, ...) are compared by what they stand for,
    not by their number: a label inside a function by its position among that function's
    labels, a label outside functions by the text it labels;
  - numeric local labels ("360:" with "360b" / "360f", which kernel macros number with
    __COUNTER__) are compared by the order in which they first appear in their piece.
    They are only looked for outside string constants ("CPU 0: bad" is text). A file in
    which a piece refers to a numeric label that another piece defines is not judged at
    all ("differ"): which label such a reference means depends on the order of the
    pieces, and the compiler does not write that shape;
  - counter digits ("_337" in __UNIQUE_ID_x_337, ".714" in the compiler's own
    CSWTCH.714) are ignored only in the names of LOCAL symbols: names that the file
    defines as a label and does not export with .globl or .weak. Such a symbol is
    compared by the text of its piece, so that two local functions handler_1 and
    handler_2 cannot stand in for each other. Where several such symbols have the same
    text (two counters that both start at 0), each is also told apart by who uses it and
    where, so that "f and g each have their own" and "f and g share one" differ. Names of
    global and of undefined symbols, and all text inside string constants, must match
    exactly. (With strdigits=True, used by objcmp.py only after the exact comparison
    has failed: the digits at the end of a generated name inside a string,
    "__UNIQUE_ID_x__1449", may differ, as many digits in both. Such a string is the
    text of a macro expansion that a warning prints.)
  - a local alias (".set synw.91,synn.93": GCC merged two identical constants, or
    functions, and set the second name to the first) is compared as its name with the
    counter digits masked, standing for what it is set to ("synw.#=" and the first
    name as settled above); a use of the alias counts as a use of that name where
    alike names are told apart by their uses. Only for a name with counter digits that
    is set once (by .set, .equ, .equiv, "=", or .lcomm), by exactly one other name that
    is not itself set more than once, is neither a label nor exported, and does not
    appear in any section directive; names set to each other in a circle are not
    judged;
  - a name that is set more than once (".set x, 1" ... ".set x, 2") means at each use
    what the last setting before it says, so the pieces that set or use such a name
    must come in the same order in both files, whatever section they are in. A
    setting inside a .macro, .rept, .irp, .irpc or .if block counts as more than one,
    and invoking a macro that sets a name counts as setting it (also through another
    macro, through a parameter such as "\m" in an .irp, and in any letter case). A
    name that every setting gives the same plain value ("k = 1" in many functions: one
    value, outside any block, naming neither "." nor a numeric label nor a parameter
    nor itself nor another such name) means the same everywhere and is exempt. Not followed: a name
    built from a parameter (".equ .L__gpr_num_x\num, \num" in an .irp, as arm64's
    inline assembly writes it in every function that uses it). A setting inside an
    unloaded .debug_* section keeps that section in the comparison with debug=False.

A weaker class, NOT equality, is reported as "shuffle": every function has the same
lines, but in some functions in another order. Seen with GCC when the prelude declares
the stack pointer as a global register variable in a file that never included the
header that does (lib/zstd): GCC's late scheduler then orders independent instructions
differently. Whether the reordered instructions really are independent is not checked.

With debug=False (--no-debug) everything that only describes the source is left out:
".loc" and ".file" lines and all pieces in .debug_* sections that are not loaded (their
declaration has no "a" flag; a .debug_* section that is loaded, or that is never
declared with its flags, is compared like any other). For builds with debug info,
where the prelude changes the numbering of source files and the list of types described;
objcmp.py reports the result as "reorder-nodebug".

Prints "same", "reorder", "shuffle: <functions>" or "differ: <first reason>"; exit
status 0 for same and reorder, 1 otherwise. Importable: asm_equal().
"""
import collections
import hashlib
import re
import sys

LABEL_DEF = re.compile(r"^(\.L[A-Za-z0-9_$.]*):")
TYPE_FUNC = re.compile(r"^\s+\.type\s+([^,\s]+),\s*[@%]function")
SIZE_OF = re.compile(r"^\s+\.size\s+([^,\s]+),\s*\.-")
ANY_LABEL = re.compile(r"^([A-Za-z_.$][A-Za-z0-9_$.]*):")
EXPORT = re.compile(r"^\s*\.(?:globl|global|weak)\s+(.+)$")
LOCAL = re.compile(r"^\s*\.local\s+(.+)$")
LABELS_ON_LINE = re.compile(r"(?:^|;)\s*([A-Za-z_.$][A-Za-z0-9_$.]*):")
# directives that describe the symbol whose label follows
PREFIX = re.compile(r"^\s+\.(?:align|p2align|balign|globl|global|weak|local|hidden|protected|internal|type|size)\b")
SEC_SET = re.compile(r"^\s*\.(text|data|bss)\b(.*)$")
SUBSECTION = re.compile(r"^\s*\.subsection\s+(\S+)")
SEC_NAMED = re.compile(r"^\s*\.(section|pushsection)\s+(.*)$")
SEC_POP = re.compile(r"^\s*\.(popsection|previous)\b")
SEMI = re.compile(r'"(?:[^"\\]|\\.)*"|(;)')
LEAD_LABELS = re.compile(r"^\s*(?:[A-Za-z0-9_.$]+:\s*)+")


def statements(line):
    """The statements of one line: kernel macros write several on a line, separated by
    ";" (".pushsection x; .long 1b - .; .popsection"). Labels in front are taken off.
    A line that starts with "#" is a comment or a line marker."""
    if line.lstrip().startswith("#"):
        return []
    out, pos = [], 0
    for m in SEMI.finditer(line):
        if m.group(1):
            out.append(line[pos:m.start()])
            pos = m.end()
    out.append(line[pos:])
    return [LEAD_LABELS.sub("", x) for x in out if x.strip()]


def section_lines(line):
    """The arguments of every .section / .pushsection statement on the line."""
    return [m.group(2).strip() for m in map(SEC_NAMED.match, statements(line)) if m]
# "360:" at the start of a line or after ';', and "360b" / "360f" as a whole word
NUM_DEF = re.compile(r"(?:(?<=^)|(?<=[;\s]))(\d+):(?!:)", re.M)
# Why "$" may stand in front of a reference: "push $1b" is the address of label 1.
NUM_ANY = re.compile(r"(?:(?<=^)|(?<=[;\s]))(\d+)(:)(?!:)|(?<![A-Za-z0-9_.])(\d+)([bf])(?![A-Za-z0-9_$.])", re.M)
# Why "$" cannot start a name: on x86 it marks an immediate ("$.LC1", "$sym").
IDENT = re.compile(r"(?<![A-Za-z0-9_.])[A-Za-z_.][A-Za-z0-9_$.]*")
NAME_NUM = re.compile(r"[_.]\d+")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
# ".local x" + ".comm x,4,4": how GCC writes a static variable that starts as zero
COMM = re.compile(r"^\s*\.comm\s+([^,\s]+)\s*,")
ALIGN = re.compile(r"^\s*\.(?:align|p2align|balign)\b")
# Directives that put nothing into the section, do not move the place in it and do not
# change what later lines mean. A line without a label that is none of these (data,
# padding, an instruction, but also .set, .equ, .arch, .intel_syntax, .cfi_sections) is
# tied to its position; these are not.
NO_BYTES = re.compile(r"^\s*\.(?:file|loc|loc_mark_labels|addrsig|addrsig_sym|globl|global|weak|local|hidden"
                      r"|protected|internal|type|size|symver|weakref|build_version|gnu_attribute)\b")
IDENT_LINE = re.compile(r"^\s*\.ident\b")
# ".set NAME, VALUE" and its other spellings: SET_ANY counts every definition of NAME,
# ALIAS only those whose value is one other name.
SET_ANY = re.compile(r"^\s*\.(?:set|equ|equiv)\s+([^,\s]+)\s*,")
BLOCK = re.compile(r"^\s*\.(macro|endm|rept|irpc?|endr|if[a-z]*|endif)\b\s*(.*)$")
FIRST_WORD = re.compile(r"^\s*([\\A-Za-z_.$][A-Za-z0-9_$.]*)")
ASSIGN = re.compile(r"^\s*([A-Za-z_.$][A-Za-z0-9_$.]*)\s*==?(?!=)")
LCOMM = re.compile(r"^\s*\.lcomm\s+([^,\s]+)\s*,")
ALIAS = re.compile(r"^\s*\.(?:set|equ|equiv)\s+([A-Za-z_.][A-Za-z0-9_$.]*)\s*,\s*([A-Za-z_.][A-Za-z0-9_$.]*)\s*$")
# A distance between two places: "y - x", ". - x", "x - ."
DISTANCE = re.compile(r"(?:[A-Za-z_.][A-Za-z0-9_$.]*|\.)\s*-\s*(?:[A-Za-z_.][A-Za-z0-9_$.]*|\.)(?![0-9])")
# Sections that functions write entries into from inside their text and whose order of
# entries means nothing: the kernel finds an entry by the address it names or sorts the
# table before use (__ex_table, __jump_table, .static_call_sites, __mcount_loc), applies
# each entry on its own (.altinstructions), or the linker drops the section (.discard.*).
# Text, read-only data and data sections are in the list because that is where the
# compiler puts a function's cold part, its jump tables and its constants.
ENTRY_ORDER_FREE = re.compile(r"^(?:__bug_table|__ex_table|\.altinstructions|\.altinstr_replacement|\.altinstr_aux|__jump_table|\.smp_locks"
                              r"|\.static_call_sites|\.discard\..*|\.retpoline_sites|\.return_sites|\.call_sites|\.ibt_endbr_seal|\.cfi_sites"
                              r"|__patchable_function_entries|__mcount_loc|\.fixup|\.note\.GNU-stack|\.debug_.*"
                              r"|\.(?:text|rodata|data|bss|init\.text|exit\.text|ref\.text|noinstr\.text|init\.rodata|init\.data|exit\.data)(?:[. ].*)?)$")
# Sections in which the order of whole labelled pieces has no meaning: plain variables.
# Not in this list on purpose: everything the kernel or the linker reads as an array
# (.initcall*.init, .init.setup, __param, .modinfo, __ksymtab*, _ftrace_events, .ctors,
# .init_array, ...) and all text sections (file-level assembly can fall through).
DATA_ORDER_FREE = re.compile(r"^\.(?:rodata|data|bss|tdata|tbss|init\.data|init\.rodata|exit\.data|ref\.data|meminit\.data)(?:\.|$)")


SUB = re.compile(r" <sub [^>]*>$")


def section_name(where):
    """'.section .rodata.str1.1,"aMS",@progbits,1' -> '.rodata.str1.1'; '.text' -> '.text'.
    A subsection keeps its mark ('.text <sub 1>'). A section that shares its name with
    other sections (a comdat group, "unique") is named by its whole declaration."""
    sub = SUB.search(where)
    if sub:
        where = where[: sub.start()]
    if where.startswith(".section "):
        where = where[len(".section "):]
    where = where.strip()
    if re.search(r",\s*(?:comdat|unique)\b", where):
        # names in it are settled like names anywhere else (see names() in parse)
        name = re.sub(r"\s+", "", where)
    else:
        name = re.split(r"[,\s]", where, maxsplit=1)[0]
    return name + (sub.group(0) if sub else "")


def mask(name):
    return NAME_NUM.sub(lambda n: n.group(0)[0] + "#", name)


class Sections:
    """The section the assembler is in, with the stack that .pushsection uses."""

    def __init__(self):
        self.cur, self.prev, self.stack = ".text", ".text", []

    def feed(self, line):
        """Follows every section statement on the line. True if the line is nothing but
        one section directive."""
        parts = statements(line)
        hits = sum(self.one(x) for x in parts)
        return hits == 1 and len(parts) == 1 and not LEAD_LABELS.match(line)

    def one(self, line):
        m = SEC_SET.match(line)
        if m:
            # ".text 1": subsection 1 of .text, a place of its own
            sub = m.group(2).strip()
            self.prev, self.cur = self.cur, "." + m.group(1) + (f" <sub {sub}>" if sub not in ("", "0") else "")
            return True
        m = SUBSECTION.match(line)
        if m:
            base = SUB.sub("", self.cur)
            self.prev, self.cur = self.cur, base + (f" <sub {m.group(1)}>" if m.group(1) != "0" else "")
            return True
        m = SEC_NAMED.match(line)
        if m:
            if m.group(1) == "pushsection":
                self.stack.append((self.cur, self.prev))
            args = m.group(2).strip()
            # ".pushsection name, 1": the second field is a subsection number
            sub = re.match(r"^([^,\s]+)\s*,\s*(\d+)\s*(?:,|$)", args)
            self.prev, self.cur = self.cur, ".section " + args + (f" <sub {sub.group(2)}>" if sub and sub.group(2) != "0" else "")
            return True
        m = SEC_POP.match(line)
        if m:
            if m.group(1) == "popsection":
                if not self.stack:
                    raise ValueError(".popsection without .pushsection")
                self.cur, self.prev = self.stack.pop()
            else:
                self.cur, self.prev = self.prev, self.cur
            return True
        return False


PFE_ENTRY = re.compile(r"^\s+\.(?:quad|long|8byte|4byte|xword|dword|word)\s+\.L[A-Za-z0-9_$.]*\s*$")
PFE_LABEL = re.compile(r"^\.LPFE\d+:\s*$")
PFE_PAD = re.compile(r"^\s+nop\s*$")
HEAD_DIRECTIVE = re.compile(r"^\s+\.(?:align|p2align|balign|globl|global|weak|hidden|protected|internal|local)\b")
HEAD_MAX = 600


def function_head(lines, i):
    """If a function's lead-in starts at line i: (the index of its ".type NAME, @function"
    line, the same); else (None, the line that ruled it out). The lead-in may hold blank
    lines, alignment and symbol directives, section changes, and what
    -fpatchable-function-entry writes: one address of a compiler label while in the
    section __patchable_function_entries, the label .LPFE<n> on a line of its own, and
    "nop" lines after it. Anything else (another label, other data, a .size, an object's
    .type) means the lines belong to something else."""
    table, label = False, False
    end = min(len(lines), i + HEAD_MAX)
    for j in range(i, end):
        line = lines[j]
        if not line.strip():
            continue
        if TYPE_FUNC.match(line):
            return j, j
        m = SEC_NAMED.match(line)
        if m or SEC_SET.match(line) or SEC_POP.match(line):
            table = bool(m) and section_name(".section " + m.group(2)) == "__patchable_function_entries"
            label = False
            continue
        # Why only this label: hot/cold start and end labels (.LCOLDB3, .LHOTE3) look the
        # same in front of a function and behind the one before it; they stay pieces of
        # their own (empty ones).
        if PFE_LABEL.match(line):
            label = True
            continue
        if HEAD_DIRECTIVE.match(line):
            continue
        if (table and PFE_ENTRY.match(line)) or (label and PFE_PAD.match(line)):
            continue
        return None, j
    return None, end - 1


LEAD = "<lead> "
ASAN_LIST = re.compile(r"^\.LASAN\d+$")
ASAN_WORD = re.compile(r"^\s*\.quad\b")
DEBUG_LINE = re.compile(r"^\s*\.(?:loc|loc_mark_labels|file)\b")


# As in elfcmp.py: only the two kinds of generated name seen in such text; and not when an
# escape follows the digits (it could spell a letter).
STR_DIGITS = re.compile(r"(?<![A-Za-z0-9_])(__UNIQUE_ID_(?:[A-Za-z0-9_]*_)?|__compiletime_assert_)(\d+)(?![A-Za-z0-9_\\])")
TEXT_SECTION = re.compile(r"^\.rodata(?!\.cst)")
ASCII_LINE = re.compile(r'^(\s*)\.(ascii|string)\s+"((?:[^"\\]|\\.)*)"\s*$')


def parse(path, ordered=True, debug=True, strdigits=False):
    """ordered=False is only for the "shuffle" verdict: the lines of a function then count
    as a collection, also where a local function is named by its text.
    debug=False: see the top of this file."""
    # Why latin-1 and "\n" only: every byte must survive (a string constant may hold any
    # byte, and a carriage return is not a line end for the assembler).
    with open(path, encoding="latin-1", newline="\n") as f:
        raw = f.read().split("\n")
    if not debug:
        raw = [line for line in raw if not DEBUG_LINE.match(line)]
    if strdigits:
        # GCC cuts a long string into several .ascii lines, and the cut can fall inside
        # a generated name ("...__co" / "mpiletime_assert_1954..."). ".ascii A" followed
        # by ".ascii B" or ".string B" is the same bytes as one line with AB, so the
        # pieces are joined before the digits rule looks at them. Not joined: a piece
        # that ends in a short octal escape before a piece that starts with a digit
        # or in a hex escape before a hex digit (the join would read as another escape).
        joined = []
        for line in raw:
            m = ASCII_LINE.match(line)
            p = ASCII_LINE.match(joined[-1]) if joined else None
            cut_escape = (re.search(r"\\[0-7]{1,2}$", p.group(3)) and m.group(3)[:1].isdigit()) or \
                (re.search(r"\\[xX][0-9a-fA-F]*$", p.group(3)) and re.match(r"[0-9a-fA-F]", m.group(3))) if m and p else False
            if m and p and p.group(2) == "ascii" and not cut_escape:
                joined[-1] = f'{m.group(1)}.{m.group(2)}\t"{p.group(3)}{m.group(3)}"'
            else:
                joined.append(line)
        raw = joined
    # The compiler writes a section's flags and type only where the section is first used
    # (".section .text.unlikely,"ax",@progbits", later ".section .text.unlikely"), so
    # the long form moves when functions change places. Where a name has exactly one
    # long form in the file, the short form is read as that.
    longform = collections.defaultdict(set)
    for line in raw:
        for arg in section_lines(line):
            if re.search(r"[,\s]", arg):
                longform[section_name(".section " + arg)].add(arg)
    lines = []
    for line in raw:
        # only a line that is one whole section directive is rewritten
        m = re.match(r"^(\s+\.section\s+)(\S+)\s*$", line)
        if m and "," not in m.group(2) and len(longform.get(m.group(2), ())) == 1:
            line = m.group(1) + next(iter(longform[m.group(2)]))
        lines.append(line)
    # which names are local: defined as a label here, and not exported
    # (every statement of a line is looked at: ".pushsection .data; .globl x; .popsection")
    defined, exported, declared_local, common = set(), set(), set(), set()
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        defined.update(LABELS_ON_LINE.findall(STRING.sub('""', line)))
        for st in statements(line):
            m = COMM.match(st)
            if m:
                common.add(m.group(1))
            m = EXPORT.match(st)
            if m:
                exported.update(x.strip() for x in m.group(1).split(","))
            m = LOCAL.match(st)
            if m:
                declared_local.update(x.strip() for x in m.group(1).split(","))
    # ".comm x" without ".local x" is a global (common) symbol
    defined |= common
    exported |= common - declared_local
    local = {n for n in defined if n not in exported and not n.startswith(".L")}
    # Local aliases: ".set synw.91,synn.93". GCC writes one when it merges two identical
    # constant variables (or functions): the second name is set to the first. Such a
    # name is no label, so it is not in "local" above, and its counter digits would have
    # to match as they are. An alias is compared as its masked name standing for what it
    # is set to (see ident()); only if the name is set once, by exactly one other name,
    # is not also a label and is not exported. Anything else stays as it is spelled.
    setdefs, alias, in_secdecl = collections.Counter(), {}, set()
    # A setting inside a .macro, .rept, .irp(c) or .if block can run any number of
    # times (or none), so it counts as more than one; a macro that sets a name sets it
    # wherever it is invoked (macro_sets, used at the end of parse()).
    blocks, macro_sets, macro_calls = [], collections.defaultdict(set), collections.defaultdict(set)
    setvals, varying = collections.defaultdict(set), set()
    for line in lines:
        for arg in section_lines(line):
            in_secdecl.update(IDENT.findall(STRING.sub('""', arg)))
        for st in statements(line):
            b = BLOCK.match(st)
            if b:
                word = b.group(1)
                if word == "macro":
                    # Why lower case: GNU as matches macro names without regard to case
                    blocks.append(("macro", re.split(r"[\s,]+", (b.group(2) or "").strip())[0].lower()))
                elif word in ("rept", "irp", "irpc") or word.startswith("if"):
                    blocks.append((word, None))
                elif blocks and ((word == "endm" and blocks[-1][0] == "macro") or (word == "endr" and blocks[-1][0] in ("rept", "irp", "irpc"))
                                 or (word == "endif" and blocks[-1][0].startswith("if"))):
                    blocks.pop()
                # an end without its block changes nothing here; a block that is never
                # closed leaves every setting after it counted as more than one
                continue
            first = FIRST_WORD.match(st)
            for kind, name in blocks:
                if kind == "macro" and name and first:
                    macro_calls[name].add(first.group(1).lower())
            m = SET_ANY.match(st) or ASSIGN.match(st) or LCOMM.match(st)
            if not m:
                continue
            setdefs[m.group(1)] += 2 if blocks else 1
            setvals[m.group(1)].add(("lcomm " if LCOMM.match(st) else "") + st[m.end():].strip())
            if blocks:
                varying.add(m.group(1))
            for kind, name in blocks:
                if kind == "macro" and name:
                    macro_sets[name].add(m.group(1))
            m = ALIAS.match(st)
            if m and m.group(2) != ".":
                alias[m.group(1)] = m.group(2)
    # Why not a name that also names a section (or a group) somewhere: the section's
    # name must match as it is spelled. Why not a target that is set more than once:
    # the alias then takes the value the target has where the alias is set.
    alias = {a: b for a, b in alias.items()
             if setdefs[a] == 1 and a not in defined and a not in exported and not a.startswith(".L")
             and NAME_NUM.search(a) and b != a and a not in in_secdecl and setdefs[b] <= 1}
    # Names set more than once (".set x, 1" ... ".set x, 2") mean what the last
    # setting before each use says, so the pieces that set or use them must keep
    # their order, whatever section they are in (see the end of parse()).
    # A macro that invokes another one sets what that one sets (any depth).
    changed = True
    while changed:
        changed = False
        for mac, calls in macro_calls.items():
            for c in calls:
                if c.startswith("\\"):
                    # invoked through a parameter (".irp m,SETX" / "\m 1"): any macro
                    new = set().union(*macro_sets.values()) if macro_sets else set()
                else:
                    new = macro_sets.get(c, set())
                if not new <= macro_sets[mac]:
                    macro_sets[mac] |= new
                    changed = True
    macro_sets = {k: v for k, v in macro_sets.items() if v}
    reset = {n for n, k in setdefs.items() if k > 1}
    # ... except a name that every setting gives the same plain value: "k = 1" in many
    # functions means the same wherever it stands. Plain: one value, written outside
    # any block, that names neither the place (".") nor a numeric label nor a macro
    # parameter nor itself nor any name that is still in this set.
    def plain(n):
        if n in varying or len(setvals[n]) != 1:
            return False
        v = next(iter(setvals[n]))
        words = set(IDENT.findall(STRING.sub('""', v)))
        return not (v.startswith("lcomm ") or "\\" in v or "." in words or n in words or NUM_ANY.search(v) or words & reset)
    while True:
        drop = {n for n in reset if plain(n)}
        if not drop:
            break
        reset -= drop

    def calls_setter(st):
        """The names a statement sets by invoking a macro (any name any macro sets, if
        the macro is named through a parameter)."""
        w = FIRST_WORD.match(st)
        if not w or not macro_sets:
            return set()
        if w.group(1).startswith("\\"):
            return set().union(*macro_sets.values())
        return macro_sets.get(w.group(1).lower(), set())
    for a in alias:
        seen, x = {a}, alias[a]
        while x in alias:
            if x in seen:
                raise ValueError("local names set to each other in a circle")
            seen.add(x)
            x = alias[x]

    # 1. cut into pieces: ["func" | "item", section, label or function name, [lines]]
    pieces, sec, pending, pending_sec, cur, func = [], Sections(), [], None, None, None
    last = {}                            # section -> the piece that last put something there
    secdefs = set()                      # what .section lines say beyond the name
    head_to, no_head_to = -1, -1         # lead-in of a function: up to its .type line

    def flush():
        """Directives in front of a label that never came (section change, end of file)."""
        nonlocal pending
        if not pending:
            return
        if any(ALIGN.match(x) for x in pending) and pending_sec in last:
            last[pending_sec][3].extend(pending)        # padding after what came before
        else:
            pieces.append(["item", pending_sec if any(ALIGN.match(x) for x in pending) else "", "", pending])
        pending = []

    for i, line in enumerate(lines):
        for arg in section_lines(line):
            if re.search(r"[,\s]", arg):
                secdefs.add(re.sub(r"\s+", " ", arg))
        if func is not None:
            # A section change inside a function stays part of its text, but where the
            # assembler is afterwards matters for what follows the function.
            is_sec = sec.feed(line)
            if i <= head_to:
                # Why section lines at the very start of a lead-in are not kept as text:
                # the compiler writes them only when the piece before left another
                # section, so they depend on the neighbour. What counts is the section
                # the first real line is in, and that is written down instead.
                if not func[3] and (is_sec or not line.strip()):
                    continue
                if not func[3]:
                    func[3].append("<in " + section_name(sec.cur) + ">")
                func[3].append(line)
                if i == head_to:
                    func[1], func[2] = sec.cur, TYPE_FUNC.match(line).group(1)
                continue
            func[3].append(line)
            m = SIZE_OF.match(line)
            if m and m.group(1) == func[2]:
                pieces.append(func)
                last[func[1]] = last[sec.cur] = func
                func = None
            continue
        # Outside functions a line that starts with "#" is a comment or a line marker
        # ("#APP" / "#NO_APP" around file-level assembly): it puts nothing anywhere.
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if i > no_head_to and not pending:
            j, stop = function_head(lines, i)
            if j is None:
                no_head_to = stop
            else:
                # everything from here to the .type line is the function's lead-in
                head_to = j
                func = ["func", None, None, []]
                cur = None
                if not sec.feed(line):
                    func[3] += ["<in " + section_name(sec.cur) + ">", line]
                if i == j:
                    func[1], func[2] = sec.cur, TYPE_FUNC.match(line).group(1)
                continue
        m = TYPE_FUNC.match(line)
        if m:
            func = ["func", sec.cur, m.group(1), pending + [line]]
            pending, cur = [], None
            continue
        if sec.feed(line):
            flush()
            cur = None
            continue
        m = ANY_LABEL.match(line)
        if m:
            # Why the mark: "align, then label" places the variable; "label, then align"
            # pads it. Both would be the same lines of the piece otherwise.
            cur = ["item", sec.cur, m.group(1), [LEAD + x for x in pending] + ([line[m.end():].strip()] if line[m.end():].strip() else [])]
            pending = []
            pieces.append(cur)
            last[sec.cur] = cur
            continue
        m = COMM.match(line)
        if m:
            # a variable of its own, in .bss whatever section the assembler is in
            pieces.append(["item", ".bss", m.group(1), pending + [line.strip()]])
            pending, cur = [], None
            continue
        if PREFIX.match(line):
            if not pending:
                pending_sec = sec.cur
            pending.append(line.strip())
            cur = None
            continue
        if cur is not None:
            cur[3].append(line.strip())
            continue
        if IDENT_LINE.match(line):
            # goes into .comment, in the order written
            pieces.append(["item", ".comment", "", [line.strip()]])
            continue
        if NO_BYTES.match(line):
            # tied to no position and to no section (.file, .globl, ...)
            pieces.append(["item", "", "", [line.strip()]])
            continue
        # Data, padding or an instruction with no label in front: it follows whatever was
        # last put into this section, and is compared as a part of that piece.
        if pending and pending_sec != sec.cur:
            flush()
        cur = last.get(sec.cur)
        if cur is None:
            cur = last[sec.cur] = ["item", sec.cur, "", []]
            pieces.append(cur)
        cur[3].extend(pending + [line.strip()])
        pending = []
    if func is not None:
        raise ValueError("function without .size: " + str(func[2]))
    flush()
    # sections by name from here on
    for piece in pieces:
        piece[1] = section_name(piece[1]) if piece[1] else ""
    if not debug:
        # Why the flags are looked at: only a section that is not loaded can be "just
        # debug info". One whose flags are never written out is kept (not judged away).
        flags = collections.defaultdict(set)
        for x in secdefs:
            m = re.match(r'^([^,\s]+)\s*,\s*"([^"]*)"', x)
            if m:
                flags[m.group(1)].add(m.group(2))
        droppable = {n for n, f in flags.items() if n.startswith(".debug_") and all("a" not in v for v in f)}
        # A setting (".set x, 2") is no debug info wherever it is written: a section
        # that holds one is compared like any other.
        droppable -= {x[1] for x in pieces if any(SET_ANY.match(st) or ASSIGN.match(st) or LCOMM.match(st) or calls_setter(st)
                                                  for line in x[3] for st in statements(line.replace(LEAD, "", 1)))}
        pieces = [x for x in pieces if x[1] not in droppable]
        secdefs = {x for x in secdefs if re.split(r"[,\s]", x, maxsplit=1)[0] not in droppable}

    # 2. names that are compared by what they stand for, not by how they are spelled:
    #    - a compiler label inside a function: its position among that function's labels;
    #    - a compiler label outside functions, and a local symbol with counter digits in
    #      its name: the text of its piece. Why the text and not just the masked name:
    #      two local functions handler_1 and handler_2 must not become interchangeable.
    local_counter = {n for n in local if NAME_NUM.search(n)}
    by_content = {}                      # name -> piece
    inside = {}                          # .L label defined in a function -> (function name, position)
    for piece in pieces:
        kind, _, name, body = piece
        if kind == "func":
            n = 0
            for line in body:
                m = LABEL_DEF.match(line)
                if m:
                    inside[m.group(1)] = (name, n)
                    n += 1
        if name and (name.startswith(".L") or name in local_counter):
            by_content[name] = piece
    def self_name(name):
        # a compiler label has no name worth keeping; a local symbol keeps its masked one
        return "<self>" if name.startswith(".L") else mask(name)

    canon = {name: self_name(name) + ":?" for name in by_content}

    mark = [None]                        # the name whose uses are being looked at

    def ident(word, me):
        if word == mark[0]:
            return "<this>"
        if word == me:
            return self_name(word)
        if word in inside:
            f, n = inside[word]
            return f"<{self_name(f) if f == me else canon.get(f, f)}#{n}>"
        if word in alias:
            # its own masked name, and what it stands for (no circles: checked above)
            return mask(word) + "=" + ident(alias[word], me)
        return canon.get(word, word)

    def string_names(tok):
        """The local symbol or compiler label a string constant spells, or None."""
        body = tok[1:-1]
        if body in local_counter:
            return body
        if body.startswith("*") and (body[1:] in by_content or body[1:] in inside):
            return body[1:]
        return None

    def string(tok, me):
        """A string constant stays as it is, except where it spells a local symbol whose
        name carries counter digits, or "*" and a compiler label: the address sanitizer
        stores the names of the variables it guards. Then it is that name, settled."""
        named = string_names(tok)
        if named:
            return ('"*' if tok.startswith('"*') else '"') + "<name of " + ident(named, me) + '>"'
        if strdigits and in_text[0]:
            # the text of a macro expansion: digits at the end of a generated name,
            # as many as there were (see the top of this file). The stand-in is a NUL
            # character, which no string in an assembly file holds as such.
            return STR_DIGITS.sub(lambda m: m.group(1) + "\0" * len(m.group(2)), tok)
        return tok

    def names(text, me):
        """Everything outside string constants, with names replaced as described."""
        out, pos = [], 0
        for m in STRING.finditer(text):
            out.append(IDENT.sub(lambda w: ident(w.group(0), me), text[pos:m.start()]))
            out.append(string(m.group(0), me))
            pos = m.end()
        out.append(IDENT.sub(lambda w: ident(w.group(0), me), text[pos:]))
        return "".join(out)

    def numbers(text):
        """Numeric local labels ("360:", "360b", "360f") by what they point at. Every
        definition is a label of its own, however often the number is used again; "Nb" is
        the nearest definition of N before the reference, "Nf" the nearest after it. So
        each definition gets its position among the definitions of the piece, and each
        reference the position of the definition it means. Why not the number itself:
        kernel macros take it from __COUNTER__, and two files can number the same labels
        so that they collide with another label in one file and not in the other. A
        reference to a label that is not defined in this piece is left as it is."""
        # outside string constants only: "CPU 0: bad" holds no label
        spans, at = [], 0
        for m in STRING.finditer(text):
            spans.append((at, m.start()))
            at = m.end()
        spans.append((at, len(text)))
        toks = [m for a, b in spans for m in NUM_ANY.finditer(text, a, b)]
        defs = [(k, m.group(1)) for k, m in enumerate(toks) if m.group(1) is not None]
        index = {k: n for n, (k, _) in enumerate(defs)}

        def target(k, num, kind):
            if kind == "b":
                hits = [d for d, n in defs if n == num and d < k]
                return hits[-1] if hits else None
            hits = [d for d, n in defs if n == num and d > k]
            return hits[0] if hits else None

        out, pos = [], 0
        for k, m in enumerate(toks):
            out.append(text[pos:m.start()])
            if m.group(1) is not None:
                out.append(f"<d{index[k]}>:")
            else:
                d = target(k, m.group(3), m.group(4))
                if d is None:
                    cross.append(m.group(0))
                out.append(m.group(0) if d is None else f"<d{index[d]}>{m.group(4)}")
            pos = m.end()
        out.append(text[pos:])
        return "".join(out)

    cross = []                           # references to numeric labels of another piece
    in_text = [False]                    # the piece being read is data in a read-only data section

    def read_only_text(where):
        """A read-only data section by its NAME and its FLAGS, as elfcmp.strict_equiv has
        it for objects: every .section line that gives flags for this name must say
        "a" and neither "w" nor "x" (a variable put into ".rodata.x" by an attribute is
        writable if it is not const). A name that never comes with flags counts only
        if it is ".rodata" itself, the assembler's own read-only section."""
        if not TEXT_SECTION.match(where):
            return False
        forms = longform.get(where, ())
        if not forms:
            return where == ".rodata"
        for arg in forms:
            m = re.search(r',\s*"([^"]*)"', arg)
            if not m or "a" not in m.group(1) or "w" in m.group(1) or "x" in m.group(1):
                return False
        return True

    def text_of(piece):
        kind, where, name, body = piece
        # the digits rule is for string constants in read-only data only: not in
        # writable data, not in .init.data, not inside a function's text
        # ... and a tracepoint's format string, which is a writable array (.data)
        in_text[0] = kind == "item" and (read_only_text(where) or (where == ".data" and name.startswith("print_fmt_")))
        label = (name + ":\n") if kind == "item" and name and not (body and COMM.match("\t" + body[-1])) else ""
        text = numbers(names(label + "\n".join(body), name))
        if kind == "func" and not ordered:
            text = "\n".join(sorted(text.split("\n")))
        if kind == "item" and ASAN_LIST.match(name):
            # records of eight words, one for each guarded variable: a collection
            lines = text.split("\n")
            first = next((k for k, x in enumerate(lines) if ASAN_WORD.match(x)), len(lines))
            words, rest = lines[first:], lines[:first]
            # nothing but words from the first word on, and no word before the label
            if words and len(words) % 8 == 0 and all(ASAN_WORD.match(x) for x in words):
                recs = sorted("\n".join(words[k:k + 8]) for k in range(0, len(words), 8))
                text = "\n".join(rest + recs)
        return names(where, name) + "\n" + text

    # names by content can name each other: settle level by level
    def grouping():
        g = collections.defaultdict(list)
        for name, value in canon.items():
            g[value].append(name)
        return frozenset(frozenset(v) for v in g.values())

    before = None
    moving = set()
    for _ in range(64):
        before = grouping()
        # all new values from the old ones, then all at once: the result must not depend
        # on the order in which the file happens to define the names
        # Why the "h": a value that happens to be all digits with a "b" or "f" at the end
        # ("926687328316078b") would read as a reference to a numeric label.
        new = {name: self_name(name) + ":h" + hashlib.sha1(text_of(piece).encode("latin-1", "replace")).hexdigest()[:16]
               for name, piece in by_content.items()}
        moving = {name for name in new if new[name] != canon[name]}
        canon.update(new)
        if not moving:
            break
    else:
        # Names that refer to each other in a circle (two local variables that point at
        # each other) never stop changing. What matters is which names ended up alike:
        # if that has stopped changing, the values after this fixed number of rounds
        # are as good as settled ones (two files with the same structure went through
        # the same rounds); if not, give up. And every name that is still changing must
        # have a value of its own: rounds like these cannot tell two rings of three alike
        # variables from one ring of six, so alike names in a circle are not judged.
        if grouping() != before:
            raise ValueError("local names that refer to each other in a circle")
        seen = collections.Counter(canon[name] for name in moving)
        if any(v > 1 for v in seen.values()):
            raise ValueError("alike local names that refer to each other in a circle")

    # Several local names with the same text (two counters that start at 0, two empty
    # lock keys) would be interchangeable now. Tell them apart by their uses: for each,
    # the texts of the pieces that mention it, with that one name marked. One round, with
    # the names as settled above, so it cannot run in circles; it only ever splits.
    groups = collections.Counter(canon.values())
    multi = [n for n in by_content if groups[canon[n]] > 1]
    if multi:
        words = []
        for piece in pieces:
            whole = piece[1] + "\n" + piece[2] + "\n" + "\n".join(piece[3])
            # a string that spells a name (see string()) is a use of that name
            spelled = {string_names(t) for t in STRING.findall(whole)} - {None}
            w = set(IDENT.findall(STRING.sub('""', whole))) | spelled
            # a use of an alias is a use of what it stands for
            for x in [y for y in w if y in alias]:
                while x in alias:
                    x = alias[x]
                    w.add(x)
            words.append(w)
        sig = {}
        for n in multi:
            uses = []
            mark[0] = n
            for piece, w in zip(pieces, words):
                if n in w and piece is not by_content[n]:
                    uses.append(hashlib.sha1(text_of(piece).encode("latin-1", "replace")).hexdigest())
            mark[0] = None
            sig[n] = hashlib.sha1("\n".join(sorted(uses)).encode()).hexdigest()[:16]
        for n in multi:
            canon[n] += "/u" + sig[n]

    # A section's declaration can name a symbol (a group's name, the function a table
    # entry belongs to): local names and compiler labels in it are settled like anywhere
    # else, a global name must match as it is.
    secdefs = {names(x, None) for x in secdefs}
    fset, iset, iseq = collections.Counter(), collections.Counter(), collections.defaultdict(list)
    keys = [(canon.get(x[2], x[2]), names(x[1], x[2]), text_of(x)) for x in pieces]
    by_sec = collections.defaultdict(list)       # section -> indexes of its pieces, in order
    for n, piece in enumerate(pieces):
        by_sec[piece[1]].append(n)
    after = {}                                   # index of a piece -> index of the next one in its section
    for idx in by_sec.values():
        for a, b in zip(idx, idx[1:]):
            after[a] = b
    strict = set()                               # plain data sections that must keep their order after all
    fseq = collections.defaultdict(list)         # section -> the functions that write to it, in order
    for n, piece in enumerate(pieces):
        kind, where, name, body = piece
        key = keys[n]
        if kind == "func":
            fset[key] += 1
            seen = set()
            st = Sections()
            for line in body:
                before = st.cur
                st.feed(line)
                if st.cur != before:
                    to = section_name(st.cur)
                    if to not in seen and not ENTRY_ORDER_FREE.match(to):
                        seen.add(to)
                        fseq[to].append(key)
            continue
        iset[key] += 1
        # Why the function that follows: code written at file level can run into it.
        # An empty compiler label puts nothing there, so it cannot.
        nxt = after.get(n)
        empty_label = name.startswith(".L") and not body
        tie = keys[nxt] if nxt is not None and pieces[nxt][0] == "func" and not empty_label else None
        iseq[where].append((key, tie))
        if DATA_ORDER_FREE.match(where) and any(DISTANCE.search(STRING.sub('""', x)) for x in body
                                                if not x.replace(LEAD, "", 1).lstrip().startswith((".size", ".type"))):
            strict.add(where)
    # name set more than once -> the pieces that set or use it, in the order written
    setseq = collections.defaultdict(list)
    if reset:
        for n, piece in enumerate(pieces):
            whole = piece[2] + "\n" + "\n".join(piece[3])
            said = set(IDENT.findall(STRING.sub('""', whole)))
            # invoking a macro that sets names is a setting of those names
            for line in piece[3]:
                for st in statements(line.replace(LEAD, "", 1)):
                    said |= calls_setter(st)
            for name in sorted(reset & said):
                setseq[name].append(keys[n])
    return fset, iset, (iseq, strict, fseq, dict(setseq)), (raw, secdefs, bool(cross))


def compare(path_a, path_b, ordered, debug=True, strdigits=False):
    """("same" | "equal" | "differ", reason, names of the functions whose text differs)"""
    fa, ia, qa, la = parse(path_a, ordered, debug, strdigits)
    fb, ib, qb, lb = parse(path_b, ordered, debug, strdigits)
    if la[0] == lb[0]:
        return "same", "", []
    if la[2] or lb[2]:
        return "differ", "a piece refers to a numeric label that another piece defines", []
    if la[1] != lb[1]:
        return "differ", "a section is declared differently: " + " | ".join(sorted(la[1] ^ lb[1])[:2]), []
    if ia != ib:
        d = list((ia - ib).keys()) + list((ib - ia).keys())
        lab, sec, body = d[0]
        return "differ", f"outside functions, in {sec!r}: {lab or body[:80]!r}", []
    (sa, stricta, wa, ra), (sb, strictb, wb, rb) = qa, qb
    if ra != rb:
        name = sorted(set(ra) ^ set(rb) or {k for k in ra if ra[k] != rb.get(k)})[0]
        return "differ", f"pieces that set or use {name}, which is set more than once, are in another order", []
    for name in sorted(sa):
        free = DATA_ORDER_FREE.match(name) and name not in stricta and name not in strictb
        if name and not free and sa[name] != sb.get(name):
            return "differ", f"pieces in another order in section {name}", []
    for name in sorted(set(wa) | set(wb)):
        if wa.get(name) != wb.get(name):
            return "differ", f"functions that write to section {name} are in another order", []
    if fa != fb:
        base = lambda k: k[0].split(":")[0]  # noqa: E731  (a local function's name without the hash of its text)
        na = collections.Counter((base(k), k[1]) for k in fa.elements())
        nb = collections.Counter((base(k), k[1]) for k in fb.elements())
        if na != nb:
            return "differ", "functions only in one file, or in another section: " + " ".join(sorted(k[0] for k in (na - nb) + (nb - na))[:5]), []
        bad = sorted({base(k) for k in (fa - fb)} | {base(k) for k in (fb - fa)})
        return "differ", "function text differs: " + " ".join(bad[:5]), bad
    return "equal", "", []


def asm_equal(path_a, path_b, debug=True, strdigits=False):
    """("same" | "reorder", "") or ("shuffle", functions) or ("differ", reason).
    strdigits: inside string constants, the digits at the end of a generated name
    ("__UNIQUE_ID_x__1449", "__compiletime_assert_1451") may differ, as many digits in
    one file as in the other. objcmp.py reports what needed it as "reorder-str"."""
    try:
        verdict, why, bad = compare(path_a, path_b, True, debug, strdigits)
        if verdict == "same":
            return "same", ""
        if verdict == "equal":
            return "reorder", ""
        # the same lines in every function, in another order?
        if compare(path_a, path_b, False, debug, strdigits)[0] == "equal":
            return "shuffle", " ".join(bad[:8]) if bad else why
        return "differ", why
    except (OSError, ValueError) as e:
        return "differ", str(e)


if __name__ == "__main__":
    files = [x for x in sys.argv[1:] if x != "--no-debug"]
    verdict, why = asm_equal(files[0], files[1], debug="--no-debug" not in sys.argv)
    print(verdict if not why else f"{verdict}: {why}")
    sys.exit(0 if verdict in ("same", "reorder") else 1)
