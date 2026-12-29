"""`diff --since REF` names how many Python files differ, so an empty change is no pass (#1188)."""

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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`pkg` with two modules, committed and clean."""
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    for name in ("__init__", "a", "b"):
        (root / "pkg" / f"{name}.py").write_text("")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _diff(repo: Path, *args: str) -> str:
    result = CliRunner().invoke(main, ["diff", str(repo), "--since", "HEAD", *args])
    assert result.exit_code == 0, result.output
    return result.output


def test_a_clean_tree_says_nothing_was_compared(repo: Path):
    assert "# no Python files differ from HEAD; there was nothing to compare" in _diff(repo)


def test_a_changed_file_gives_a_different_headline(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")

    out = _diff(repo)

    assert "# 1 Python file(s) differ from HEAD" in out
    assert "nothing to compare" not in out


def test_the_count_is_in_the_json(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")
    (repo / "pkg" / "new.py").write_text("")
    (repo / "pkg" / "b.py").unlink()

    since = json.loads(_diff(repo, "--format", "json"))["since_change"]

    assert since["files"] == 3, "a modified, new.py added and b.py removed"
    assert since["ref"] == "HEAD"


def test_a_non_python_change_is_not_counted(repo: Path):
    (repo / "README.md").write_text("x")

    assert json.loads(_diff(repo, "--format", "json"))["since_change"]["files"] == 0


def test_a_baseline_file_run_has_no_count(repo: Path):
    base = repo / "base.json"
    CliRunner().invoke(main, ["snapshot", str(repo), "--findings-only", "--out", str(base)])
    result = CliRunner().invoke(
        main, ["diff", str(repo), "--baseline", str(base), "--format", "json"]
    )

    assert json.loads(result.output)["since_change"] is None


def test_the_mcp_payload_carries_it_on_the_wire(repo: Path):
    (repo / "pkg" / "a.py").write_text("X = 1\n")

    _, structured = call_tool(create_server(), "archy_diff", {"path": str(repo), "since": "HEAD"})

    assert structured is not None
    assert structured["result"]["since_change"]["files"] == 1


def test_the_mcp_strict_path_keeps_it(repo: Path):
    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(repo), "since": "HEAD", "strict": True}
    )

    assert structured is not None
    assert structured["result"]["since_change"]["files"] == 0


_NOTHING = "# no Python files differ from HEAD; there was nothing to compare"
_CONFIG_ONLY = "# no Python files differ from HEAD, but archy.yaml does"


def _commit_config(repo: Path, rel: str) -> Path:
    config = repo / rel
    config.write_text("exclude: []\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", rel)
    return config


@pytest.mark.parametrize("folder", [".", "pkg"], ids=["at-path", "above-path"])
def test_a_changed_config_is_something_to_compare(repo: Path, folder: str):
    """An `exclude:` moves the score with no Python file touched (#1920)."""
    config = repo / "archy.yaml"
    config.write_text("exclude: [b]\n")
    assert _CONFIG_ONLY in _diff(repo / folder), "added"

    _commit_config(repo, "archy.yaml")
    assert _NOTHING in _diff(repo / folder), "unchanged"

    config.write_text("exclude: [b]\n")
    assert _CONFIG_ONLY in _diff(repo / folder), "edited"

    config.unlink()
    assert _CONFIG_ONLY in _diff(repo / folder), "removed"


def test_only_the_config_that_governs_the_path_counts(repo: Path):
    """`pkg/archy.yaml` is the nearest to `pkg`, so the one above it is not read there."""
    _commit_config(repo, "archy.yaml")
    _commit_config(repo, "pkg/archy.yaml")
    (repo / "archy.yaml").write_text("exclude: [b]\n")

    assert _NOTHING in _diff(repo / "pkg")
    assert _CONFIG_ONLY in _diff(repo)

    (repo / "pkg" / "archy.yaml").unlink()
    assert _CONFIG_ONLY in _diff(repo / "pkg")


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_linked_config_counts_when_the_link_or_its_target_changed(repo: Path):
    (repo / "conf").mkdir()
    link = repo / "archy.yaml"
    link.symlink_to("conf/shared.yaml")
    _commit_config(repo, "conf/other.yaml")
    target = _commit_config(repo, "conf/shared.yaml")
    assert _NOTHING in _diff(repo)

    target.write_text("exclude: [b]\n")
    assert _CONFIG_ONLY in _diff(repo), "target"

    git(repo, "checkout", "-q", "--", ".")
    link.unlink()
    link.symlink_to("conf/other.yaml")
    assert _CONFIG_ONLY in _diff(repo), "link"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
@pytest.mark.parametrize(
    ("name", "headline"),
    [
        ("loop", _NOTHING),
        ("loop.py", "# 1 Python file(s) differ from HEAD"),
        ("archy.yaml", _CONFIG_ONLY),
    ],
)
def test_a_link_to_itself_does_not_stop_the_report(repo: Path, name: str, headline: str):
    """`Path.resolve()` raises RuntimeError on such a link before Python 3.13."""
    (repo / name).symlink_to(name)

    assert headline in _diff(repo)


def test_a_changed_file_is_counted_beside_a_changed_config(repo: Path):
    (repo / "archy.yaml").write_text("exclude: []\n")
    (repo / "pkg" / "a.py").write_text("X = 1\n")

    assert "# 1 Python file(s) differ from HEAD" in _diff(repo)


def test_json_and_mcp_say_that_only_the_config_changed(repo: Path):
    (repo / "archy.yaml").write_text("exclude: []\n")

    _, structured = call_tool(create_server(), "archy_diff", {"path": str(repo), "since": "HEAD"})
    assert structured is not None

    for since in (
        json.loads(_diff(repo, "--format", "json"))["since_change"],
        structured["result"]["since_change"],
    ):
        assert since == {"ref": "HEAD", "files": 0, "note": _CONFIG_ONLY.removeprefix("# ")}
