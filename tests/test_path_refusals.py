"""A path the system will not let archy use is a one-line refusal, exit 2 (#1873).

Three `OSError` kinds had a label; every other errno left a command as a traceback
and exit 1. A file name over the filesystem's limit reaches that with ordinary
arguments, and through `--since` with no argument at all: git stores a path of any
length.
"""

from __future__ import annotations

import errno
import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main
from archy.cli_app import _ArchyGroup
from archy.gitlog import _on_disk
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.state_paths import unusable_path_message
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

# Longer than any one name a filesystem holds (255 bytes on those CI uses).
LONG = "a" * 300
TOO_LONG = os.strerror(errno.ENAMETOOLONG)


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "t"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("x = 1\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "one")
    monkeypatch.chdir(tmp_path)
    return root


def _run(*argv: str) -> Result:
    return CliRunner().invoke(main, list(argv))


def _refused(result: Result) -> str:
    """The one `Error:` line of a refusal. An exception that escaped the command is
    left in `result.exception` and exits 1."""
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.exit_code == 2, result.output
    said = [line for line in result.stderr.splitlines() if line.startswith("Error: ")]
    assert len(said) == 1, result.stderr
    return said[0]


def test_the_name_really_is_too_long_here(tmp_path: Path):
    """The fixture: without this the rows below would pass on a filesystem that takes it."""
    with pytest.raises(OSError) as raised:
        (tmp_path / LONG).exists()

    assert raised.value.errno == errno.ENAMETOOLONG


@pytest.mark.parametrize(
    "argv",
    [
        ["diff", "t", "--baseline", LONG],
        ["snapshot", "t", "--out", LONG],
        ["dsm", "t", "--diff", LONG],
        ["impact", "t", "--file", LONG],
        ["hotspots", "t", "--functions", LONG],
        ["contracts", "t", "--config", LONG],
    ],
    ids=lambda argv: " ".join(argv[:3:2]),
)
def test_an_argument_whose_name_is_too_long_is_refused(project: Path, argv: list[str]):
    said = _refused(_run(*argv))

    assert said.startswith(f"Error: {TOO_LONG}: ")
    assert said.endswith(LONG)


@pytest.fixture
def removed_long_name(project: Path) -> Path:
    """A repository whose last commit removes a path no filesystem could hold."""
    name = f"pkg/{LONG}.py"
    blob = subprocess.run(
        ["git", "-C", str(project), "hash-object", "-w", "pkg/a.py"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(project, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    git(project, "commit", "-q", "-m", "a long name")
    git(project, "update-index", "--force-remove", name)
    git(project, "commit", "-q", "-m", "and gone")
    return project


def test_affected_since_lists_a_removed_name_too_long_for_the_disk(removed_long_name: Path):
    result = _run("affected", "t", "--since", "HEAD~1")

    assert result.exception is None, repr(result.exception)
    assert result.exit_code == 0
    assert "1 deleted or renamed .py file(s)" in result.output
    assert f"pkg/{LONG}.py" in result.output


def test_a_name_too_long_piped_in_is_refused_in_one_line(removed_long_name: Path):
    """Only `--since` reads such a name as absent. One handed over on stdin is an
    argument like any other, and gets the refusal an argument gets."""
    result = CliRunner().invoke(main, ["affected", "t", "--stdin"], input=f"pkg/{LONG}.py\n")

    assert _refused(result).startswith(f"Error: {TOO_LONG}: ")


def test_health_since_answers_across_such_a_commit(removed_long_name: Path):
    result = _run("health", "t", "--since", "HEAD~1")

    assert result.exception is None, repr(result.exception)
    assert result.exit_code == 0


def test_on_disk_is_false_only_for_a_name_too_long(tmp_path: Path, monkeypatch):
    assert _on_disk(tmp_path) is True
    assert _on_disk(tmp_path / "absent") is False
    assert _on_disk(tmp_path / LONG) is False

    def denied(self: Path, **_: object) -> bool:
        raise PermissionError(errno.EACCES, "Permission denied", str(self))

    monkeypatch.setattr(Path, "exists", denied)
    with pytest.raises(PermissionError):
        _on_disk(tmp_path)


@pytest.fixture
def nul_in_roots(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "nul"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "__init__.py").write_text("")
    (root / "archy.yaml").write_text('roots: ["src\\0x"]\n')
    monkeypatch.chdir(tmp_path)
    return root


@pytest.mark.parametrize(
    "command",
    [
        "check",
        "conventions",
        "cycles",
        "dsm",
        "graph",
        "health",
        "score",
        "snapshot",
        "what-to-refactor-next",
    ],
)
def test_a_nul_in_a_roots_entry_is_a_config_refusal(nul_in_roots: Path, command: str):
    said = _refused(_run(command, "nul"))

    assert said.startswith("Error: could not resolve `roots` entry 'src\\x00x' in ")
    assert "embedded null" in said


def test_brief_reports_the_nul_and_goes_on(nul_in_roots: Path):
    result = _run("brief", "nul")

    assert result.exception is None, repr(result.exception)
    assert "archy.yaml found but invalid: could not resolve `roots` entry" in result.stdout


def _raising(error: OSError) -> Result:
    """Run a command of the group that raises `error`."""
    group = _ArchyGroup()

    @group.command()
    def boom() -> None:
        raise error

    return CliRunner().invoke(group, ["boom"])


@pytest.mark.parametrize(
    "error, said",
    [
        # A kind nobody listed: the system's own words.
        (OSError(errno.EROFS, "Read-only file system", "/ro/x"), "Read-only file system: /ro/x"),
        (
            OSError(errno.ENOSPC, "No space left on device", "/full"),
            "No space left on device: /full",
        ),
        # The three with a label of archy's own keep it.
        (PermissionError(errno.EACCES, "Permission denied", "/p"), "permission denied: /p"),
        (FileExistsError(errno.EEXIST, "File exists", "/e"), "path already exists: /e"),
        (IsADirectoryError(errno.EISDIR, "Is a directory", "/d"), "is a directory: /d"),
        # No path to name: the error's own text, whole.
        (OSError(errno.EIO, "Input/output error"), "[Errno 5] Input/output error"),
        (OSError("something the system said"), "something the system said"),
    ],
    ids=["EROFS", "ENOSPC", "EACCES", "EEXIST", "EISDIR", "no path", "no errno"],
)
def test_any_os_error_leaving_a_command_is_a_refusal(error: OSError, said: str):
    assert unusable_path_message(error) == said
    assert _refused(_raising(error)) == f"Error: {said}"


def test_an_error_that_is_not_the_systems_still_escapes():
    """The control: the group converts `OSError`, not whatever a bug raises."""
    group = _ArchyGroup()

    @group.command()
    def boom() -> None:
        raise KeyError("a bug")

    result = CliRunner().invoke(group, ["boom"])

    assert isinstance(result.exception, KeyError)
    assert result.exit_code == 1


def test_a_tool_refuses_a_name_too_long_with_the_reason(project: Path):
    """mcp 2.x drops the text of an exception that is not a `ToolError`."""
    with pytest.raises(ToolError) as refused:
        call_tool(create_server(), "archy_diff", {"path": str(project), "baseline": LONG})

    assert f"{TOO_LONG}: " in str(refused.value)
    assert str(refused.value).endswith(LONG)
    assert "Errno" not in str(refused.value)
