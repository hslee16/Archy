"""A ref that cannot be scanned is reported without the temporary checkout's path (#1563)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

LAYERS = "layers:\n  app:\n    modules: [pkg.**]\n"


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", ".")
    git(repo, "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A project whose `archy.yaml` had a bad key one commit ago and is fine now."""
    init_git_repo(tmp_path)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "archy.yaml").write_text(LAYERS + "forbidden: []\n")
    _commit(tmp_path, "bad")
    (tmp_path / "archy.yaml").write_text(LAYERS)
    _commit(tmp_path, "good")
    return tmp_path


def _assert_explains_the_ref(message: str) -> None:
    assert message.startswith("the project at 'HEAD~1' could not be scanned: ")
    assert "in the top level of archy.yaml: `forbidden`" in message
    assert message.endswith("not the working tree; compare with another ref.")
    assert "archy-at-ref" not in message


def test_diff_since_on_the_command_line(repo: Path):
    result = CliRunner().invoke(main, ["diff", str(repo), "--since", "HEAD~1"])

    assert result.exit_code != 0
    _assert_explains_the_ref(result.output.strip().removeprefix("Error: "))


def test_diff_since_over_mcp(repo: Path):
    _content, wire = call_tool(
        create_server(), "archy_diff", {"path": str(repo), "since": "HEAD~1"}
    )

    assert wire is not None
    _assert_explains_the_ref(wire.get("result", wire)["error"])


def test_score_comparison_states_the_reason_once(repo: Path):
    args = ["score", str(repo), "--compare-to", "HEAD~1", "--format", "json"]

    result = CliRunner().invoke(main, args)

    text = json.dumps(json.loads(result.stdout))
    assert text.count("could not be scanned") == 1
    assert "archy-at-ref" not in text
    assert "compare with another ref" not in text


def test_outside_a_repository_is_still_refused_plainly(tmp_path: Path):
    result = CliRunner().invoke(main, ["diff", str(tmp_path), "--since", "HEAD"])

    assert isinstance(result.exception, SystemExit)
    assert "is not inside a git repository" in result.output


def test_a_config_above_the_project_folder_is_named_from_the_repository(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "sub" / "pkg").mkdir(parents=True)
    (tmp_path / "sub" / "pkg" / "__init__.py").write_text("")
    (tmp_path / "archy.yaml").write_text("layers: [\n")
    _commit(tmp_path, "bad")
    (tmp_path / "archy.yaml").write_text(LAYERS)
    _commit(tmp_path, "good")

    result = CliRunner().invoke(main, ["diff", str(tmp_path / "sub"), "--since", "HEAD~1"])

    assert "could not parse YAML at archy.yaml" in result.output
    assert "archy-at-ref" not in result.output


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
@pytest.mark.parametrize(
    ("link", "target", "said"),
    [
        ("c.py", "c.py", "the project at 'HEAD~1' could not be scanned"),
        ("out.py", "../../outside.py", "could not extract 'HEAD~1' from git"),
    ],
    ids=["loop", "out of the repository"],
)
def test_a_bad_link_at_the_ref_is_refused_without_the_path(
    tmp_path: Path, link: str, target: str, said: str
):
    init_git_repo(tmp_path)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / link).symlink_to(target)
    _commit(tmp_path, "linked")
    (tmp_path / "pkg" / link).unlink()
    _commit(tmp_path, "gone")

    result = CliRunner().invoke(main, ["diff", str(tmp_path), "--since", "HEAD~1"])

    assert isinstance(result.exception, SystemExit)
    assert said in result.output
    assert "archy-at-ref" not in result.output
