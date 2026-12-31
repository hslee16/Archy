"""The mirror-precision pilot's canary (#429, #1712): it checks the resolver on the
tree the result was published at, so it does not fail when archy moves a function."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

mp = importlib.import_module("mirror_precision")

CALLS_BOTH = (
    "from archy.layers import compute_coverage, find_violations\n"
    "find_violations(1, 2)\ncompute_coverage(1, 2)\n"
)
SAYS_THE_WORDS = "# find_violations and compute_coverage are named here and never used\n"
# Three more ways to look like a caller and not be one.
IMPORTS_AND_NEVER_USES = "from archy.layers import compute_coverage, find_violations\n"
IMPORTS_ANOTHER_NAME = (
    "from archy.layers import Violation\n"
    "def find_violations(): return Violation\n"
    "compute_coverage = find_violations\n"
    "find_violations()\ncompute_coverage()\n"
)
DOES_NOT_PARSE = CALLS_BOTH + "def broken(:\n"
TREE = {
    "src/archy/layers.py": "def find_violations(): ...\ndef compute_coverage(): ...\n",
    "src/archy/cli.py": CALLS_BOTH,
    "src/archy/mcp.py": CALLS_BOTH,
    "src/archy/other.py": SAYS_THE_WORDS,
}


@pytest.fixture
def at_ref(monkeypatch) -> dict[str, dict[str, str]]:
    """Stands in for git: the files of each ref. Only the canary's ref has any."""
    trees = {mp._CANARY_REF: dict(TREE), "HEAD": {"src/archy/moved.py": ""}}
    monkeypatch.setattr(mp, "_source_files", lambda ref: sorted(trees.get(ref, {})))
    monkeypatch.setattr(mp, "_file_at", lambda ref, path: trees.get(ref, {}).get(path))
    return trees


def test_the_canary_passes_on_the_published_tree_and_names_the_callers(at_ref, capsys):
    assert mp._canary() is True
    assert capsys.readouterr().out.splitlines() == [
        "# canary PASS: find_violations -> ['src/archy/cli.py', 'src/archy/mcp.py']",
        "# canary PASS: compute_coverage -> ['src/archy/cli.py', 'src/archy/mcp.py']",
    ]


def test_the_canary_reads_the_published_commit_and_not_the_tree_as_it_is_now(at_ref):
    """At HEAD these functions live elsewhere. A tree with neither file at HEAD, and
    both at the published commit, still passes."""
    at_ref["HEAD"] = {"src/archy/layers_check.py": TREE["src/archy/layers.py"]}
    assert len(mp._CANARY_REF) == 40
    assert mp._canary() is True


@pytest.mark.parametrize("surface", ["src/archy/cli.py", "src/archy/mcp.py"])
@pytest.mark.parametrize(
    "source", [SAYS_THE_WORDS, IMPORTS_AND_NEVER_USES, IMPORTS_ANOTHER_NAME, DOES_NOT_PARSE]
)
def test_the_canary_fails_when_one_surface_is_not_a_caller(at_ref, surface, source, capsys):
    """It says the words, imports the names and never uses them, imports another
    name of the module and calls functions of its own with these names, or does
    not parse. A resolver that counted any of these
    would still pass; this one must not."""
    at_ref[mp._CANARY_REF][surface] = source
    assert mp._canary() is False
    assert capsys.readouterr().out.count("# canary FAIL") == 2


def test_the_canary_fails_when_the_source_directory_is_empty_now(at_ref, capsys):
    """The package moved: the scan would find no file and report a clean history."""
    at_ref["HEAD"] = {}
    assert mp._canary() is False
    assert capsys.readouterr().out == "# canary FAIL: no Python file under src/archy/ at HEAD\n"


@pytest.mark.parametrize(
    ("kept", "lost"),
    [("find_violations", "compute_coverage"), ("compute_coverage", "find_violations")],
)
def test_the_canary_fails_when_only_one_symbol_is_resolved(at_ref, capsys, kept, lost):
    at_ref[mp._CANARY_REF]["src/archy/mcp.py"] = f"from archy.layers import {kept}\n{kept}(1, 2)\n"
    assert mp._canary() is False
    printed = capsys.readouterr().out
    assert f"# canary PASS: {kept}" in printed
    assert f"# canary FAIL: {lost} -> ['src/archy/cli.py']" in printed


def test_a_clone_without_the_published_commit_fails_the_canary_and_says_why(at_ref, capsys):
    del at_ref[mp._CANARY_REF]
    assert mp._canary() is False
    assert capsys.readouterr().out == "# canary FAIL: 97e50620 is not in this clone's history\n"


def test_main_scans_nothing_when_the_canary_fails(at_ref, monkeypatch, capsys):
    del at_ref[mp._CANARY_REF]
    monkeypatch.setattr(mp, "_commits", lambda: pytest.fail("scanned with a broken resolver"))
    monkeypatch.setattr(sys, "argv", ["mirror_precision.py"])
    assert mp.main() == 1
    assert "the canary failed" in capsys.readouterr().out


def test_main_with_canary_only_stops_after_a_canary_that_passes(at_ref, monkeypatch):
    monkeypatch.setattr(mp, "_commits", lambda: pytest.fail("asked for the canary only"))
    monkeypatch.setattr(sys, "argv", ["mirror_precision.py", "--canary"])
    assert mp.main() == 0
