"""Derived module headers: put the fact at the point of reading (#428).

🔴 THIS EXISTS BECAUSE OF A MEASUREMENT, NOT A HUNCH. Over 132 agent
transcripts on a pinned tree, `read` fired in 132/132 runs with a median of 9.5
calls BEFORE the first edit, while `archy` fired in 84/132 with a median of
**zero** before it. On `archy-02` alone the model ran archy 22.5 times per cell
and essentially all of it after the design decision was already made. Every
archy surface is pull, and three separate pushes measured against that corpus
returned 0 of 89, 0 of 24 and 0 of 38.

`read` is the only channel that fires in the phase where the gaps are, and archy
does not own that tool. It owns what is in the file.

**Every field is DERIVED, never hand-authored.** That is the whole design and
the only thing that makes the intervention measurable: if the text comes from
the tree, what changed is *delivery* (the fact moved to where it is read) and
not *content* (a new fact the model could not otherwise have had). A
hand-written header would test a different question, and would rot, which is
what `--check` exists to prevent.

What a header does NOT claim: that any of this helps. The arm that answers that
runs on the local rig, and a prior seeding arm on this card set LOST to its
control. `docs/WHAT_DIDNT_WORK.md` gets the result either way.

CLI-only ON PURPOSE, and for a stronger reason than `brief` (#427). Two:
`--write` MUTATES source, which is not something an agent should reach through a
tool call; and the entire claim is that the fact arrives through `read` rather
than through an archy invocation, so an MCP tool that hands the same block to a
model that asked for it would be testing the pull surface that already returned
0 of 89, 0 of 24 and 0 of 38. #431 records the reopen path.

archy:owns        ModuleHeader, apply_header, compute_headers, existing_block,
                  render_header, split_block
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import accumulate
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator

from archy.conventions_collect import censused_modules
from archy.conventions_models import ConventionsReport, Gate, SurfaceFamily
from archy.graph_models import Module
from archy.source_files import parse_python, read_source

MARKER = "archy:"

# Field order is the order a reader needs them, not alphabetical: what does this
# module own, what moves with it, and does a finding here fail a build.
_FIELDS = ("owns", "mirrored-by", "gates")
# Every label is padded to one column, so the three fields line up.
_LABEL_WIDTH = max(len(field) for field in _FIELDS) + len(MARKER) + 1
_LABELS = tuple(f"{MARKER}{field}".ljust(_LABEL_WIDTH) for field in _FIELDS)
# The longest label is padded by one space, which a sentence also has after its
# first word, so that field is told from prose by what `_mirror_lines` writes.
_MIRRORED_VALUE = re.compile(r"\S+ (-> |also in )")


class ModuleHeader(BaseModel):
    """One module's derived header, before it is rendered or written."""

    model_config = ConfigDict(frozen=True)

    module: str
    path: str
    owns: tuple[str, ...] = ()
    mirrored_by: tuple[str, ...] = ()
    gates: tuple[str, ...] = ()

    @field_validator("mirrored_by")
    @classmethod
    def _mirrored_as_written(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """A value the reader would not know for a field could never be replaced."""
        for value in values:
            if not _MIRRORED_VALUE.match(value):
                raise ValueError(f"not `name -> modules` or `name also in modules`: {value!r}")
        return values

    def is_empty(self) -> bool:
        """Nothing derived means nothing to say.

        A header emitted for every module including the ones with no owned
        symbols, no mirrors and no gates is the "line printed on every clean
        run" failure: a reader learns to skip the block, and then skips it on
        the module where it mattered.
        """
        return not (self.owns or self.mirrored_by or self.gates)


def _try_parse(source: str) -> ast.Module | None:
    """Parse, or None on a syntax error every caller here tolerates.

    A module archy cannot parse gets no header rather than an exception: the
    command runs over a whole tree, and one unparseable file should not stop the
    other seventy-five from being written.
    """
    try:
        return parse_python(source)
    except SyntaxError:
        return None


def _public_top_level(tree: ast.Module | None) -> tuple[str, ...]:
    if tree is None:
        return ()
    out = [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        and not node.name.startswith("_")
    ]
    return tuple(sorted(out))


def _read_for_census(path: Path) -> str | None:
    """The module's text as far as it can be decoded, or None if it cannot be opened."""
    try:
        raw = read_source(path)
    except OSError:
        # Gone, not a file, or not openable: nothing to derive a header from.
        return None
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    except (SyntaxError, ValueError):
        encoding = "utf-8"  # broken cookie: keep the tolerant read below (#649)
    try:
        return raw.decode(encoding)
    except (LookupError, UnicodeDecodeError):
        # Bytes that do not match their cookie still get a header, via the
        # tolerant decode this read site has always used (#649).
        return raw.decode("utf-8", errors="replace")


def _mirror_lines(family: SurfaceFamily) -> Iterator[tuple[str, str]]:
    """The `(module, mirrored-by line)` pairs one surface family contributes."""
    # `consumer` is the shape that matters here: one definition several modules
    # import. `helper` families are within a module that already moves together
    # by name, so they contribute nothing.
    if family.kind == "consumer":
        yield family.module, f"{family.stem} -> {', '.join(family.surfaces)}"
    elif family.kind == "mirrored":
        for surface in family.surfaces:
            others = ", ".join(s for s in family.surfaces if s != surface)
            yield surface, f"{family.stem} also in {others}"


def _gate_label(gate: Gate) -> str:
    label = f"exit {gate.code}" if gate.code is not None else "non-zero exit"
    return f"{label} ({gate.control})" if gate.control else label


def _grouped(pairs: Iterable[tuple[str, str]]) -> dict[str, tuple[str, ...]]:
    """Lines per module, deduplicated and sorted."""
    found: defaultdict[str, set[str]] = defaultdict(set)
    for module, line in pairs:
        found[module].add(line)
    return {module: tuple(sorted(lines)) for module, lines in found.items()}


def _censused_paths(modules: Iterable[Module], root: Path, include_tests: bool) -> dict[str, Path]:
    """Where each module the census looked at lives.

    Only where the census looked. Writing a derived block into a module the
    census set aside states a fact about a population it never measured, and
    on this repository that was 143 modules written from a census of 79.
    """
    discovered = list(modules)
    censused = censused_modules((m.qualname for m in discovered), include_tests=include_tests)
    return {
        m.qualname: m.path.resolve()
        for m in discovered
        # A link's target outside the project is read, never written to (#1575).
        if m.qualname in censused and not (m.linked and not m.path.resolve().is_relative_to(root))
    }


def compute_headers(
    report: ConventionsReport,
    root: Path,
    modules: Iterable[Module],
    *,
    include_tests: bool = False,
) -> tuple[ModuleHeader, ...]:
    """Derive one header per scanned module from what `conventions` already computed.

    Takes the report rather than recomputing it, so the header can never
    disagree with what `archy conventions` prints: one census, two renderings.

    `modules` comes from `discover_modules`, which is the only thing that knows
    where a dotted name actually lives. Reconstructing the path from the name
    was the first cut and it was wrong twice over: it cannot see a `src/` layout,
    and an empty name resolved to the project root.
    """
    # `discover_modules` returns absolute paths while `root` is whatever the
    # user typed, commonly `.`, so the two have to be reconciled before either
    # is used as a key or printed as a relative path.
    root = root.resolve()
    paths = _censused_paths(modules, root, include_tests)
    mirrors = _grouped(pair for family in report.surfaces for pair in _mirror_lines(family))
    gates = _grouped((gate.module, _gate_label(gate)) for gate in report.gates)

    headers: list[ModuleHeader] = []
    for module, path in sorted(paths.items()):
        source = _read_for_census(path)
        if source is None:
            continue  # the caller names it; a header cannot be derived unread
        tree = _try_parse(source)
        header = ModuleHeader(
            module=module,
            path=str(path.relative_to(root)) if path.is_relative_to(root) else str(path),
            owns=_public_top_level(tree),
            mirrored_by=mirrors.get(module, ()),
            gates=gates.get(module, ()),
        )
        # An empty header is kept when the file still carries a block: nothing is
        # derived for it any more, so the block is stale, and dropping it here let
        # `--check` pass a block naming a module that no longer exists (#1138).
        # `render_header` gives "" for it, which `--write` takes as "remove".
        if not header.is_empty() or _block_in(tree) is not None:
            headers.append(header)
    return tuple(headers)


def _wrap_field(head: str, body: str, width: int) -> list[str]:
    """One field's lines, comma-separated values wrapped to `width`."""
    # Wrap continuations under the value column, never under the label, so a
    # long list still reads as one field.
    indent = " " * len(head)
    lines: list[str] = []
    while len(head) + len(body) > width and ", " in body:
        cut = body.rfind(", ", 0, width - len(head))
        if cut <= 0:
            break
        lines.append(f"{head}{body[:cut]},")
        head = indent
        body = body[cut + 2 :]
    lines.append(f"{head}{body}")
    return lines


def render_header(header: ModuleHeader, *, width: int = 88) -> str:
    """The block as it appears in the file, without the docstring quotes.

    Fixed-width label column so the three fields line up under each other: this
    is read in a source file next to code, not in a terminal.
    """
    fields = zip(_LABELS, (header.owns, header.mirrored_by, header.gates), strict=True)
    return "\n".join(
        line
        for label, values in fields
        if values
        for line in _wrap_field(label, ", ".join(values), width)
    )


def _physical_lines(source: str) -> list[str]:
    """Lines as Python numbers them, ends kept.

    `str.splitlines` also breaks on form feed and U+2028, which `ast` and
    `tokenize` do not, so positions taken from them would land elsewhere.
    """
    return list(io.StringIO(source, newline=""))


def _is_string_statement(node: ast.stmt) -> bool:
    if not isinstance(node, ast.Expr):
        return False
    return isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _docstring_span(source: str) -> tuple[int, int] | None:
    """Character span of the module docstring's body, or None if there is none."""
    tree = _try_parse(source)
    if tree is None or not tree.body:
        return None
    first = tree.body[0]
    if not _is_string_statement(first):
        return None
    lines = _physical_lines(source)
    start = sum(len(x) for x in lines[: first.lineno - 1])
    end = sum(len(x) for x in lines[: (first.end_lineno or first.lineno)])
    return start, end


def existing_block(source: str) -> str | None:
    """The archy block already in this file's docstring, if any.

    Reads the docstring VALUE through the AST rather than slicing the raw text.
    Slicing looked equivalent and was not: on a module whose docstring is only
    the block, the opening quotes sit on the same line as the first field, so a
    line filter for the marker missed it and `--check` called a file stale
    immediately after writing it.
    """
    return _block_in(_try_parse(source))


def _block_in(tree: ast.Module | None) -> str | None:
    """`existing_block` of an already parsed module."""
    if tree is None:
        return None
    doc = ast.get_docstring(tree, clean=False)
    if doc is None:
        return None

    kept, _ = split_block(doc)
    return "\n".join(kept) if kept else None


def _is_header_field_line(line: str) -> bool:
    """Whether `line` is a field line as `render_header` writes one.

    The label in column zero, padded to the shared column, then a value. A
    sentence that begins `archy:owns is the field that ...` is prose: one space
    after the name is not the padding, and `--write` once deleted such a
    sentence for matching the name alone (#1864). An indented example is prose
    too.
    """
    owns, mirrored_by, gates = _LABELS
    value = line[_LABEL_WIDTH:]
    if line.startswith(mirrored_by):
        return _MIRRORED_VALUE.match(value) is not None
    return line.startswith((owns, gates)) and value[:1].strip() != ""


def _is_continuation(line: str) -> bool:
    """Whether a line under a marker line is a wrapped part of the same field."""
    # A space or tab, which is all `render_header` indents with. `isspace` also
    # takes a form feed or U+2028, and a human's line starting with one would be
    # dropped as part of the block.
    return line.startswith((" ", "\t")) and bool(line.strip())


def _in_block(line: str, *, may_wrap: bool) -> bool:
    """A field line, or the continuation of one that ended mid-list."""
    return _is_header_field_line(line) or (may_wrap and _is_continuation(line))


def split_block(doc: str) -> tuple[list[str], list[str]]:
    """Separate a docstring into (archy block lines, everything else).

    🔴 THE BLOCK IS CONTIGUOUS LINES, NOT MARKER-PREFIXED LINES, and ONE
    function has to own that definition. `render_header` wraps whenever a field
    exceeds the width, which on real modules is the common case, so a
    continuation line belongs to the block while starting with a space rather
    than the marker.

    Both readers of a docstring need the same answer and they diverged once
    already, in opposite directions: `--check` compared against marker lines
    only and called every wrapped header stale the instant `--write` produced
    it, and `apply_header` stripped marker lines only, leaving orphaned
    continuations behind as "prose" so a SECOND write corrupted the docstring
    it was meant to refresh. Two functions answering "which lines are the
    block" is the bug, not the duplication.
    """
    block: list[str] = []
    prose: list[str] = []
    may_wrap = False
    # Not `splitlines`: a form feed or U+2028 inside the prose is not a line end,
    # and rejoining on one would rewrite what a human wrote.
    for line in doc.removesuffix("\n").split("\n") if doc else []:
        if _in_block(line, may_wrap=may_wrap):
            block.append(line.rstrip())
            # _wrap_field breaks only after a comma. Indented prose can
            # immediately follow the last value without a blank separator.
            may_wrap = block[-1].endswith(",")
        else:
            may_wrap = False
            prose.append(line)
    return block, prose


_LAYOUT_TOKENS = (
    tokenize.NEWLINE,
    tokenize.NL,
    tokenize.COMMENT,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.ENDMARKER,
)


def _preamble_end(source: str) -> int:
    """Offset of the first line that is neither blank nor a comment."""
    offset = 0
    for line in io.StringIO(source, newline=""):
        if line.strip() and not line.lstrip().startswith("#"):
            break
        offset += len(line)
    return offset


def _with_new_docstring(source: str, block: str) -> str:
    """`source`, which has no docstring, with one holding only `block`."""
    # A shebang and encoding cookie depend on their physical line numbers.
    offset = _preamble_end(source)
    preamble, rest = source[:offset], source[offset:]
    if preamble and not preamble.endswith(("\n", "\r")):
        preamble += "\n"
    header = f'"""{block}\n"""\n'
    return preamble + header + ("\n" + rest if rest else "")


def _significant_tokens(doc: str) -> list[tokenize.TokenInfo]:
    """The tokens of `doc` that are neither layout nor parentheses."""
    tokens: list[tokenize.TokenInfo] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(doc).readline):
            if token.type not in _LAYOUT_TOKENS and token.string not in ("(", ")"):
                tokens.append(token)
    except tokenize.TokenError:
        # The span covers whole lines: a statement after `;` can start here
        # and finish outside it, even though the module itself parses. The
        # tokens read before that point are all this needs.
        pass
    return tokens


def _docstring_literal(doc: str) -> tokenize.TokenInfo:
    """The one string literal that is the docstring, or ValueError."""
    # A second string right after the first is implicit concatenation: the
    # docstring has no single literal to rewrite. Anything else after it
    # (`"""doc"""; import os`) sits outside the literal and is kept.
    tokens = _significant_tokens(doc)
    kinds = [token.type for token in tokens[:2]]
    if kinds[:1] != [tokenize.STRING] or kinds[1:] == [tokenize.STRING]:
        raise ValueError("docstring must be a single string literal")
    return tokens[0]


def _token_span(doc: str, token: tokenize.TokenInfo) -> tuple[int, int]:
    """Character offsets of `token` within `doc`."""
    line_starts = list(accumulate(map(len, _physical_lines(doc)), initial=0))
    begin, finish = (line_starts[row - 1] + column for row, column in (token.start, token.end))
    return begin, finish


def _human_prose(body: str) -> str:
    """A docstring body without its archy block and trailing blank lines."""
    _, lines = split_block(body)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _rebuilt_literal(literal: str, block: str) -> str:
    """`literal` with `block` in place of whatever archy block it held."""
    # Keep the spelling of escapes and the prefix: evaluating and re-encoding
    # the value would rewrite human prose even when it means the same thing.
    unprefixed = literal.lstrip("rRuU")
    prefix = literal[: len(literal) - len(unprefixed)]
    quote = unprefixed[0] * 3
    width = 3 if unprefixed.startswith(quote) else 1
    prose = _human_prose(unprefixed[width:-width])
    if not prose and not block:
        raise ValueError("the docstring holds only a stale archy block; delete it by hand")
    # With no prose, the shape the no-docstring branch writes, so the next run
    # finds nothing to change.
    body = "\n\n".join(part for part in (prose, block) if part)
    return f"{prefix}{quote}{body}\n{quote}"


def apply_header(source: str, block: str) -> str:
    """Put `block` at the end of the module docstring, replacing any block already there.

    Appending to the existing docstring rather than replacing it: the prose a
    human wrote about the module is the part archy cannot derive, and a
    generator that deletes it would be trading the fact it can compute for one
    it cannot.

    An empty `block` removes the block and keeps the prose. Raises ValueError when
    the docstring is not a single string literal that can hold the block without
    discarding source text, and when removing the block would leave no docstring.
    """
    span = _docstring_span(source)
    if span is None:
        # With no block either, there is nothing to say and nowhere it was said.
        return _with_new_docstring(source, block) if block else source

    start, end = span
    doc = source[start:end]
    token = _docstring_literal(doc)
    # Splice at the token's own position, not at the first match of its text:
    # a comment on the lines before it can hold the same characters.
    begin, finish = _token_span(doc, token)
    rebuilt = _rebuilt_literal(token.string, block)
    return source[: start + begin] + rebuilt + source[start + finish :]
