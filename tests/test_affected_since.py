"""`affected --since REF` reads the changed files from git and knows what it deleted (#1179)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_affected_since
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

CONFIG = "affected:\n  run_all_when_changed:\n    - pyproject.toml\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """pkg.foo <- pkg.bar <- tests.test_bar, committed; edits are made by each test."""
    init_git_repo(tmp_path)
    for rel, text in {
        "pkg/__init__.py": "",
        "pkg/foo.py": "X = 1\n",
        "pkg/bar.py": "from pkg import foo\n",
        "pkg/lone.py": "Z = 1\n",
        "tests/__init__.py": "",
        "tests/test_bar.py": "from pkg import bar\n",
        "tests/test_lone.py": "from pkg import lone\n",
        "pyproject.toml": "",
        "archy.yaml": CONFIG,
    }.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def _since(repo: Path, ref: str = "HEAD") -> dict:
    result = CliRunner().invoke(main, ["affected", str(repo), "--since", ref, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_a_renamed_file_is_deleted_under_its_old_name_and_changed_under_its_new(repo: Path):
    git(repo, "mv", "pkg/foo.py", "pkg/foo2.py")
    payload = _since(repo)
    assert payload["changed"] == ["pkg.foo2"]
    assert [Path(p).name for p in payload["deleted"]] == ["foo.py"]
    assert payload["unresolved"] == []
    assert payload["unresolved_hints"] == []


def test_without_git_the_same_old_name_reads_as_a_typo(repo: Path):
    """The fixture reaches the branch: find_affected alone guesses a typo for the old name."""
    git(repo, "mv", "pkg/foo.py", "pkg/foo2.py")
    result = find_affected(
        build_graph(repo), [repo / "pkg" / "foo.py", repo / "pkg" / "foo2.py"], project_root=repo
    )
    assert [Path(p).name for p in result.unresolved] == ["foo.py"]
    assert result.deleted == ()


@pytest.mark.parametrize("from_child", [False, True])
def test_relative_project_anchors_deleted_file_once(repo: Path, monkeypatch, from_child: bool):
    git(repo, "mv", "pkg/foo.py", "pkg/foo2.py")
    monkeypatch.chdir(repo / "pkg" if from_child else repo.parent)
    project = Path("..") if from_child else Path(repo.name)
    expected = str(project / "pkg" / "foo.py")

    payload = _since(project)
    assert payload["deleted"] == [expected]
    assert payload["changed"] == ["pkg.foo2"]
    assert payload["unresolved"] == []
    result = run_affected_since(project, since="HEAD", depth=None, test_filter=None)
    assert [str(p) for p in result.deleted] == [expected]


def test_a_deleted_file_is_deleted(repo: Path):
    git(repo, "rm", "-q", "pkg/lone.py")
    payload = _since(repo)
    assert [Path(p).name for p in payload["deleted"]] == ["lone.py"]
    assert payload["unresolved"] == []


def test_committed_edited_and_untracked_files_all_count(repo: Path):
    (repo / "pkg" / "foo.py").write_text("X = 2\n")
    git(repo, "commit", "-q", "-am", "edit foo")
    (repo / "pkg" / "lone.py").write_text("Z = 2\n")
    (repo / "pkg" / "new.py").write_text("N = 1\n")
    payload = _since(repo, "HEAD~1")
    assert payload["changed"] == ["pkg.foo", "pkg.lone", "pkg.new"]
    assert payload["impacted_tests"] == ["tests.test_bar", "tests.test_lone"]


def test_a_non_python_file_can_trigger_the_whole_suite(repo: Path):
    (repo / "pyproject.toml").write_text("[project]\n")
    payload = _since(repo)
    assert payload["run_all_matches"] == [{"file": "pyproject.toml", "pattern": "pyproject.toml"}]
    assert payload["impacted_tests"] == ["tests.test_bar", "tests.test_lone"]


def test_a_ref_that_is_not_a_commit_is_refused_with_the_reason(repo: Path):
    result = CliRunner().invoke(main, ["affected", str(repo), "--since", "no-such-ref"])
    assert result.exit_code == 2
    assert "'no-such-ref' is not a git ref that resolves to a commit" in result.output


@pytest.mark.parametrize("extra", [["pkg/foo.py"], ["--stdin"]])
def test_since_cannot_be_combined_with_files_or_stdin(repo: Path, extra: list[str]):
    result = CliRunner().invoke(main, ["affected", str(repo), "--since", "HEAD", *extra])
    assert result.exit_code == 2
    assert "--since reads the changed files from git; drop FILES and --stdin." in result.output


def test_the_mcp_run_gives_the_same_answer_serialized(repo: Path):
    git(repo, "mv", "pkg/foo.py", "pkg/foo2.py")
    payload = run_affected_since(repo, since="HEAD", depth=None, test_filter=None).model_dump()
    assert payload["changed"] == ("pkg.foo2",)
    assert [Path(p).name for p in payload["deleted"]] == ["foo.py"]
    assert payload["deleted_reason"]


def test_the_mcp_tool_takes_since_and_refuses_the_misuses_with_their_reason(repo: Path):
    server = create_server()
    args = {"path": str(repo), "mode": "affected", "since": "HEAD"}
    git(repo, "rm", "-q", "pkg/lone.py")
    _, structured = call_tool(server, "archy_impact", args)
    assert structured is not None
    assert [Path(p).name for p in structured["result"]["deleted"]] == ["lone.py"]
    refusals = (
        ({**args, "files": ["pkg/foo.py"]}, "do not pass files with it"),
        ({**args, "mode": "blast"}, "since needs mode='affected'"),
        ({**args, "since": "no-such-ref"}, "'no-such-ref' is not a git ref"),
    )
    for bad, message in refusals:
        with pytest.raises(ToolError, match=message):
            call_tool(server, "archy_impact", bad)


def test_the_direct_run_pins_the_refusal_text(repo: Path):
    with pytest.raises(ValueError, match="'no-such-ref' is not a git ref"):
        run_affected_since(repo, since="no-such-ref", depth=None, test_filter=None)


@pytest.mark.parametrize(
    "config",
    [
        "layers: [oops]",
        "forbidden: []",
        "",
        "max_modules: -5",
        "affected:\n  run_all_when_changed: 5",
        "layers:\n  api: [oops",
    ],
)
@pytest.mark.parametrize(
    "args", [["pkg/foo.py"], ["pkg/foo.py", "-q"], ["pkg/foo.py", "--json"], ["--since", "HEAD"]]
)
def test_affected_refuses_invalid_config(repo: Path, config: str, args: list[str]):
    (repo / "archy.yaml").write_text(config)
    result = CliRunner().invoke(main, ["affected", str(repo), *args])
    assert result.exit_code == 2, result.exception
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert "archy.yaml" in result.stderr
    assert "Traceback" not in result.stderr


def test_mcp_affected_refuses_invalid_config(repo: Path):
    (repo / "archy.yaml").write_text("layers: [oops]")
    with pytest.raises(ToolError, match="must be a mapping"):
        call_tool(
            create_server(),
            "archy_impact",
            {"path": str(repo), "files": ["pkg/foo.py"], "mode": "affected"},
        )
