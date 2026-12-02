"""A derived block that nothing derives any more is stale, not silent (#1138).

`--check` used to compare only the modules that still had something to derive, so a
block left behind in a module with nothing derived (a mirror that moved, a facade
that kept the `owns` of what it forwarded) was never looked at, and could name a
module that no longer exists. Every expectation is read off the fixture source.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.headers import MARKER, apply_header, existing_block

STALE = f"{MARKER}mirrored-by _x -> myapp.gone"
PROSE = "What this module is for."


def _project(root: Path, *, doc: str) -> Path:
    (root / "myapp").mkdir()
    (root / "myapp" / "__init__.py").write_text("")
    (root / "myapp" / "inner.py").write_text(f'"""{doc}"""\n\n\ndef _x():\n    return 1\n')
    return root


def _check(root: Path, *extra: str):
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--check", *extra])


def _write(root: Path):
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--write"])


def test_a_block_in_a_module_with_nothing_derived_is_stale(tmp_path: Path):
    root = _project(tmp_path, doc=f"{PROSE}\n\n{STALE}\n")
    # The fixture really has nothing to derive: the module defines only a private name.
    assert existing_block((root / "myapp" / "inner.py").read_text()) == STALE

    result = _check(root)

    assert result.exit_code == 1, result.output
    assert "myapp.inner" in result.output


def test_write_removes_the_block_and_keeps_the_prose_and_the_code(tmp_path: Path):
    root = _project(tmp_path, doc=f"{PROSE}\n\n{STALE}\n")
    path = root / "myapp" / "inner.py"

    result = _write(root)

    assert result.exit_code == 0, result.output
    text = path.read_text()
    assert existing_block(text) is None
    # Exactly the prose, closed on the next line: no blank lines left where the block was.
    assert text.startswith(f'"""{PROSE}\n"""\n\n\ndef _x')
    assert text.endswith("def _x():\n    return 1\n")
    assert _check(root).exit_code == 0
    assert _write(root).exit_code == 0
    assert path.read_text() == text  # a second write changes nothing


def test_a_module_with_nothing_derived_and_no_block_is_left_alone(tmp_path: Path):
    root = _project(tmp_path, doc=f"{PROSE}\n")
    before = (root / "myapp" / "inner.py").read_text()

    assert _check(root).exit_code == 0
    assert _write(root).exit_code == 0
    assert (root / "myapp" / "inner.py").read_text() == before


def test_a_docstring_that_is_only_the_stale_block_is_named_and_left_as_it_was(tmp_path: Path):
    root = _project(tmp_path, doc=f"{STALE}\n")
    path = root / "myapp" / "inner.py"
    before = path.read_text()
    assert existing_block(before) == STALE  # the fixture holds nothing but the block

    result = _write(root)

    assert result.exit_code == 1
    assert "myapp.inner" in result.output
    assert "delete it by hand" in result.output
    assert path.read_text() == before


def test_json_names_the_stale_module_and_lists_no_empty_header(tmp_path: Path):
    root = _project(tmp_path, doc=f"{PROSE}\n\n{STALE}\n")

    result = _check(root, "--format", "json")

    payload = json.loads(result.output)
    assert payload["stale"] == ["myapp.inner"]
    assert payload["headers"] == []  # nothing is derived, so there is no header to show


def test_apply_header_with_no_block_removes_nothing_that_is_not_there():
    assert apply_header("x = 1\n", "") == "x = 1\n"
