"""A directory the scan cannot list is named, not silently skipped (#1032)."""

from __future__ import annotations

import json
import os
import sys
import warnings
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import BaseModel

from archy.cli import main
from archy.cli_app import _scan_warnings_on_stderr
from archy.graph import (
    DEFAULT_IGNORED_DIRS,
    UnreadableDirectoryWarning,
    build_graph,
    unreadable_directories,
)
from archy.graph_discovery import _holds_no_package
from archy.index import build_graph_cached
from archy.layers_config import discover_config
from archy.mcp_runs import run_affected, run_check, run_cycles, run_diff, run_impact, run_score
from archy.source_files import require_enterable

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    """`app.a` imports `app.secret.b`, and `app/secret` cannot be listed. An
    ignored directory that cannot be listed either is nobody's business."""
    for name in ("app/secret", "app/node_modules/dep", "app/deep/er/locked"):
        (tmp_path / name).mkdir(parents=True)
    for name in ("app/__init__.py", "app/secret/__init__.py", "app/secret/b.py"):
        (tmp_path / name).write_text("")
    (tmp_path / "app" / "a.py").write_text("from app.secret import b\n")
    (tmp_path / "archy.yaml").write_text("layers:\n  app: {modules: ['app.**']}\n")
    assert CliRunner().invoke(main, ["snapshot", str(tmp_path)]).exit_code == 0
    locked = [tmp_path / n for n in ("app/secret", "app/node_modules/dep", "app/deep/er/locked")]
    for folder in locked:
        folder.chmod(0)
    try:
        if os.access(locked[0], os.R_OK):
            pytest.skip("permissions are not enforced for this user")
        yield tmp_path
    finally:
        for folder in locked:
            folder.chmod(0o755)


_NAMED = ["app/deep/er/locked", "app/secret"]


def test_only_directories_the_scan_would_read_are_reported(project: Path):
    assert unreadable_directories(project, frozenset(DEFAULT_IGNORED_DIRS)) == tuple(_NAMED)
    excluding = frozenset(DEFAULT_IGNORED_DIRS) | {"secret", "locked"}
    assert unreadable_directories(project, excluding) == ()


def test_an_unreadable_root_is_reported(tmp_path: Path):
    root = tmp_path / "locked"
    root.mkdir()
    root.chmod(0)
    try:
        if os.access(root, os.R_OK):
            pytest.skip("permissions are not enforced for this user")
        assert unreadable_directories(root, frozenset()) == (".",)
    finally:
        root.chmod(0o755)


def test_the_built_graph_carries_them(project: Path):
    with pytest.warns(UserWarning, match="cannot read directory 'app/secret'"):
        graph = build_graph(project)

    assert list(graph.graph["unreadable_dirs"]) == _NAMED


@pytest.mark.parametrize(
    "args",
    [
        ["check"],
        ["cycles"],
        ["score"],
        ["diff"],
        ["graph"],
        ["conventions"],
    ],
)
def test_every_scanning_command_warns_once_per_directory_on_stderr(project: Path, args: list[str]):
    result = CliRunner().invoke(main, [*args, str(project)])

    for name in _NAMED:
        assert result.stderr.count(f"cannot read directory '{name}'") == 1, result.output
    assert "cannot read directory" not in result.stdout


@pytest.mark.parametrize(
    ("args", "json_flag"),
    [
        (["check", "{root}"], ["--format", "json"]),
        (["cycles", "{root}"], ["--format", "json"]),
        (["score", "{root}"], ["--format", "json"]),
        (["diff", "{root}"], ["--format", "json"]),
        (["impact", "{root}", "--file", "{root}/app/a.py"], ["--format", "json"]),
        (["affected", "{root}", "{root}/app/a.py"], ["--json"]),
    ],
)
def test_the_verdict_commands_name_them_in_json(project: Path, args, json_flag):
    filled = [a.replace("{root}", str(project)) for a in args]

    result = CliRunner().invoke(main, [*filled, *json_flag])

    assert json.loads(result.stdout)["unreadable_dirs"] == _NAMED, result.output


def test_the_mcp_payloads_name_them_on_the_wire(project: Path):
    files = [Path("app/a.py")]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        payloads = [
            run_check(project, config_path=None),
            run_cycles(project, min_size=2, internal_only=True),
            run_score(
                project, internal_only=True, record=False, strict=False, strict_tolerance=0.02
            ),
            run_diff(project),
            run_impact(project, files=files),
            run_affected(project, files=files, depth=5, test_filter=None),
        ]

    for payload in payloads:
        assert isinstance(payload, BaseModel), type(payload).__name__
        assert list(payload.model_dump()["unreadable_dirs"]) == _NAMED, type(payload).__name__


def test_other_warnings_are_not_swallowed_by_the_cli_hook(project: Path, monkeypatch):
    import archy.cli_graph

    original = archy.cli_graph._load_graph

    def noisy(*args, **kwargs):
        warnings.warn("something else", DeprecationWarning, stacklevel=1)
        return original(*args, **kwargs)

    monkeypatch.setattr(archy.cli_graph, "_load_graph", noisy)

    with pytest.warns(DeprecationWarning, match="something else"):
        CliRunner().invoke(main, ["graph", str(project)])


@contextmanager
def _quietly() -> Generator[None]:
    warnings.simplefilter("ignore")
    yield


def test_the_hook_says_a_repeat_once_and_speaks_again_in_the_next_command(capsys):
    """One command may scan twice; two commands in one process must both warn."""
    for _ in range(2):
        # A user's own "ignore everything" filter must not silence it.
        with warnings.catch_warnings(), _quietly(), _scan_warnings_on_stderr():
            for _ in range(3):
                warnings.warn("cannot read X", UnreadableDirectoryWarning, stacklevel=1)

    assert capsys.readouterr().err.count("[archy] warning: cannot read X") == 2


@pytest.mark.parametrize("name", ["build", "dist", "venv", "site-packages"])
def test_an_unreadable_soft_ignored_directory_is_reported_not_a_crash(tmp_path: Path, name: str):
    """archy skips these only when they hold no package, which it cannot ask here."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    with _locked(tmp_path / name):
        result = CliRunner().invoke(main, ["cycles", str(tmp_path), "--format", "json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["unreadable_dirs"] == [name]


def test_a_file_given_as_the_root_is_not_an_unreadable_directory(tmp_path: Path):
    path = tmp_path / "a.py"
    path.write_text("")

    assert unreadable_directories(path, frozenset()) == ()


def test_a_directory_that_vanishes_during_the_walk_is_not_reported(tmp_path: Path):
    assert unreadable_directories(tmp_path / "gone", frozenset()) == ()


def test_a_root_reached_through_a_link_names_paths_under_it(tmp_path: Path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    with _locked(tmp_path / "real" / "secret"):
        assert unreadable_directories(tmp_path / "link", frozenset()) == ("secret",)


def test_the_cached_build_carries_them_too(project: Path, tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "index.db"
    with pytest.warns(UnreadableDirectoryWarning):
        graph = build_graph_cached(project, db_path=db)

    assert list(graph.graph["unreadable_dirs"]) == _NAMED


def test_a_refusal_over_nothing_scanned_names_what_could_not_be_read(tmp_path: Path):
    with _locked(tmp_path / "app"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(ValueError, match=r"could not read: app\)"):
            run_cycles(tmp_path, min_size=2, internal_only=True)
        with pytest.raises(ValueError, match=r"could not read: app\); refusing"):
            run_score(
                tmp_path, internal_only=True, record=True, strict=False, strict_tolerance=0.02
            )


@contextmanager
def _locked(folder: Path) -> Generator[None]:
    folder.mkdir()
    folder.chmod(0)
    try:
        if os.access(folder, os.R_OK):
            pytest.skip("permissions are not enforced for this user")
        yield
    finally:
        folder.chmod(0o755)


@pytest.mark.parametrize("name", ["other", "build"])
@pytest.mark.parametrize("mode", [0o444, 0o600])
def test_a_directory_that_can_be_listed_but_not_entered_is_reported_once(
    tmp_path: Path, name: str, mode: int
):
    """Its files cannot be opened, so they were dropped without a word (#1097)."""
    folder = tmp_path / name
    (folder / "sub").mkdir(parents=True)
    (folder / "__init__.py").write_text("")
    (folder / "m.py").write_text("")
    folder.chmod(mode)
    try:
        if os.access(folder, os.X_OK):
            pytest.skip("permissions are not enforced for this user")
        assert unreadable_directories(tmp_path, frozenset()) == (name,)
    finally:
        folder.chmod(0o755)


def test_an_empty_directory_that_cannot_be_entered_hides_nothing(tmp_path: Path):
    folder = tmp_path / "empty"
    folder.mkdir()
    folder.chmod(0o444)
    try:
        assert unreadable_directories(tmp_path, frozenset()) == ()
    finally:
        folder.chmod(0o755)


def test_a_looping_init_does_not_make_a_soft_ignored_directory_a_package(tmp_path: Path):
    """Asked directly: before Python 3.13 the scan itself raises on the loop."""
    (tmp_path / "__init__.py").symlink_to("__init__.py")

    assert _holds_no_package(tmp_path) is True


@pytest.mark.parametrize(
    "command", ["check", "cycles", "score", "graph", "health", "dsm", "conventions", "duplicates"]
)
def test_a_root_that_cannot_be_entered_is_one_line_not_a_traceback(tmp_path: Path, command: str):
    root = tmp_path / "r"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "archy.yaml").write_text("layers:\n  app: {modules: ['app.**']}\n")
    root.chmod(0o444)
    try:
        if os.access(root, os.X_OK):
            pytest.skip("permissions are not enforced for this user")
        result = CliRunner().invoke(main, [command, str(root)])
    finally:
        root.chmod(0o755)

    assert result.exit_code == 2, result.output
    assert isinstance(result.exception, SystemExit), result.exception
    assert "Error: permission denied: " in result.stderr
    assert str(root.resolve()) in result.stderr or str(root) in result.stderr


@contextmanager
def _unenterable(directory: Path) -> Generator[Path]:
    """`directory` with mode 0444: it can be listed, and no path under it can be reached."""
    directory.chmod(0o444)
    try:
        if os.access(directory, os.X_OK):
            pytest.skip("permissions are not enforced for this user")
        yield directory
    finally:
        directory.chmod(0o755)


def test_a_directory_that_cannot_be_entered_is_refused_by_name(tmp_path: Path):
    """Stated by archy, not left to whichever pathlib call raises: since Python
    3.14 `Path.exists()` answers False under such a directory (#2229)."""
    root = tmp_path / "r"
    (root / "app").mkdir(parents=True)

    with _unenterable(root), pytest.raises(PermissionError) as refused:
        require_enterable(root)

    assert refused.value.filename == str(root)


def test_only_a_directory_that_cannot_be_entered_is_refused(tmp_path: Path):
    """A missing path and a file are for the caller to report in its own words."""
    (tmp_path / "file.py").write_text("")

    assert require_enterable(tmp_path) is None
    assert require_enterable(tmp_path / "missing") is None
    assert require_enterable(tmp_path / "file.py") is None


def test_a_root_that_cannot_be_entered_is_refused_by_the_scan_and_the_config_search(
    tmp_path: Path,
):
    root = tmp_path / "r"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "archy.yaml").write_text("layers:\n  app: {modules: ['app.**']}\n")

    with _unenterable(root):
        with pytest.raises(PermissionError) as scan:
            build_graph(root)
        with pytest.raises(PermissionError) as search:
            discover_config(root)
        with pytest.raises(PermissionError) as tool:
            run_score(root, internal_only=True, record=False, strict=False, strict_tolerance=0.0)

    for refused in (scan, search, tool):
        assert Path(refused.value.filename) in {root, root.resolve()}


@pytest.mark.parametrize(
    "args",
    [
        ["score", "{root}", "--strict"],
        ["trend", "{root}"],
        ["diff", "{root}"],
        ["index", "status", "{root}"],
        ["index", "clear", "{root}"],
    ],
    ids=["score-strict", "trend", "diff", "index-status", "index-clear"],
)
def test_a_state_directory_that_cannot_be_entered_is_refused(tmp_path: Path, args: list[str]):
    """Since Python 3.14 a history under it read as no history, and the strict
    gate passed with nothing to compare (#2229)."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    assert CliRunner().invoke(main, ["score", str(tmp_path), "--record"]).exit_code == 0
    assert CliRunner().invoke(main, ["index", "sync", str(tmp_path)]).exit_code == 0

    with _unenterable(tmp_path / ".archy"):
        result = CliRunner().invoke(main, [a.format(root=tmp_path) for a in args])

    assert result.exit_code == 2, result.output
    assert "permission denied: " in result.stderr


def test_contracts_names_the_root_it_cannot_enter(tmp_path: Path):
    root = tmp_path / "r"
    root.mkdir()

    with _unenterable(root):
        result = CliRunner().invoke(main, ["contracts", str(root)])

    assert result.exit_code == 2, result.output
    assert "permission denied: " in result.stderr


def test_a_config_whose_target_cannot_be_read_is_not_no_config(tmp_path: Path):
    """An `archy.yaml` link into a locked directory read as absent on 3.14+, so
    `snapshot` recorded no violation with no layer rule applied (#2229)."""
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "real.yaml").write_text("layers:\n  app: {modules: ['app.**']}\n")
    (tmp_path / "archy.yaml").symlink_to("conf/real.yaml")

    with _unenterable(tmp_path / "conf"), pytest.raises(PermissionError):
        discover_config(tmp_path)
