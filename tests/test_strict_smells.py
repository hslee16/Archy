"""`archy diff --strict --strict-smells` (#1511): a gained smell fails only when asked to."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_runs import apply_strict_smells, run_diff
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool
from tests.smell_diff_helpers import ARGS

WIDE = "def {name}(a, b, c, d, e):\n    return a\n"
REASON = "Excess Number of Function Arguments (5 parameters, flagged at 5 or more)"
DISABLE = f"# archy: disable={ARGS}\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text(WIDE.format(name="f"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _gain_a_smell(root: Path) -> None:
    (root / "pkg" / "n.py").write_text(WIDE.format(name="g"))


def _diff(root: Path, *flags: str, code: int = 0, fmt: str = "text") -> str:
    args = ["diff", str(root), "--since", "HEAD", "--format", fmt, *flags]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == code, result.output
    return result.output


def test_a_gained_smell_is_a_warning_and_exits_zero_by_default(project: Path):
    _gain_a_smell(project)
    out = _diff(project, "--strict", fmt="github")
    assert f"::warning file=pkg/n.py,line=1,title=archy new smell::g: {REASON}" in out
    assert "::error" not in out
    verdict = json.loads(_diff(project, "--strict", fmt="json"))["strict"]
    assert verdict["passed"] is True
    assert verdict["findings"] == []


def test_strict_smells_fails_on_a_gained_smell_and_names_it(project: Path):
    _gain_a_smell(project)
    verdict = json.loads(_diff(project, "--strict", "--strict-smells", fmt="json", code=1))[
        "strict"
    ]
    assert verdict["passed"] is False
    assert [(f["kind"], f["detail"]) for f in verdict["findings"]] == [
        ("smell", f"pkg/n.py:1 g: {REASON}")
    ]
    assert f"pkg/n.py:1 g: {REASON}" in verdict["reason"]
    out = _diff(project, "--strict", "--strict-smells", fmt="github", code=1)
    assert f"::error file=pkg/n.py,line=1,title=archy new smell::g: {REASON}" in out


def test_strict_smells_passes_when_no_smell_is_gained(project: Path):
    (project / "pkg" / "n.py").write_text("x = 1\n")
    verdict = json.loads(_diff(project, "--strict", "--strict-smells", fmt="json"))["strict"]
    assert verdict["passed"] is True
    assert verdict["findings"] == []
    assert verdict["smells_unchecked"] is None


def test_a_moved_and_edited_function_still_counts_as_gained(project: Path):
    """The "possibly moved" label claims no identity, so it does not excuse the finding."""
    (project / "pkg" / "m.py").write_text("")
    (project / "pkg" / "moved.py").write_text("def f(a, b, c, d, e):\n    return b\n")
    smells = json.loads(_diff(project, "--strict", "--strict-smells", fmt="json", code=1))
    assert smells["smells"]["possibly_moved"] != []
    assert smells["strict"]["passed"] is False


def test_strict_smells_fails_when_a_removed_directive_exposes_a_smell(project: Path):
    """#1613: the finding was known, but the change made it actionable again."""
    (project / "pkg" / "m.py").write_text(DISABLE + WIDE.format(name="f"))
    git(project, "add", "-A")
    git(project, "commit", "-qm", "suppressed")
    (project / "pkg" / "m.py").write_text(WIDE.format(name="f"))

    out = _diff(project, "--strict", fmt="github")
    assert (
        f"::warning file=pkg/m.py,line=1,title=archy smell no longer suppressed::f: {REASON}" in out
    )
    assert "::error" not in out

    verdict = json.loads(_diff(project, "--strict", "--strict-smells", fmt="json", code=1))[
        "strict"
    ]
    assert verdict["passed"] is False
    assert [(f["kind"], f["detail"]) for f in verdict["findings"]] == [
        ("smell", f"pkg/m.py:1 f: {REASON}")
    ]
    assert (
        f"::error file=pkg/m.py,line=1,title=archy smell no longer suppressed::f: {REASON}"
        in _diff(project, "--strict", "--strict-smells", fmt="github", code=1)
    )


def test_the_flag_without_strict_is_refused(project: Path):
    out = _diff(project, "--strict-smells", code=2)
    assert "--strict-smells applies to --strict" in out


def test_a_baseline_that_cannot_compare_smells_says_so_and_does_not_fail(project: Path):
    committed = project / "committed.json"
    result = CliRunner().invoke(
        main, ["snapshot", str(project), "--findings-only", "--out", str(committed)]
    )
    assert result.exit_code == 0, result.output
    _gain_a_smell(project)
    args = ["diff", str(project), "--baseline", str(committed), "--strict", "--strict-smells"]
    result = CliRunner().invoke(main, [*args, "--format", "json"])
    assert result.exit_code == 0, result.output
    verdict = json.loads(result.output)["strict"]
    assert verdict["passed"] is True
    assert "the smells were not compared" in verdict["smells_unchecked"]
    assert verdict["smells_unchecked"] in verdict["reason"]


def test_mcp_fails_on_a_gained_smell_only_with_strict_smells(project: Path):
    _gain_a_smell(project)
    server = create_server()
    base = {"path": str(project), "since": "HEAD", "strict": True}
    _, plain = call_tool(server, "archy_diff", base)
    assert plain is not None and plain["result"]["strict"]["passed"] is True
    _, strict = call_tool(server, "archy_diff", {**base, "strict_smells": True})
    assert strict is not None
    verdict = strict["result"]["strict"]
    assert verdict["passed"] is False
    assert [f["kind"] for f in verdict["findings"]] == ["smell"]


def test_mcp_refuses_strict_smells_without_strict(project: Path):
    report = run_diff(project, since="HEAD")
    refused = apply_strict_smells(report, strict=False)
    assert refused.model_dump() == {"error": "`strict_smells` applies to `strict=True`; set both."}
