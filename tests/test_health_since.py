"""`archy health --since REF` (#1114): limit the report to files that differ from a git ref.

The history is built here and every expectation is worked out by hand from it. Each
test that depends on the history first asserts the history holds the case it is
about, so a fixture that drifts cannot make a test quietly stop testing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected_since import changed_since
from archy.cli import main
from archy.gitlog import changed_python_since
from archy.health import compute_health
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_health
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

# Five parameters: one Excess Number of Function Arguments finding (flagged from 5).
SMELLY = "def f(a, b, c, d, e):\n    return a\n"
SECOND_SMELLY = SMELLY + "\n\ndef g(a, b, c, d, e):\n    return b\n"


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def branch(tmp_path: Path) -> Path:
    """`base` tagged, then every kind of change a reviewer's diff can hold.

    Since `base`: `big.py` gains a second smelly function (committed), `old.py` is
    renamed to `renamed.py` (committed), `gone.py` is deleted and `fresh.py` is new
    and untracked (both uncommitted), and a non-Python file changes. `stable.py` is
    smelly and untouched, so it is the file `--since` must leave out.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    init_git_repo(repo)
    for name in ("big", "old", "gone", "stable"):
        (repo / f"{name}.py").write_text(SMELLY)
    (repo / "README.md").write_text("one\n")
    _commit(repo, "base")
    git(repo, "tag", "base")
    (repo / "big.py").write_text(SECOND_SMELLY)
    git(repo, "mv", "old.py", "renamed.py")
    _commit(repo, "edit and rename")
    (repo / "gone.py").unlink()
    (repo / "fresh.py").write_text(SMELLY)
    (repo / "README.md").write_text("two\n")
    return repo


def test_since_scans_exactly_the_changed_files_and_names_the_removed_ones(branch: Path):
    whole = compute_health(branch)
    assert {f.path for f in whole.files} == {"big.py", "renamed.py", "fresh.py", "stable.py"}

    report = compute_health(branch, since="base")

    # big.py has 2 findings, renamed.py 1, fresh.py 1; stable.py is out of scope.
    assert {f.path: f.findings for f in report.files} == {
        "big.py": 2,
        "renamed.py": 1,
        "fresh.py": 1,
    }
    assert report.findings_total == 4
    assert report.since == "base"
    assert report.since_removed == ("gone.py", "old.py")
    assert any("Limited to the 3 Python file(s)" in note for note in report.notes)


def test_a_since_report_carries_its_scope_through_model_dump(branch: Path):
    dumped = compute_health(branch, since="base").model_dump()

    assert dumped["since"] == "base"
    assert dumped["since_removed"] == ("gone.py", "old.py")
    assert dumped["files_scanned"] == 3


def test_a_report_without_since_says_nothing_of_a_window(branch: Path):
    report = compute_health(branch)

    assert report.since is None
    assert report.since_removed == ()
    assert not any("differ from" in note for note in report.notes)


def test_a_ref_that_is_not_a_commit_is_refused_naming_it(branch: Path):
    with pytest.raises(ValueError, match="'no-such-ref' is not a git ref"):
        compute_health(branch, since="no-such-ref")
    # A date is not a ref here: `--since` on this command is a ref, not a window.
    with pytest.raises(ValueError, match="'2020-01-01' is not a git ref"):
        compute_health(branch, since="2020-01-01")


def test_outside_a_git_repository_is_refused(tmp_path: Path):
    (tmp_path / "m.py").write_text(SMELLY)
    with pytest.raises(ValueError, match="is not inside a git repository"):
        compute_health(tmp_path, since="HEAD")


def test_a_ref_with_no_changed_python_file_is_an_empty_report_that_says_so(branch: Path):
    _commit(branch, "everything")
    assert changed_python_since(branch, "HEAD").present == ()  # the window really is empty

    report = compute_health(branch, since="HEAD")

    assert report.files_scanned == 0
    assert report.findings_per_kloc is None
    assert any("it is not a clean result" in note for note in report.notes)


def test_file_and_since_intersect(branch: Path):
    only_big = compute_health(branch, files=("big.py",), since="base")
    assert [f.path for f in only_big.files] == ["big.py"]

    # stable.py exists, so the name is accepted, but it did not change.
    untouched = compute_health(branch, files=("stable.py",), since="base")
    assert untouched.files_scanned == 0
    assert any("it is not a clean result" in note for note in untouched.notes)


def test_paths_are_relative_to_a_project_inside_a_larger_repository(tmp_path: Path):
    repo = tmp_path / "repo"
    sub = repo / "svc"
    sub.mkdir(parents=True)
    init_git_repo(repo)
    (sub / "a.py").write_text(SMELLY)
    (repo / "top.py").write_text(SMELLY)
    _commit(repo, "base")
    (sub / "a.py").write_text(SECOND_SMELLY)
    (repo / "top.py").write_text(SECOND_SMELLY)

    changed = changed_python_since(sub, "HEAD")

    assert changed.present == ("a.py",)  # top.py is outside the project
    assert changed.removed == ()


def test_a_file_removed_only_from_the_index_is_present_and_not_removed(tmp_path: Path):
    repo = tmp_path / "repo"
    package = repo / "pkg"
    package.mkdir(parents=True)
    init_git_repo(repo)
    (package / "acopy.py").write_text(SMELLY)
    _commit(repo, "base")
    git(repo, "rm", "--cached", "pkg/acopy.py")
    assert (package / "acopy.py").is_file()

    changed = changed_python_since(repo, "HEAD")
    files, removed = changed_since(repo, "HEAD")
    report = compute_health(repo, since="HEAD")

    assert changed.present == ("pkg/acopy.py",)
    assert changed.removed == ()
    assert files == [repo / "pkg" / "acopy.py"]
    assert removed == frozenset()
    assert [finding.path for finding in report.files] == ["pkg/acopy.py"]
    assert report.since_removed == ()
    result = CliRunner().invoke(main, ["health", str(repo), "--since", "HEAD"])
    assert "removed since" not in result.stdout


def test_cli_text_lists_removed_files_and_the_scope(branch: Path):
    result = CliRunner().invoke(main, ["health", str(branch), "--since", "base"])

    assert result.exit_code == 0, result.output
    assert "removed since base: gone.py" in result.stdout
    assert "removed since base: old.py" in result.stdout
    assert "# 4 finding(s) in 3 of 3 file(s)" in result.stdout
    assert "stable.py" not in result.stdout


def test_cli_json_carries_since_and_removed(branch: Path):
    result = CliRunner().invoke(
        main, ["health", str(branch), "--since", "base", "--format", "json"]
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["since"] == "base"
    assert payload["since_removed"] == ["gone.py", "old.py"]


def test_cli_refuses_a_bad_ref_with_a_nonzero_exit(branch: Path):
    result = CliRunner().invoke(main, ["health", str(branch), "--since", "no-such-ref"])

    assert result.exit_code != 0
    assert "'no-such-ref' is not a git ref" in result.output


def test_mcp_payload_and_tool_carry_since(branch: Path):
    payload = run_health(branch, since="base")
    assert payload.model_dump()["since_removed"] == ("gone.py", "old.py")

    _content, wire = call_tool(
        create_server(), "archy_health", {"path": str(branch), "since": "base"}
    )
    assert wire is not None
    assert wire["since"] == "base"
    assert wire["since_removed"] == ["gone.py", "old.py"]
    assert wire["files_scanned"] == 3


def test_mcp_refuses_a_bad_ref_with_the_reason(branch: Path):
    with pytest.raises(ToolError, match="'no-such-ref' is not a git ref"):
        call_tool(create_server(), "archy_health", {"path": str(branch), "since": "no-such-ref"})


def test_a_window_where_only_test_files_changed_is_empty_and_says_so(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    init_git_repo(repo)
    (repo / "tests" / "test_a.py").write_text(SMELLY)
    (repo / "m.py").write_text(SMELLY)
    _commit(repo, "base")
    git(repo, "tag", "base")
    (repo / "tests" / "test_a.py").write_text(SECOND_SMELLY)
    # The window holds one Python file, and it is a test file the default scan drops.
    assert changed_python_since(repo, "base").present == ("tests/test_a.py",)

    report = compute_health(repo, since="base")

    assert report.files_scanned == 0
    assert any("it is not a clean result" in note for note in report.notes)
    assert not any("Limited to the" in note for note in report.notes)


@pytest.mark.parametrize("since", ["no-such-ref", "2020-01-01"])
def test_health_invalid_ref_is_refused_before_file_discovery(branch: Path, monkeypatch, since):
    def forbidden_discovery(*_args, **_kwargs):
        raise AssertionError("must refuse before discovering Python files")

    monkeypatch.setattr("archy.health.python_files", forbidden_discovery)
    result = CliRunner().invoke(main, ["health", str(branch), "--since", since])
    assert result.exit_code == 2, result.output
    assert f"{since!r} is not a git ref that resolves to a commit" in result.output


def test_health_missing_repo_is_refused_before_file_discovery(tmp_path: Path, monkeypatch):
    (tmp_path / "m.py").write_text(SMELLY)

    def forbidden_discovery(*_args, **_kwargs):
        raise AssertionError("must refuse before discovering Python files")

    monkeypatch.setattr("archy.health.python_files", forbidden_discovery)
    result = CliRunner().invoke(main, ["health", str(tmp_path), "--since", "HEAD"])
    assert result.exit_code == 2, result.output
    assert "--since compares against a git ref" in result.output
