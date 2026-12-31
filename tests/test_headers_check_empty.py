"""`conventions --emit-headers --check` does not pass a tree it read nothing of (#1863).

The check is a CI gate. Pointed at a directory with no modules (a wrong path in the
workflow, or a tree that is all tests) it printed "0 header(s) match the tree." and
exited 0.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main

FORMATS = ("text", "json")


def _check(root: Path, *extra: str) -> Result:
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--check", *extra])


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


NOTHING = {
    "no files": {},
    "no python": {"data/x.csv": "a,b\n"},
    "tests only": {"tests/__init__.py": "", "tests/test_a.py": "def test_a(): pass\n"},
}


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("files", NOTHING.values(), ids=NOTHING.keys())
def test_a_tree_with_no_module_to_check_is_refused(tmp_path: Path, files: dict[str, str], fmt: str):
    result = _check(_tree(tmp_path, files), "--format", fmt)

    assert result.exit_code == 2, result.output
    assert f"0 modules censused under {tmp_path}; no header was checked" in result.output
    # A refusal is not a report: nothing that parses as a clean payload is printed.
    assert "match the tree" not in result.output
    assert '"stale"' not in result.output


@pytest.mark.parametrize("action", [(), ("--write",)], ids=["print", "write"])
def test_only_the_check_refuses_an_empty_tree(tmp_path: Path, action: tuple[str, ...]):
    """Printing or writing nothing is what was asked. Only `--check` is a verdict."""
    root = _tree(tmp_path, NOTHING["no python"])

    result = CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", *action])

    assert result.exit_code == 0, result.output
    assert "0 modules censused" not in result.output


def test_the_refusal_says_how_to_census_the_tests_set_aside(tmp_path: Path):
    root = _tree(tmp_path, NOTHING["tests only"])

    refused = _check(root)

    assert refused.exit_code == 2
    assert "(2 test module(s) set aside; --include-tests reads them)" in refused.output
    # And the remedy it names does give the check something to read.
    assert "0 modules censused" not in _check(root, "--include-tests").output


def test_the_refusal_names_no_tests_when_none_were_set_aside(tmp_path: Path):
    refused = _check(_tree(tmp_path, NOTHING["no python"]))

    assert refused.exit_code == 2
    assert "set aside" not in refused.output
    assert "could not be parsed" not in refused.output


BROKEN = "def broken(:\n"


def test_the_refusal_counts_modules_that_could_not_be_parsed(tmp_path: Path):
    root = _tree(tmp_path, {"pkg/__init__.py": BROKEN, "pkg/m.py": BROKEN})

    refused = _check(root)

    assert refused.exit_code == 2, refused.output
    assert "0 modules censused" in refused.output
    assert "(2 module(s) could not be parsed)" in refused.output
    assert "set aside" not in refused.output


def test_the_refusal_says_both_when_tests_are_set_aside_and_a_module_does_not_parse(
    tmp_path: Path,
):
    root = _tree(tmp_path, {"pkg/__init__.py": BROKEN, "tests/test_a.py": "def test_a(): pass\n"})

    refused = _check(root)

    assert refused.exit_code == 2, refused.output
    assert "(1 test module(s) set aside; --include-tests reads them)" in refused.output
    assert "(1 module(s) could not be parsed)" in refused.output


@pytest.mark.parametrize("action", [(), ("--write",)], ids=["print", "write"])
def test_the_json_carries_the_censused_count_whatever_was_asked(
    tmp_path: Path, action: tuple[str, ...]
):
    root = _tree(tmp_path, NOTHING_TO_DERIVE)
    args = ["conventions", str(root), "--emit-headers", *action, "--format", "json"]

    result = CliRunner().invoke(main, args)

    assert json.loads(result.output)["censused"] == 2


def test_write_counts_the_modules_it_read_not_the_headers_it_derived(tmp_path: Path):
    """Three modules, one with something to derive: the same count `--check` gives."""
    root = _tree(tmp_path, ONE_HEADER)

    written = CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--write"])

    assert "# wrote 1 header(s) into 3 scanned module(s)." in written.output


NOTHING_TO_DERIVE = {"pkg/__init__.py": "", "pkg/m.py": "_X = 1\n"}
ONE_HEADER = NOTHING_TO_DERIVE | {"pkg/api.py": "def run():\n    pass\n"}


def test_modules_with_nothing_to_derive_pass_and_say_so(tmp_path: Path):
    result = _check(_tree(tmp_path, NOTHING_TO_DERIVE))

    assert result.exit_code == 0, result.output
    assert "# 2 module(s) censused, 0 need a header." in result.output


def test_a_current_tree_says_how_many_modules_and_how_many_headers(tmp_path: Path):
    root = _tree(tmp_path, ONE_HEADER)
    written = CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", "--write"])
    assert written.exit_code == 0, written.output

    result = _check(root)

    assert result.exit_code == 0, result.output
    assert "# 3 module(s) censused; 1 header(s) match the tree." in result.output


@pytest.mark.parametrize(
    ("files", "censused"),
    [(NOTHING_TO_DERIVE, 2), (ONE_HEADER, 3)],
    ids=["nothing to derive", "one header"],
)
def test_the_json_carries_the_censused_count(tmp_path: Path, files: dict[str, str], censused: int):
    """`"stale": []` alone reads the same for "all current" and "nothing looked at"."""
    result = _check(_tree(tmp_path, files), "--format", "json")

    assert json.loads(result.output)["censused"] == censused


def test_a_stale_header_still_fails_with_exit_1(tmp_path: Path):
    """The control for the refusal: a tree with modules is checked, not refused."""
    result = _check(_tree(tmp_path, ONE_HEADER))

    assert result.exit_code == 1, result.output
    assert "pkg.api" in result.output
    assert "0 modules censused" not in result.output


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_tree_whose_only_module_cannot_be_opened_names_the_file(tmp_path: Path):
    """An unreadable module is an error with a name (exit 1). Nothing was censused
    here either, and the refusal must not replace the reason with "nothing here"."""
    root = _tree(tmp_path, {"pkg/__init__.py": "def run():\n    pass\n"})
    locked = root / "pkg" / "__init__.py"
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK):
            pytest.skip("this user reads a file whatever its mode")
        result = _check(root)
    finally:
        locked.chmod(0o644)

    assert result.exit_code == 1, result.output
    assert "#   pkg: " in result.output
    assert "0 modules censused" not in result.output
