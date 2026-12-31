"""Property tests for the derived module headers: rendering, splicing, writing, checking.

The oracle is what was generated: the lines a human wrote, the values each header
field was given, and the file's other code. `split_block` is never used to decide
what should have been kept.
"""

from __future__ import annotations

import ast
import tempfile
from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.cli import main
from archy.header_files import header_is_current, read_source, rewritten
from archy.headers import ModuleHeader, apply_header, existing_block, render_header
from tests.hegel_support import SYMBOLS, hegel_test, projects

FIELDS = ("owns", "mirrored-by", "gates")

# Lines a human might write that look like, but are not, a derived field.
HUMAN = (
    "Prose about the module.",
    "Second line, ending in a comma,",
    "archy: a tool this module talks about",
    "    archy:owns an indented example",
    "  indented continuation",
    "archy:ownsership is not a field",
    "archy:owns is the field that lists public names.",
    "archy:gates tells you whether a finding fails.",
    "archy:mirrored-by names the modules that move with this one.",
    "owns, gates and mirrors",
    "form\x0cfeed and \u2028 separator, é",
    "",
)
CODE = (
    "",
    "import os\n",
    "from __future__ import annotations\n\nX = 1\n",
    "def f():\n    '''not the module docstring'''\n    return 'archy:owns x'\n",
)
PREAMBLES = ("", "#!/usr/bin/env python\n", "# -*- coding: utf-8 -*-\n\n", "# a comment\n")


def _mirrors(tc) -> tuple[str, ...]:
    """Values in the two shapes a `mirrored-by` field is written in."""
    name = gs.sampled_from(("f -> pkg.x", "Thing also in pkg.a", "g_g -> pkg.sub.module"))
    return tuple(tc.draw(gs.lists(name, max_size=12)))


def _values(tc) -> tuple[str, ...]:
    name = gs.sampled_from(("alpha", "beta_beta", "pkg.sub.module", "f -> pkg.x", "exit 1"))
    return tuple(tc.draw(gs.lists(name, max_size=12)))


def _header(tc) -> ModuleHeader:
    return ModuleHeader(
        module="m", path="m.py", owns=_values(tc), mirrored_by=_mirrors(tc), gates=_values(tc)
    )


def _fields(block: str) -> dict[str, list[str]]:
    """Read a rendered block back with a parser of its own."""
    found: dict[str, list[str]] = {}
    current = None
    for line in block.split("\n") if block else []:
        if line.startswith("archy:"):
            current, _, rest = line.removeprefix("archy:").partition(" ")
            found[current] = []
        else:
            assert line.startswith(" "), line
            rest = line
        assert current is not None
        found[current] += [v.strip() for v in rest.split(",") if v.strip()]
    return found


def test_a_rendered_block_holds_every_value_and_wraps_at_the_width() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc) -> None:
        header = _header(tc)
        width = tc.draw(gs.integers(20, 100))
        block = render_header(header, width=width)
        given = (header.owns, header.mirrored_by, header.gates)
        assert _fields(block) == {f: list(v) for f, v in zip(FIELDS, given, strict=True) if v}
        for line in block.split("\n"):
            # A line runs past the width (plus its comma) only when its first value
            # alone does not fit after the label column, 19 characters wide.
            if len(line) > width + 1:
                first = line[19:].split(", ")[0].rstrip(",")
                assert 19 + len(first) + 2 > width, (width, line)
                seen["overlong_value"] += 1
        seen["wrapped"] += any(line.startswith(" ") for line in block.split("\n"))
        seen["empty"] += not block

    run()
    assert seen["wrapped"] and seen["empty"] and seen["overlong_value"], seen


def _source(tc, human_before: list[str], old: str, human_after: list[str]) -> tuple[str, str]:
    """A module with a docstring holding the human lines around an old block."""
    prefix = tc.draw(gs.sampled_from(("", "r")))
    quote = tc.draw(gs.sampled_from(('"""', "'''")))
    preamble = tc.draw(gs.sampled_from(PREAMBLES))
    code = tc.draw(gs.sampled_from(CODE))
    parts = [*human_before, *([old] if old else []), *human_after]
    if not any(p.strip() for p in parts):
        parts = ["Prose."]
    # Code sharing the closing quote's line. `from __future__` cannot follow a statement.
    tails = ("", "  # note", *(() if code.startswith("from __future__") else ("; import sys",)))
    tail = tc.draw(gs.sampled_from(tails))
    return (
        f"{preamble}{prefix}{quote}{chr(10).join(parts)}\n{quote}{tail}\n{code}",
        f"{tail}\n{code}",
    )


def _meaningful(lines: list[str]) -> list[str]:
    return [line.strip(" \t") for line in "\n".join(lines).split("\n") if line.strip(" \t")]


def _draw_block(tc) -> str:
    return render_header(_header(tc), width=tc.draw(gs.integers(30, 90)))


def _assert_docstring(source: str, written: str, block: str, human: list[str]) -> None:
    """The docstring holds the human lines, then the new block and nothing else."""
    tree = ast.parse(written)
    doc = ast.get_docstring(tree, clean=False)
    assert doc is not None
    rest = doc.rstrip("\n")
    if block:
        assert rest.endswith(block), (source, written)
        rest = rest.removesuffix(block)
    assert _meaningful([rest]) == _meaningful(human), (source, written)


def _assert_replaced(source: str, written: str, block: str, old: str) -> None:
    """Replacing a block leaves no trace of the one before it."""
    fresh = source.replace(f"{old}\n", "", 1) if old else source
    assert apply_header(written, block) == apply_header(apply_header(fresh, block), block)


def _note_apply(seen: Counter[str], old: str, block: str, after: list[str]) -> None:
    seen["replaced"] += bool(old and block and old != block)
    seen["removed"] += bool(old and not block)
    seen["wrapped_old"] += "\n " in old
    seen["prose_after_block"] += bool(old and _meaningful(after))


def _check_apply(tc, seen: Counter[str]) -> None:
    lines = gs.lists(gs.sampled_from(HUMAN), max_size=4)
    bare = tc.draw(gs.integers(0, 3)) == 0  # nothing but the block
    before = [] if bare else tc.draw(lines)
    after = [] if bare else tc.draw(lines)
    old = _draw_block(tc)
    removing = tc.draw(gs.integers(0, 3)) == 0
    block = "" if removing else _draw_block(tc)
    source, code = _source(tc, before, old, after)
    human = before + after
    if not any(p.strip() for p in [*before, old, *after]):
        human = ["Prose."]
    # Indented prose straight under a field that ends in a comma cannot be told
    # from a wrapped value; `render_header` never ends a block that way.
    if not block and not _meaningful(human):
        with pytest.raises(ValueError):
            apply_header(source, block)
        seen["refused_to_leave_nothing"] += 1
        return

    written = apply_header(source, block)

    _assert_docstring(source, written, block, human)
    assert written.endswith(code)
    assert existing_block(written) == (block or None)
    assert apply_header(written, block) == written
    if block and _meaningful(human):
        _assert_replaced(source, written, block, old)
    seen["code_after_quote"] += code.startswith("; ")
    _note_apply(seen, old, block, after)


def test_applying_a_header_keeps_human_lines_and_code_and_is_idempotent() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc) -> None:
        _check_apply(tc, seen)

    run()
    for shape in (
        "refused_to_leave_nothing",
        "replaced",
        "removed",
        "wrapped_old",
        "prose_after_block",
        "code_after_quote",
    ):
        assert seen[shape], (shape, seen)


def test_a_new_docstring_is_added_without_touching_the_code() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc) -> None:
        preamble = tc.draw(gs.sampled_from(PREAMBLES))
        code = tc.draw(gs.sampled_from(CODE[:3]))
        source = preamble + code
        block = render_header(_header(tc))
        written = apply_header(source, block)
        if not block:
            assert written == source
            return
        seen["with_preamble"] += bool(preamble)
        assert written.startswith(preamble)
        assert written.endswith(code)
        assert ast.get_docstring(ast.parse(written), clean=False) == f"{block}\n"
        assert apply_header(written, block) == written

    run()
    assert seen["with_preamble"], seen


def test_a_rewritten_file_keeps_its_bom_and_line_endings() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc) -> None:
        newline = tc.draw(gs.sampled_from(("\n", "\r\n")))
        bom = tc.draw(gs.booleans())
        docstring = tc.draw(gs.sampled_from(("", '"""Human é line."""\n\n')))
        source = docstring + tc.draw(gs.sampled_from(CODE))
        data = source.replace("\n", newline).encode("utf-8-sig" if bom else "utf-8")
        block = render_header(_header(tc))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.py"
            path.write_bytes(data)
            new = rewritten(read_source(path), block)
            if new is None:
                assert not block
                return
            path.write_bytes(new)
            assert new.startswith(b"\xef\xbb\xbf") is bom
            if b"\r\n" in data:
                assert new.count(b"\n") == new.count(b"\r\n")
            else:
                assert b"\r" not in new
            if docstring:
                assert "Human é line.".encode() in new
            assert header_is_current(read_source(path), block)
            assert rewritten(read_source(path), block) is None
        seen["bom"] += bom
        seen["crlf" if b"\r\n" in data else "lf"] += 1

    run()
    assert seen["bom"] and seen["crlf"] and seen["lf"], seen


def _emit(root: Path, flag: str) -> int:
    args = ["conventions", str(root), "--emit-headers", flag]
    result = CliRunner().invoke(main, args)
    assert result.exit_code in (0, 1), (result.output, result.exception)
    return result.exit_code


def _module_path(root: Path, module: str) -> Path:
    return root / f"{module.replace('.', '/')}.py"


def _sources(root: Path) -> dict[Path, str]:
    return {p: p.read_text() for p in root.rglob("*.py")}


def _add_docstrings(tc, root: Path, modules: tuple[str, ...]) -> dict[str, str]:
    """Give some modules a human docstring; what each was given."""
    human = {}
    for module in modules:
        path = _module_path(root, module)
        human[module] = tc.draw(gs.sampled_from(("", "What this module is for.")))
        if human[module]:
            path.write_text(f'"""{human[module]}"""\n\n{path.read_text()}')
    return human


def _assert_header(seen: Counter[str], written: str, source: str, human: str) -> None:
    doc = ast.get_docstring(ast.parse(written))
    assert doc is not None
    assert _fields(existing_block(written) or "")["owns"] == list(SYMBOLS)
    if human:
        assert doc.startswith(human)
        seen["kept_prose"] += 1
    else:
        assert doc.startswith("archy:")
        seen["new_docstring"] += 1
    assert written.endswith(source.split('"""\n\n')[-1])


def _assert_new_function_goes_stale(root: Path, victim: Path) -> None:
    """A new public function makes exactly that module's header stale."""
    victim.write_text(victim.read_text() + "\n\ndef added():\n    return 1\n")
    assert _emit(root, "--check") == 1
    assert _emit(root, "--write") == 0
    assert "added" in _fields(existing_block(victim.read_text()) or "")["owns"]


def _check_emit(tc, seen: Counter[str], tmp: Path) -> None:
    project = tc.draw(projects())
    root = project.write(tmp)
    human = _add_docstrings(tc, root, project.modules)
    sources = _sources(root)

    assert _emit(root, "--check") == 1
    assert _emit(root, "--write") == 0
    written = _sources(root)
    assert _emit(root, "--check") == 0
    assert _emit(root, "--write") == 0
    assert _sources(root) == written

    for module in project.modules:
        path = _module_path(root, module)
        _assert_header(seen, written[path], sources[path], human[module])

    _assert_new_function_goes_stale(root, _module_path(root, project.modules[0]))


def test_emit_headers_write_then_check_round_trips_a_project() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=15)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _check_emit(tc, seen, Path(tmp))

    run()
    assert seen["kept_prose"] and seen["new_docstring"], seen
