"""`archy health --churn` (#1113): findings weighted by how often their files change.

The repository is built here and every number is worked by hand.

    busy.py     9 commits, 1 finding
    flagged.py  1 commit,  3 findings
    clean.py   10 commits, 0 findings

findings_per_commit = (9*1 + 1*3 + 10*0) / (9 + 1 + 10) = 12 / 20 = 0.6.
Weighted over only the files with findings it would be (9 + 3) / 10 = 1.2, and the
plain mean of the findings per file 4 / 3 = 1.333, so neither weighting can pass for it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.health import compute_health
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_health
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

FIVE = "def f{n}(a, b, c, d, e):\n    return a\n"


def _touch(repo: Path, name: str, times: int, *, first: str) -> None:
    """`times` commits that touch `name`, the first one creating it with `first`."""
    path = repo / name
    path.write_text(first)
    for i in range(times):
        if i:
            path.write_text(path.read_text() + f"# edit {i}\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"{name} {i}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    init_git_repo(root)
    _touch(root, "busy.py", 9, first=FIVE.format(n=0))
    _touch(root, "flagged.py", 1, first="".join(FIVE.format(n=n) for n in range(3)))
    _touch(root, "clean.py", 10, first="X = 1\n")
    return root


def _commits(report) -> dict[str, int | None]:
    return {f.path: f.commits for f in report.files}


def test_the_fixture_has_the_counts_the_expectation_is_worked_from(repo: Path):
    report = compute_health(repo, churn=True)

    assert {f.path: f.findings for f in report.files} == {
        "busy.py": 1,
        "clean.py": 0,
        "flagged.py": 3,
    }
    assert _commits(report) == {"busy.py": 9, "clean.py": 10, "flagged.py": 1}


def test_findings_per_commit_is_commits_times_findings_over_commits(repo: Path):
    assert compute_health(repo, churn=True).findings_per_commit == 0.6


def test_without_churn_nothing_is_measured_and_the_number_is_null(repo: Path):
    report = compute_health(repo)

    assert report.findings_per_commit is None
    assert set(_commits(report).values()) == {None}


def test_an_untracked_file_has_zero_commits_not_a_missing_count(repo: Path):
    (repo / "new.py").write_text(FIVE.format(n=0))

    report = compute_health(repo, churn=True)

    assert _commits(report)["new.py"] == 0
    # It adds a finding but no commit-touch, so the number is unchanged.
    assert report.findings_per_commit == 0.6


def test_cli_prints_the_number_and_json_carries_it_and_each_count(repo: Path):
    text = CliRunner().invoke(main, ["health", str(repo), "--churn"])
    assert text.exit_code == 0, text.output
    assert "0.6 findings per commit (churn-weighted)" in text.output

    result = CliRunner().invoke(main, ["health", str(repo), "--churn", "--format", "json"])
    payload = json.loads(result.output)
    assert payload["findings_per_commit"] == 0.6
    assert {f["path"]: f["commits"] for f in payload["files"]} == {
        "busy.py": 9,
        "clean.py": 10,
        "flagged.py": 1,
    }

    plain = CliRunner().invoke(main, ["health", str(repo), "--format", "json"])
    assert json.loads(plain.output)["findings_per_commit"] is None


def test_mcp_payload_and_wire_carry_the_number(repo: Path):
    assert run_health(repo, churn=True).model_dump()["findings_per_commit"] == 0.6

    _content, wire = call_tool(create_server(), "archy_health", {"path": str(repo), "churn": True})
    assert wire is not None
    assert wire["findings_per_commit"] == 0.6
    assert {f["path"]: f["commits"] for f in wire["files"]}["busy.py"] == 9


def test_outside_a_repository_churn_is_refused_on_every_surface(tmp_path: Path):
    (tmp_path / "m.py").write_text(FIVE.format(n=0))
    reason = "is not inside a git repository"

    result = CliRunner().invoke(main, ["health", str(tmp_path), "--churn"])
    assert result.exit_code != 0
    assert reason in result.output
    with pytest.raises(ValueError, match=reason):
        compute_health(tmp_path, churn=True)
    with pytest.raises(ToolError, match=reason):
        call_tool(create_server(), "archy_health", {"path": str(tmp_path), "churn": True})
    # The same project without --churn is fine: only the history is missing.
    assert CliRunner().invoke(main, ["health", str(tmp_path)]).exit_code == 0


def test_a_repository_with_no_commits_is_refused_with_that_reason(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text(FIVE.format(n=0))

    result = CliRunner().invoke(main, ["health", str(tmp_path), "--churn"])

    assert result.exit_code != 0
    assert "has no commits yet" in result.output
