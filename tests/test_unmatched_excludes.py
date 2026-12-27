"""An `exclude:` entry that names no directory is said, not swallowed (#1577)."""

from __future__ import annotations

import json
import os
import subprocess
import warnings
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.graph import UnmatchedExcludeWarning, build_graph, unmatched_excludes
from archy.mcp_runs_check import run_check, run_score
from archy.scan_config import graph_kwargs

_LAYERS = "layers:\n  app:\n    modules: [pkg.**]\n"


def _project(root: Path, *excluded: str) -> Path:
    for name in ("pkg/__init__.py", "pkg/migrations/__init__.py", "pkg/migrations/m1.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    entries = "".join(f"  - {entry}\n" for entry in excluded)
    (root / "archy.yaml").write_text(_LAYERS + "exclude:\n" + entries)
    return root


def _messages(root: Path) -> tuple[str, ...]:
    return unmatched_excludes(root, **graph_kwargs(root))


@pytest.mark.parametrize(
    ("entry", "near"),
    [
        ("vendored.thirdparty.migrations", "migrations"),
        ("migraitons", "migrations"),
        ("Migrations", "migrations"),
    ],
)
def test_an_entry_that_names_no_directory_is_reported_with_the_nearest(
    tmp_path: Path, entry: str, near: str
):
    (message,) = _messages(_project(tmp_path, entry))

    assert repr(entry) in message
    assert f"Did you mean {near!r}?" in message


def test_an_entry_far_from_every_name_gets_no_suggestion(tmp_path: Path):
    (message,) = _messages(_project(tmp_path, "zzzz"))

    assert "Did you mean" not in message


def test_a_hidden_directory_is_not_suggested(tmp_path: Path):
    root = _project(tmp_path, "replay_cache")
    (root / ".mypy_cache").mkdir()

    (message,) = _messages(root)

    assert "Did you mean" not in message


def test_a_ref_checkout_says_nothing(tmp_path: Path):
    """A directory added since the ref is not missing from the config's tree."""
    root = _project(tmp_path, "later")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "start"], check=True)
    (root / "later").mkdir()
    (root / "later" / "x.py").write_text("")

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])

    assert result.exit_code == 0, result.output
    assert "matches no directory" not in result.stderr


@pytest.mark.parametrize("skipped", ["build", "venv", "vendor"])
def test_a_directory_inside_a_skipped_one_counts_as_found(tmp_path: Path, skipped: str):
    root = _project(tmp_path, "vendor", "third")
    (root / skipped / "third").mkdir(parents=True)
    (root / "vendor").mkdir(exist_ok=True)

    assert _messages(root) == ()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_nothing_is_claimed_beside_a_directory_that_cannot_be_listed(tmp_path: Path):
    if os.geteuid() == 0:
        pytest.skip("root may read anything")
    root = _project(tmp_path, "inner")
    (root / "locked" / "inner").mkdir(parents=True)
    (root / "locked").chmod(0)
    try:
        assert _messages(root) == ()
    finally:
        (root / "locked").chmod(0o755)


def test_health_warns_too(tmp_path: Path):
    root = str(_project(tmp_path, "migraitons"))

    result = CliRunner().invoke(main, ["health", root])

    assert "'migraitons' matches no directory" in result.stderr


def test_an_excluded_directory_is_not_suggested(tmp_path: Path):
    root = _project(tmp_path, "cache", "repo_cache")
    (root / "cache").mkdir()

    (message,) = _messages(root)

    assert "Did you mean" not in message


def test_a_matching_entry_is_silent(tmp_path: Path):
    """`migrations` is itself excluded, and still counts as found."""
    root = _project(tmp_path, "migrations", "node_modules")

    with warnings.catch_warnings():
        warnings.simplefilter("error", UnmatchedExcludeWarning)
        build_graph(root, **graph_kwargs(root))

    assert _messages(root) == ()


def test_building_the_graph_warns(tmp_path: Path):
    root = _project(tmp_path, "migraitons")

    with pytest.warns(UnmatchedExcludeWarning, match="migraitons"):
        build_graph(root, **graph_kwargs(root))


def test_a_scan_of_part_of_the_project_says_nothing(tmp_path: Path):
    """Entries are written for the config's directory, not for every directory below it."""
    root = _project(tmp_path, "migraitons")

    assert unmatched_excludes(root / "pkg", **graph_kwargs(root / "pkg")) == ()


@pytest.mark.parametrize("command", ["check", "score"])
def test_the_cli_names_it_in_both_formats(tmp_path: Path, command: str):
    root = str(_project(tmp_path, "migraitons"))

    text = CliRunner().invoke(main, [command, root])
    payload = json.loads(CliRunner().invoke(main, [command, root, "--format", "json"]).stdout)

    assert "'migraitons' matches no directory" in text.stderr
    assert "'migraitons'" in payload["unmatched_excludes"][0]


def test_the_mcp_payloads_name_it_on_the_wire(tmp_path: Path):
    root = _project(tmp_path, "migraitons")

    check = run_check(root, config_path=None).model_dump()
    score = run_score(
        root, internal_only=False, record=False, strict=False, strict_tolerance=0.0
    ).model_dump()

    assert "'migraitons'" in check["unmatched_excludes"][0]
    assert "'migraitons'" in score["unmatched_excludes"][0]
