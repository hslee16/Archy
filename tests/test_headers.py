"""Tests for derived module headers (#428).

The header is an intervention on WHERE a fact is, so the properties that matter
are that it stays true (`--check` catches drift), that it is idempotent (a
second write is a no-op, or CI churns), and that it never eats the prose a human
wrote, which is the part archy cannot derive.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from archy.cli import main
from archy.conventions import compute_conventions
from archy.conventions_models import Gate, SurfaceFamily
from archy.graph import discover_modules
from archy.headers import (
    MARKER,
    ModuleHeader,
    apply_header,
    compute_headers,
    existing_block,
    render_header,
    split_block,
)


def _project(tmp_path: Path, *, prose: str = "") -> Path:
    for pkg in ("myapp", "myapp/core", "myapp/cli"):
        (tmp_path / pkg).mkdir(parents=True, exist_ok=True)
        (tmp_path / pkg / "__init__.py").write_text("")
    doc = f'"""{prose}"""\n\n' if prose else ""
    (tmp_path / "myapp" / "core" / "rules.py").write_text(
        f"{doc}from __future__ import annotations\n\n\ndef find_violations(x):\n    return []\n"
    )
    (tmp_path / "myapp" / "core" / "report.py").write_text(
        "from myapp.core.rules import find_violations\n\n\n"
        "def render(x):\n    return find_violations(x)\n"
    )
    (tmp_path / "myapp" / "cli" / "run.py").write_text(
        "import sys\n\nfrom myapp.core.rules import find_violations\n\n\n"
        "def main(x):\n    if find_violations(x):\n        sys.exit(1)\n"
    )
    return tmp_path


def _wrapping_project(tmp_path: Path) -> Path:
    """A project whose `owns` field is too long to fit on one line, and the path to it.

    Both wrap regressions hid behind fixtures too small to wrap, so the fixture
    that forces it is the load-bearing part of those tests and belongs in one
    place rather than pasted into each.
    """
    root = _project(tmp_path, prose="Rule evaluation.\n")
    rules = root / "myapp" / "core" / "rules.py"
    rules.write_text(
        rules.read_text()
        + "".join(
            f"\n\ndef find_violations_of_kind_number_{i}(x):\n    return []\n" for i in range(12)
        )
    )
    return rules


def _assert_wraps(source: str) -> str:
    """The written block, having checked it actually wraps.

    Without this the wrap tests would keep passing if the fixture stopped
    wrapping, and would then be testing nothing.
    """
    block = existing_block(source)
    assert block is not None and len(block.splitlines()) > 1, "this fixture must wrap to be a test"
    return block


def _headers(root: Path):
    report = compute_conventions(root)
    return compute_headers(report, root, discover_modules(root))


def _write(root: Path):
    """`conventions --emit-headers --write` on `root`.

    The flag triple was spelled out at eight call sites, so a rename to any of
    them meant editing all eight (#451).
    """
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--write"])


def _check(root: Path):
    """`conventions --emit-headers --check` on `root`."""
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--check"])


def test_header_names_what_the_module_owns_and_what_mirrors_it(tmp_path: Path):
    by_module = {h.module: h for h in _headers(_project(tmp_path))}

    rules = by_module["myapp.core.rules"]
    assert "find_violations" in rules.owns
    # The mirror set is DERIVED. A header asserting a relation the tree does not
    # have would be a generated lie, which is worse than no header.
    assert any("myapp.cli.run" in m and "myapp.core.report" in m for m in rules.mirrored_by)


def test_header_records_that_a_finding_here_gates(tmp_path: Path):
    by_module = {h.module: h for h in _headers(_project(tmp_path))}
    assert any("exit 1" in g for g in by_module["myapp.cli.run"].gates)


def test_modules_with_nothing_derived_get_no_header(tmp_path: Path):
    """A block on every module including the empty ones is the line a reader
    learns to skip, and then skips where it mattered."""
    (tmp_path / "myapp").mkdir()
    (tmp_path / "myapp" / "__init__.py").write_text("")
    (tmp_path / "myapp" / "nothing.py").write_text("_x = 1\n")

    assert [h.module for h in _headers(tmp_path)] == []


@pytest.mark.parametrize(
    ("fields", "empty"),
    [
        ({}, True),
        ({"owns": ("a",)}, False),
        # Each of the other two alone is enough to say something. Both used to
        # be reachable only through a header that also owned a symbol, so a
        # module with just a mirror or just a gate was untested (#1396).
        ({"mirrored_by": ("m -> a.b",)}, False),
        ({"gates": ("g",)}, False),
    ],
)
def test_a_header_is_empty_only_when_every_field_is(
    fields: dict[str, tuple[str, ...]], empty: bool
):
    assert ModuleHeader(module="m", path="m.py", **fields).is_empty() is empty


def test_write_preserves_prose_a_human_wrote(tmp_path: Path):
    """The prose is the part archy cannot derive. A generator that deletes it
    trades a fact it can compute for one it cannot."""
    root = _project(tmp_path, prose="Rule evaluation.\n\nWhy this module exists.\n")
    _write(root)

    after = (root / "myapp" / "core" / "rules.py").read_text()
    assert "Why this module exists." in after
    assert "archy:owns" in after


def test_write_is_idempotent(tmp_path: Path):
    """A second write that churns the file would make the CI check useless: every
    run would show a diff and nobody would read the one that mattered."""
    root = _project(tmp_path, prose="Rule evaluation.\n")
    _write(root)
    once = (root / "myapp" / "core" / "rules.py").read_text()
    _write(root)

    assert (root / "myapp" / "core" / "rules.py").read_text() == once


def test_check_passes_after_write_and_fails_on_drift(tmp_path: Path):
    root = _project(tmp_path, prose="Rule evaluation.\n")
    _write(root)

    clean = _check(root)
    assert clean.exit_code == 0

    rules = root / "myapp" / "core" / "rules.py"
    rules.write_text(rules.read_text() + "\n\ndef find_reach_violations(x):\n    return []\n")

    drifted = _check(root)
    assert drifted.exit_code == 1
    # A CI failure whose only content is "something drifted" costs the reader
    # the investigation the check was supposed to save.
    assert "myapp.core.rules" in drifted.output


def test_check_passes_after_write_when_a_header_wraps(tmp_path: Path):
    """The regression that made `--check` useless on every real module.

    `existing_block` kept only marker-prefixed lines, so every WRAPPED
    continuation was dropped and `--check` called a file stale the instant after
    `--write` produced it. Wrapping is the common case, not an edge case: most
    modules with more than a couple of public symbols exceed the width.
    """
    rules = _wrapping_project(tmp_path)

    _write(tmp_path)
    _assert_wraps(rules.read_text())

    result = _check(tmp_path)
    assert result.exit_code == 0, result.output


def test_repeated_writes_are_idempotent_when_a_header_wraps(tmp_path: Path):
    """The idempotence test above cannot catch this, because its fixture is too
    small to wrap. `apply_header` stripped marker lines only, so a wrapped
    header's continuations survived as "prose" and the SECOND write left them
    stranded above the regenerated block: the command corrupted the docstring it
    was meant to refresh. Both readers now share one definition of the block.
    """
    rules = _wrapping_project(tmp_path)
    _write(tmp_path)
    once = rules.read_text()
    _assert_wraps(once)

    _write(tmp_path)
    twice = rules.read_text()

    assert twice == once
    assert twice.count("archy:owns") == 1
    # The prose has to survive both passes, not just the first.
    assert "Rule evaluation." in twice


def test_check_and_write_are_refused_together(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(
        main, ["conventions", str(root), "--emit-headers", "--write", "--check"]
    )
    assert result.exit_code != 0


def test_write_flags_need_emit_headers(tmp_path: Path):
    """Silently ignoring a flag someone typed is how a user comes to believe
    their source was rewritten when it was not."""
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["conventions", str(root), "--write"])
    assert result.exit_code != 0


def test_headers_go_only_where_the_census_looked(tmp_path: Path):
    """A derived block in a module the census set aside states a fact about a
    population it never measured. On archy itself the first cut wrote into all
    143 modules from a census of 79, tests included."""
    root = _project(tmp_path)
    (root / "tests").mkdir()
    (root / "tests" / "__init__.py").write_text("")
    (root / "tests" / "test_rules.py").write_text(
        "from myapp.core.rules import find_violations\n\n\n"
        "def test_it():\n    assert find_violations(1) == []\n"
    )

    modules = [h.module for h in _headers(root)]

    assert "myapp.core.rules" in modules
    assert not [m for m in modules if "test" in m], modules


def test_module_lookup_refuses_the_header_flags_instead_of_dropping_them(tmp_path: Path):
    """`--module` returns a single-module view and returns EARLY, so the header
    flags were parsed and silently discarded: `--module X --write` exited 0
    having written nothing. Someone running that in a script would believe a
    header had been written. Same failure the flag guard exists to prevent, one
    code path over."""
    root = _project(tmp_path)
    for flag in ("--write", "--check", "--emit-headers"):
        args = ["conventions", str(root), "--module", "myapp.core.rules", flag]
        if flag != "--emit-headers":
            args.append("--emit-headers")
        result = CliRunner().invoke(main, args)
        assert result.exit_code != 0, f"{flag} was silently ignored"


def test_apply_header_gives_a_docstring_to_a_module_without_one(tmp_path: Path):
    source = "import sys\n\n\ndef f():\n    return sys\n"
    out = apply_header(source, "archy:owns        f")

    assert existing_block(out) == "archy:owns        f"
    assert "import sys" in out


@pytest.mark.parametrize("prefix", ["", "r", "u", "R", "U"])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_apply_header_expands_one_quote_docstrings(prefix: str, quote: str):
    literal = f"{prefix}{quote}single quoted doc{quote}"
    code = "\n\ndef sq_fn():\n    pass\n"
    source = literal + code
    assert ast.get_docstring(ast.parse(source)) == "single quoted doc"
    assert '"""' not in source and "'''" not in source
    block = "archy:owns        sq_fn"

    out = apply_header(source, block)

    assert out.startswith(f"{prefix}{quote * 3}single quoted doc\n\n")
    assert out.endswith(quote * 3 + code)
    assert existing_block(out) == block
    assert apply_header(out, block) == out


@pytest.mark.parametrize("literal", [r'"line\nnext\t\"quote\""', r"'it\'s escaped'", r'r"a\nb"'])
def test_apply_header_keeps_one_quote_escapes_as_written(literal: str):
    source = literal + "\n"
    before = ast.get_docstring(ast.parse(source), clean=False)
    assert before is not None
    assert '"""' not in source and "'''" not in source

    out = apply_header(source, "archy:owns        f")

    inner = literal[2:-1] if literal.startswith("r") else literal[1:-1]
    assert inner in out
    assert ast.get_docstring(ast.parse(out), clean=False) == before + "\n\narchy:owns        f\n"


@pytest.mark.parametrize("literal", ['("""human prose""")', "('''human prose''')"])
def test_apply_header_keeps_parenthesized_triple_quoted_docstrings(literal: str):
    source = literal + "\n"
    assert ast.get_docstring(ast.parse(source)) == "human prose"

    out = apply_header(source, "archy:owns        f")

    assert ast.get_docstring(ast.parse(out), clean=False) == "human prose\n\narchy:owns        f\n"
    assert out.endswith(")\n")
    assert apply_header(out, "archy:owns        f") == out


@pytest.mark.parametrize(
    "docstring",
    ['"single " "quoted doc"', '("single "\n    "quoted doc")'],
)
def test_apply_header_refuses_docstrings_it_cannot_isolate(docstring: str):
    source = f"{docstring}\n\ndef sq_fn():\n    pass\n"
    assert ast.get_docstring(ast.parse(source)) == "single quoted doc"
    assert '"""' not in source and "'''" not in source

    with pytest.raises(ValueError, match="docstring must be a single string literal"):
        apply_header(source, "archy:owns        sq_fn")


@pytest.mark.parametrize(
    "docstring",
    [
        '(  # "doc"\n    "doc"\n)',
        '"doc"; value = (\n    1\n)',
        '"""doc"""; import os',
    ],
)
def test_apply_header_splices_the_literal_itself(docstring: str):
    source = f"{docstring}\n\ndef sq_fn():\n    pass\n"
    assert ast.get_docstring(ast.parse(source)) == "doc"

    out = apply_header(source, "archy:owns        sq_fn")

    assert ast.get_docstring(ast.parse(out), clean=False) == "doc\n\narchy:owns        sq_fn\n"
    assert apply_header(out, "archy:owns        sq_fn") == out


def test_write_one_quote_docstring_then_check(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    target = pkg / "sq.py"
    source = '"single quoted doc"\n\ndef sq_fn():\n    pass\n'
    assert ast.get_docstring(ast.parse(source)) == "single quoted doc"
    assert '"""' not in source and "'''" not in source
    target.write_text(source)

    first = _write(tmp_path)

    assert first.exit_code == 0, first.output
    assert "wrote 1 header(s)" in first.output
    once = target.read_text()
    assert '"""single quoted doc\n' in once
    assert "def sq_fn():\n    pass\n" in once
    checked = _check(tmp_path)
    assert checked.exit_code == 0, checked.output
    second = _write(tmp_path)
    assert second.exit_code == 0, second.output
    assert "wrote 0 header(s)" in second.output
    assert target.read_text() == once


@pytest.mark.parametrize("fmt", ["text", "json"])
@pytest.mark.parametrize(
    "docstring",
    ['"single " "quoted doc"', '("single "\n    "quoted doc")'],
)
def test_write_names_refused_modules_and_continues(tmp_path: Path, fmt: str, docstring: str):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    source = f"{docstring}\n\ndef sq_fn():\n    pass\n"
    assert ast.get_docstring(ast.parse(source)) == "single quoted doc"
    assert '"""' not in source and "'''" not in source
    (pkg / "bad.py").write_text(source)
    (pkg / "good.py").write_text("def good_fn():\n    pass\n")

    result = CliRunner().invoke(
        main, ["conventions", str(tmp_path), "--emit-headers", "--write", "--format", fmt]
    )

    assert result.exit_code == 1, result.output
    reason = "docstring must be a single string literal"
    if fmt == "json":
        payload = json.loads(result.output)
        assert payload["errors"] == {"pkg.bad": reason}
        assert payload["written"] == ["pkg.good"]
    else:
        assert f"#   pkg.bad: {reason}" in result.output
        assert "wrote 1 header(s) into 3 scanned module(s)" in result.output
    assert (pkg / "bad.py").read_text() == source
    assert existing_block((pkg / "good.py").read_text()) == "archy:owns        good_fn"


def test_an_unparseable_module_does_not_stop_the_headers_for_the_rest(tmp_path: Path):
    """One file `ast` cannot parse gets no header and no exception (#1395).

    The command runs over a whole tree, so a syntax error in one module must not
    take the others down with it. Both flags are exercised because `--check` and
    `--write` each derive every header before they report.
    """
    root = _project(tmp_path)
    broken = root / "myapp" / "core" / "broken.py"
    broken.write_text("def broken(:\n")

    checked = _check(root)
    written = _write(root)

    assert checked.exit_code == 1 and "myapp.core.rules" in checked.output, checked.output
    assert "myapp.core.broken" not in checked.output
    assert written.exit_code == 0, written.output
    assert written.exception is None
    assert broken.read_text() == "def broken(:\n"
    assert existing_block((root / "myapp" / "core" / "rules.py").read_text()) is not None
    assert _check(root).exit_code == 0


def test_a_docstring_that_opens_with_an_indented_line_is_all_prose():
    """No field line has been seen yet, so an indented line cannot continue one.

    Starting inside the block would classify a human's first line as derived, and
    a refresh then deletes it (#1396).
    """
    assert split_block("  indented first line\nprose") == ([], ["  indented first line", "prose"])


def test_render_wraps_long_lists_under_the_value_column(tmp_path: Path):
    root = _project(tmp_path)
    header = next(h for h in _headers(root) if h.module == "myapp.core.rules")
    wide = header.model_copy(update={"owns": tuple(f"symbol_number_{i}" for i in range(40))})

    lines = render_header(wide).splitlines()
    assert len(lines) > 1
    # The value column starts at len("archy:") + len("mirrored-by") + 1 == 18:
    # the marker, the widest field label, and one space. Assert the COLUMN, not
    # just "starts with a space": the indent is a positive constant, so a
    # continuation starts with a space for ANY non-zero indent, and
    # `indent = " "` passed the old assertion on every test in this file (#441).
    column = len(MARKER) + max(len(f) for f in ("owns", "mirrored-by", "gates")) + 1
    assert column == 18
    assert lines[0].startswith(f"{MARKER}owns".ljust(column))
    assert lines[0][column] != " "
    continuations = [line for line in lines[1:] if not line.startswith(MARKER)]
    assert continuations, "fixture did not wrap, so the column is not under test"
    for line in continuations:
        assert line.startswith(" " * column)
        assert line[column] != " "


def test_a_mirrored_family_names_the_other_homes_on_each_module(tmp_path: Path):
    """Each home lists the OTHER homes. A `helper` family contributes nothing,
    since its surfaces are name segments inside one module."""
    root = _project(tmp_path)
    homes = ("myapp.cli.run", "myapp.core.report", "myapp.core.rules")
    report = compute_conventions(root).model_copy(
        update={
            "surfaces": (
                SurfaceFamily(kind="mirrored", stem="load", module=homes[0], surfaces=homes),
                SurfaceFamily(kind="helper", stem="to", module=homes[0], surfaces=homes),
            )
        }
    )

    headers = compute_headers(report, root, discover_modules(root))

    assert {h.module: h.mirrored_by for h in headers if h.module in homes} == {
        "myapp.cli.run": ("load also in myapp.core.report, myapp.core.rules",),
        "myapp.core.report": ("load also in myapp.cli.run, myapp.core.rules",),
        "myapp.core.rules": ("load also in myapp.cli.run, myapp.core.report",),
    }


@pytest.mark.parametrize(
    ("owns", "width", "lines"),
    [
        # The label column is 18 wide, so "aaaa, bbbb" ends exactly at 28.
        (("aaaa", "bbbb"), 28, ["archy:owns        aaaa, bbbb"]),
        (("aaaa", "bbbb"), 27, ["archy:owns        aaaa,", "                  bbbb"]),
        # A one-character first value is still a place to cut.
        (("a", "bbbbbbbbbb"), 22, ["archy:owns        a,", "                  bbbbbbbbbb"]),
    ],
)
def test_render_header_wraps_only_past_the_width(
    owns: tuple[str, ...], width: int, lines: list[str]
):
    header = ModuleHeader(module="m", path="m.py", owns=owns)

    assert render_header(header, width=width).splitlines() == lines


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import os\n", '"""archy:owns        z\n"""\n\nimport os\n'),
        ("# c", '# c\n"""archy:owns        z\n"""\n'),
        ("# c\nimport os\n", '# c\n"""archy:owns        z\n"""\n\nimport os\n'),
        # A leading constant that is not a string is not a docstring.
        ("1\n", '"""archy:owns        z\n"""\n\n1\n'),
    ],
)
def test_a_new_docstring_goes_after_the_comment_preamble_only(source: str, expected: str):
    assert apply_header(source, "archy:owns        z") == expected


def test_three_concatenated_strings_are_still_not_a_single_literal():
    with pytest.raises(ValueError, match="single string literal"):
        apply_header("'a' 'b' 'c'\n", "archy:owns        z")


@pytest.mark.parametrize(
    ("old", "human"),
    [
        ("", "    archy:owns        Something\n        continued, here\n"),
        ("archy:owns        stale\n", "    A human note below the old block.\n"),
    ],
)
def test_write_keeps_indented_prose(tmp_path: Path, old: str, human: str):
    root = _project(tmp_path, prose=f"Summary.\n{old}{human}More prose.\n")
    rules = root / "myapp" / "core" / "rules.py"

    result = _write(root)

    assert result.exit_code == 0, result.output
    written = rules.read_bytes()
    expected = f'"""Summary.\n{human}More prose.'.encode().splitlines()
    assert written.splitlines()[: len(expected)] == expected
    assert b"archy:owns        stale" not in written
    assert _check(root).exit_code == 0
    assert _write(root).exit_code == 0
    assert rules.read_bytes() == written


def test_emit_headers_write_keeps_human_prose_starting_with_archy_colon(tmp_path: Path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    mod = root / "pkg" / "mod.py"
    human_note = "archy: see archy.yaml for the layer rules\n  and keep cross-layer imports out.\n"
    mod.write_text(f'"""Module summary.\n\n{human_note}"""\n\n\ndef public_fn():\n    return 1\n')

    result = _write(root)

    assert result.exit_code == 0, result.output
    updated = mod.read_text()
    assert human_note in updated
    assert "archy:owns        public_fn" in updated
    assert _check(root).exit_code == 0


def test_emit_headers_write_keeps_human_prose_starting_with_a_field_name(tmp_path: Path):
    # A field name glued to more text is prose, not a field: only the exact
    # name, or the name followed by a space or tab, starts a header field.
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    mod = root / "pkg" / "mod.py"
    human_note = (
        "archy:ownsomething is a made-up word here.\n"
        "archy:gates-are-enforced-in-ci, see the workflow.\n"
    )
    mod.write_text(f'"""Module summary.\n\n{human_note}"""\n\n\ndef public_fn():\n    return 1\n')

    result = _write(root)

    assert result.exit_code == 0, result.output
    updated = mod.read_text()
    assert human_note in updated
    assert "archy:owns        public_fn" in updated
    assert _check(root).exit_code == 0


# --------------------------------------------------------------------------- #
# Edge cases of the renderer and the parsers (#1397, #1405 to #1408)
# --------------------------------------------------------------------------- #


def test_the_default_wrap_width_is_88():
    """Two values of 34 and 35 characters make an 89-character line: one over the width."""
    header = ModuleHeader(module="m", path="m.py", owns=("a" * 34, "b" * 35))

    lines = render_header(header).splitlines()

    assert lines == [f"{MARKER}owns        {'a' * 34},", f"{' ' * 18}{'b' * 35}"]
    assert [len(line) for line in lines] == [53, 53]


def test_a_header_is_an_immutable_value():
    header = ModuleHeader(module="m", path="m.py", owns=("a",))

    with pytest.raises(ValidationError):
        header.owns = ("z",)  # ty: ignore[invalid-assignment]


def test_a_first_value_longer_than_the_width_is_kept_whole_with_the_rest_on_its_line():
    """No `, ` fits inside the width, so there is nowhere to cut: the line stays long."""
    header = ModuleHeader(module="m", path="m.py", owns=("a" * 100, "b"))

    assert render_header(header) == f"{MARKER}owns        {'a' * 100}, b"


@pytest.mark.parametrize(
    ("doc", "block", "prose"),
    [
        # a tab is as good as a space for a wrapped line
        ("archy:owns        a,\n\tb\nprose", ["archy:owns        a,", "\tb"], ["prose"]),
        # prose that opens with a blank line keeps it
        ("\nProse\n", [], ["", "Prose"]),
        # Only a real field loses its trailing whitespace.
        ("archy:owns        a   ", ["archy:owns        a"], []),
        # One space after the name is a sentence, not the padded label (#1864).
        ("archy:owns a   ", [], ["archy:owns a   "]),
        ("    archy:owns a   ", [], ["    archy:owns a   "]),
    ],
)
def test_split_block_edge_cases(doc: str, block: list[str], prose: list[str]):
    assert split_block(doc) == (block, prose)


_BLOCK = "archy:owns        z"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # CRLF: the offsets must be counted in physical lines across a multi-line docstring
        (
            '# c\r\n"""d\r\ne\r\n"""\r\nx = 1\r\n',
            '# c\r\n"""d\r\ne\r\n\narchy:owns        z\n"""\r\nx = 1\r\n',
        ),
        # CR-only
        ('# c\r"""d"""\rx = 1\r', '# c\r"""d\n\narchy:owns        z\n"""\rx = 1\r'),
        # a comment preamble with no docstring, in each line ending
        ("# c\r\nx = 1\r\n", '# c\r\n"""archy:owns        z\n"""\n\nx = 1\r\n'),
        ("# c\rx = 1\r", '# c\r"""archy:owns        z\n"""\n\nx = 1\r'),
        # an indented comment is still a comment, so the docstring goes below it
        ("  # c\nx = 1\n", '  # c\n"""archy:owns        z\n"""\n\nx = 1\n'),
        # a second string statement is not part of the docstring's span
        ('"""d"""\n"""e"""\nx = 1\n', '"""d\n\narchy:owns        z\n"""\n"""e"""\nx = 1\n'),
    ],
    ids=[
        "crlf-multiline",
        "cr-only",
        "crlf-preamble",
        "cr-preamble",
        "indented-comment",
        "two-strings",
    ],
)
def test_apply_header_counts_line_endings_and_spans_exactly(source: str, expected: str):
    assert apply_header(source, _BLOCK) == expected


def _gated(root: Path, **overrides):
    """Headers for `root` with the report's gates and surfaces replaced."""
    report = compute_conventions(root).model_copy(update=overrides)
    return {h.module: h for h in compute_headers(report, root, discover_modules(root))}


def _gate(code: int | None, control: str) -> Gate:
    return Gate(
        module="myapp.core.rules",
        function="find_violations",
        category="gate",
        kind="sys.exit",
        code=code,
        control=control,
        is_command=False,
    )


def test_a_gate_is_labelled_by_its_code_and_its_control_when_it_has_them(tmp_path: Path):
    root = _project(tmp_path)
    gates = (_gate(3, "flag:--strict"), _gate(3, ""), _gate(None, "hardcoded"), _gate(None, ""))

    header = _gated(root, gates=gates)["myapp.core.rules"]

    assert header.gates == (
        "exit 3",
        "exit 3 (flag:--strict)",
        "non-zero exit",
        "non-zero exit (hardcoded)",
    )


def test_a_consumer_family_lists_every_surface_separated_by_commas(tmp_path: Path):
    root = _project(tmp_path)
    surfaces = ("myapp.cli.run", "myapp.core.report", "myapp.core.rules")
    family = SurfaceFamily(
        kind="consumer", stem="load", module="myapp.core.rules", surfaces=surfaces
    )

    header = _gated(root, surfaces=(family,))["myapp.core.rules"]

    assert header.mirrored_by == ("load -> myapp.cli.run, myapp.core.report, myapp.core.rules",)


def test_a_module_with_a_broken_encoding_cookie_still_gets_its_header(tmp_path: Path):
    """An unknown codec name is read as UTF-8 rather than losing the module (#649)."""
    root = _project(tmp_path)
    (root / "myapp" / "core" / "odd.py").write_bytes(
        b"# coding: nonesuch\ndef public_fn():\n    pass\n"
    )

    assert _gated(root)["myapp.core.odd"].owns == ("public_fn",)


def test_include_tests_adds_the_test_modules_to_the_census(tmp_path: Path):
    root = _project(tmp_path)
    (root / "tests").mkdir()
    (root / "tests" / "__init__.py").write_text("")
    (root / "tests" / "test_rules.py").write_text("def test_it():\n    assert True\n")
    report = compute_conventions(root)
    modules = discover_modules(root)

    without = {h.module for h in compute_headers(report, root, modules)}
    with_tests = {h.module for h in compute_headers(report, root, modules, include_tests=True)}

    assert "tests.test_rules" not in without
    assert "tests.test_rules" in with_tests


def test_one_unreadable_module_does_not_stop_the_ones_after_it(tmp_path: Path):
    root = _project(tmp_path)
    modules = discover_modules(root)
    (root / "myapp" / "cli" / "run.py").unlink()  # sorts before myapp.core.rules

    headers = {h.module for h in compute_headers(compute_conventions(root), root, modules)}

    assert "myapp.cli.run" not in headers
    assert "myapp.core.rules" in headers


def test_a_path_is_relative_inside_the_root_and_absolute_outside_it(tmp_path: Path):
    root = _project(tmp_path)
    inner = root / "myapp" / "core"
    report = compute_conventions(root)

    headers = {h.module: h.path for h in compute_headers(report, inner, discover_modules(root))}

    assert headers["myapp.core.rules"] == "rules.py"
    assert headers["myapp.cli.run"] == str((root / "myapp" / "cli" / "run.py").resolve())
