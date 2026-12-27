"""A gained and a cleared smell that may be one moved-and-edited function (#1467)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.smell_compare import PossibleMove, SmellDiff, SmellInventory, compare_smells
from archy.smell_diff import collect_smells
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

ARGS = "Excess Number of Function Arguments"
CONDITION = "Complex Conditional"


def wide(name: str, body: str = "return a", params: str = "a, b, c, d, e") -> str:
    return f"def {name}({params}):\n    {body}\n"


def _tree(root: Path, files: dict[str, str]) -> SmellInventory:
    root.mkdir(parents=True)
    for rel, source in files.items():
        (root / rel).write_text(source)
    return collect_smells(root)


def _compare(tmp_path: Path, before: dict[str, str], after: dict[str, str]) -> SmellDiff:
    diff = compare_smells(_tree(tmp_path / "before", before), _tree(tmp_path / "after", after))
    assert diff.compared
    return diff


def test_a_function_moved_and_edited_is_labelled_and_still_counted_twice(tmp_path: Path):
    """The body changes, so the fingerprint no longer pairs the two; the name, the
    smell and the parameter names are what make the label."""
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"other.py": wide("f", "return b")})
    assert diff.possibly_moved == (
        PossibleMove(smell=ARGS, function="f", cleared_path="m.py", gained_path="other.py"),
    )
    assert [f.path for f in diff.gained] == ["other.py"]
    assert [f.path for f in diff.cleared] == ["m.py"]


def test_other_parameter_names_are_not_labelled(tmp_path: Path):
    after = {"other.py": wide("f", "return b", "a, b, c, d, e, g")}
    diff = _compare(tmp_path, {"m.py": wide("f")}, after)
    assert (len(diff.gained), len(diff.cleared)) == (1, 1)
    assert diff.possibly_moved == ()


def test_another_name_is_not_labelled(tmp_path: Path):
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"other.py": wide("h", "return b")})
    assert (len(diff.gained), len(diff.cleared)) == (1, 1)
    assert diff.possibly_moved == ()


def test_only_the_gained_smell_the_cleared_one_shares_is_labelled(tmp_path: Path):
    """`f` moves and also gains a second smell. The argument count is labelled; the
    complex condition has no cleared counterpart, so it is a plain gain."""
    after = {"other.py": wide("f", "if a and b and c and d:\n        return a\n    return b")}
    diff = _compare(tmp_path, {"m.py": wide("f")}, after)
    assert {f.smell for f in diff.gained} == {ARGS, CONDITION}
    assert [m.smell for m in diff.possibly_moved] == [ARGS]


def test_one_gained_finding_takes_one_of_two_same_named_cleared_ones(tmp_path: Path):
    """Two unrelated `f` are cleared and one is gained: one label, never a merge."""
    before = {"a.py": wide("f"), "b.py": wide("f", "return b")}
    diff = _compare(tmp_path, before, {"c.py": wide("f", "return c")})
    assert (len(diff.gained), len(diff.cleared)) == (1, 2)
    assert diff.possibly_moved == (
        PossibleMove(smell=ARGS, function="f", cleared_path="a.py", gained_path="c.py"),
    )


def test_one_cleared_finding_is_taken_by_only_one_of_two_same_named_gained_ones(tmp_path: Path):
    after = {"c.py": wide("f", "return c"), "d.py": wide("f", "return d")}
    diff = _compare(tmp_path, {"a.py": wide("f")}, after)
    assert (len(diff.gained), len(diff.cleared)) == (2, 1)
    assert diff.possibly_moved == (
        PossibleMove(smell=ARGS, function="f", cleared_path="a.py", gained_path="c.py"),
    )


def test_nothing_is_labelled_when_nothing_is_gained(tmp_path: Path):
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"m.py": ""})
    assert (len(diff.gained), len(diff.cleared)) == (0, 1)
    assert diff.possibly_moved == ()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text(wide("f"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    # Move `f` to another file and edit it.
    (root / "pkg" / "m.py").write_text("")
    (root / "pkg" / "moved.py").write_text(wide("f", "return b"))
    return root


MOVE = {
    "smell": ARGS,
    "function": "f",
    "cleared_path": "pkg/m.py",
    "gained_path": "pkg/moved.py",
}


def test_cli_text_labels_both_lines(project: Path):
    # A second, unrelated gain: it must not pick up the label.
    (project / "pkg" / "extra.py").write_text(wide("g", "return b"))
    result = CliRunner().invoke(main, ["diff", str(project), "--since", "HEAD"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "# smells: +2 gained, -1 cleared (report only, never fails the diff)" in lines
    (plain,) = [ln for ln in lines if ln.startswith("  + pkg/extra.py:1 g:")]
    assert "possibly moved" not in plain
    plus = [ln for ln in lines if ln.startswith("  + pkg/moved.py:1 f:")]
    minus = [ln for ln in lines if ln.startswith("  - pkg/m.py:1 f:")]
    assert [ln.endswith("(possibly moved)") for ln in plus + minus] == [True, True]


def test_cli_json_lists_the_possible_move(project: Path):
    result = CliRunner().invoke(main, ["diff", str(project), "--since", "HEAD", "--format", "json"])
    assert result.exit_code == 0, result.output
    smells = json.loads(result.output)["smells"]
    assert smells["possibly_moved"] == [MOVE]
    assert (len(smells["gained"]), len(smells["cleared"])) == (1, 1)


def test_mcp_payload_lists_the_possible_move(project: Path):
    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(project), "since": "HEAD"}
    )
    assert structured is not None
    assert structured["result"]["smells"]["possibly_moved"] == [MOVE]
