"""A carried smell whose value rose is listed, not silently carried (#1910)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool
from tests.smell_diff_helpers import compare, wide

SIX = "def f(a, b, c, d, e, g):\n    return a\n"
FIVE = wide("f")


def test_a_carried_finding_that_rose_is_listed_with_both_values(tmp_path: Path):
    """5 parameters before, 6 after: over the threshold both times."""
    diff = compare(tmp_path, {"m.py": FIVE}, {"m.py": SIX})

    assert diff.gained == diff.cleared == ()
    [w] = diff.worsened
    assert (w.path, w.line, w.function, w.before, w.after) == ("m.py", 1, "f", 5, 6)
    assert diff.model_dump()["worsened"][0]["after"] == 6


def test_an_unchanged_or_shrunk_finding_is_not_worsened(tmp_path: Path):
    assert compare(tmp_path / "same", {"m.py": FIVE}, {"m.py": FIVE}).worsened == ()
    assert compare(tmp_path / "less", {"m.py": SIX}, {"m.py": FIVE}).worsened == ()


def test_a_suppressed_finding_that_rose_is_not_listed(tmp_path: Path):
    hidden = "# archy: disable=Excess Number of Function Arguments\n"

    diff = compare(tmp_path, {"m.py": hidden + FIVE}, {"m.py": hidden + SIX})

    assert diff.worsened == ()


def _twins(first: int, second: int) -> str:
    """One name defined in both arms of an `if`, with the given parameter counts."""
    a = ", ".join(f"a{i}" for i in range(first))
    b = ", ".join(f"b{i}" for i in range(second))
    return f"if A:\n    def f({a}):\n        return 1\nelse:\n    def f({b}):\n        return 2\n"


def test_two_edited_functions_of_one_name_list_no_growth(tmp_path: Path):
    """The 7-parameter one is deleted and the 9-parameter one shrinks to 8. Pairing
    by position would read the survivor as 7 -> 8."""
    one = "def f(a, b, c, d, e, g, h, i):\n    return 3\n"

    diff = compare(tmp_path, {"m.py": _twins(7, 9)}, {"m.py": one})

    assert len(diff.cleared) == 1
    assert diff.worsened == ()


def test_an_untouched_twin_does_not_hide_the_one_that_grew(tmp_path: Path):
    diff = compare(tmp_path, {"m.py": _twins(6, 7)}, {"m.py": _twins(6, 8)})

    assert [(w.before, w.after) for w in diff.worsened] == [(7, 8)]


def _stubs(*counts: int) -> str:
    """One function of one name and one body per parameter count."""
    return "".join(f"def f({', '.join(f'a{i}' for i in range(n))}):\n    ...\n\n\n" for n in counts)


def test_deleting_one_of_several_stubs_lists_no_growth(tmp_path: Path):
    diff = compare(tmp_path, {"m.py": _stubs(6, 8, 10)}, {"m.py": _stubs(8, 10)})

    assert [f.value for f in diff.cleared] == [6]
    assert diff.worsened == ()


def test_reordering_stubs_lists_no_growth(tmp_path: Path):
    diff = compare(tmp_path, {"m.py": _stubs(6, 9)}, {"m.py": _stubs(9, 6)})

    assert diff.worsened == ()


def test_stubs_that_all_changed_their_parameters_list_no_growth(tmp_path: Path):
    """Neither side has a parameter list in common, so pairing would be by position."""
    diff = compare(tmp_path, {"m.py": _stubs(6, 10)}, {"m.py": _stubs(9, 7)})

    assert diff.worsened == ()


def test_a_twin_added_beside_one_lists_no_growth(tmp_path: Path):
    one = "def f(a, b, c, d, e, g, h):\n    return 3\n"

    diff = compare(tmp_path, {"m.py": one}, {"m.py": _twins(9, 8)})

    assert diff.worsened == ()


def _grown_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text(FIVE)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    (root / "pkg" / "m.py").write_text(SIX)
    return root


def _diff(root: Path, *args: str) -> str:
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", *args])
    assert result.exit_code == 0, result.output
    return result.output


def test_every_surface_says_it_and_the_verdict_is_unchanged(tmp_path: Path):
    root = _grown_repo(tmp_path)

    text = _diff(root, "--strict", "--strict-smells")
    payload = json.loads(_diff(root, "--strict", "--strict-smells", "--format", "json"))
    arguments = {"path": str(root), "since": "HEAD", "strict": True, "strict_smells": True}
    _content, mcp = call_tool(create_server(), "archy_diff", arguments)
    assert mcp is not None
    mcp = mcp.get("result", mcp)

    assert "# smells: +0 gained, -0 cleared, 1 worsened (never fails)\n" in text
    assert "  * pkg/m.py:1 f: Excess Number of Function Arguments 5 -> 6 " in text
    assert "never fails the diff" not in text
    assert "smells worsened 1" in payload["summary"]["headline"]
    for data in (payload, mcp):
        assert data["strict"]["passed"] is True
        assert data["strict"]["smells_gated"] is True
        assert [(w["before"], w["after"]) for w in data["smells"]["worsened"]] == [(5, 6)]


def test_without_the_smell_gate_the_line_still_says_report_only(tmp_path: Path):
    root = _grown_repo(tmp_path)

    for args in ((), ("--strict",)):
        assert "1 worsened (report only, never fails the diff)" in _diff(root, *args)
