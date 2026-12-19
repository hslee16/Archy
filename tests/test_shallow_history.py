"""A shallow clone's churn is truncated, and every surface that shows churn says so (#756)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.gitlog import is_shallow_history
from archy.hotspots import git_churn
from archy.mcp_runs_git import run_what_to_refactor_next
from archy.refactor_notes import SHALLOW_HISTORY_NOTE


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _write(path: Path, value: int) -> None:
    path.write_text(f"def f(x):\n    if x:\n        return {value}\n    return 0\n")


@pytest.fixture
def clones(tmp_path: Path) -> tuple[Path, Path]:
    """(full repo, its `--depth 1` clone): a.py has 5 commits, b.py has 1."""
    full = tmp_path / "full"
    (full / "pkg").mkdir(parents=True)
    _git(full, "init", "-q")
    (full / "pkg" / "__init__.py").write_text("")
    _write(full / "pkg" / "a.py", 0)
    _write(full / "pkg" / "b.py", 0)
    _git(full, "add", "-A")
    _git(full, "commit", "-qm", "init")
    for i in range(1, 5):
        _write(full / "pkg" / "a.py", i)
        _git(full, "commit", "-qam", f"a{i}")
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{full}", str(shallow))
    # The fixture must truncate: git says shallow, and real churn is more than 1.
    assert _git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    assert _git(full, "rev-parse", "--is-shallow-repository") == "false"
    assert max((git_churn(full) or {}).values()) == 5
    assert max((git_churn(shallow) or {}).values()) == 1
    return full, shallow


def _json(path: Path, *args: str) -> dict:
    result = CliRunner().invoke(main, [*args, str(path), "--format", "json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_is_shallow_history(clones: tuple[Path, Path], tmp_path: Path):
    full, shallow = clones
    assert is_shallow_history(shallow) is True
    assert is_shallow_history(full) is False
    assert is_shallow_history(tmp_path / "not-a-repo-dir-that-exists") is False


@pytest.mark.parametrize("command", ["hotspots", "what-to-refactor-next"])
def test_cli_json_flags_shallow_history(clones: tuple[Path, Path], command: str):
    full, shallow = clones
    truncated = _json(shallow, command)
    assert truncated["shallow_history"] is True
    assert SHALLOW_HISTORY_NOTE in truncated["note"]
    complete = _json(full, command)
    assert complete["shallow_history"] is False
    assert SHALLOW_HISTORY_NOTE not in (complete["note"] or "")


@pytest.mark.parametrize("command", ["hotspots", "what-to-refactor-next"])
def test_cli_text_says_the_history_is_shallow(clones: tuple[Path, Path], command: str):
    full, shallow = clones
    truncated = CliRunner().invoke(main, [command, str(shallow)])
    assert truncated.exit_code == 0, truncated.output
    assert SHALLOW_HISTORY_NOTE in truncated.output
    complete = CliRunner().invoke(main, [command, str(full)])
    assert SHALLOW_HISTORY_NOTE not in complete.output


def test_coupling_flags_shallow_history(clones: tuple[Path, Path]):
    full, shallow = clones
    truncated = _json(shallow, "coupling")
    assert truncated["shallow_history"] is True
    assert SHALLOW_HISTORY_NOTE in truncated["note"]
    assert _json(full, "coupling")["shallow_history"] is False


def test_mcp_payload_carries_shallow_history_on_the_wire(clones: tuple[Path, Path]):
    full, shallow = clones
    truncated = run_what_to_refactor_next(shallow, top_n=20, since=None, min_risk=0.0)
    dumped = truncated.model_dump()
    assert dumped["shallow_history"] is True
    assert SHALLOW_HISTORY_NOTE in dumped["note"]
    complete = run_what_to_refactor_next(full, top_n=20, since=None, min_risk=0.0).model_dump()
    assert complete["shallow_history"] is False


def test_structural_lens_does_not_claim_a_truncated_churn(clones: tuple[Path, Path]):
    """The structural lens never reads churn, so a shallow clone does not affect it."""
    _full, shallow = clones
    payload = run_what_to_refactor_next(
        shallow, lens="structural", top_n=20, since=None, min_risk=0.0
    )
    assert payload.model_dump()["shallow_history"] is False
