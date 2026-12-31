"""A path the system will not let archy use is a one-line refusal, exit 2 (#1873).

Three `OSError` kinds had a label; every other errno left a command as a traceback
and exit 1. A file name over the filesystem's limit reaches that with ordinary
arguments, and through `--since` with no argument at all: git stores a path of any
length.

Before Python 3.14 `Path.exists()` raises for such a name and from 3.14 it answers
False, so the same argument is refused in different words on the two. The tests
that run a command therefore assert the refusal, never its reason.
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
from archy.disk_names import on_disk
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.state_paths import is_unusable_path, unusable_path_message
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


def _one_line(result: Result) -> str:
    """What a refusal said. An exception that escaped the command is left in
    `result.exception` and exits 1."""
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert result.exit_code == 2, result.output
    said = result.stderr.splitlines()
    assert len(said) == 1, result.stderr
    return said[0]


def _refused(result: Result) -> str:
    """The one `Error:` line of a refusal."""
    said = _one_line(result)
    assert said.startswith("Error: "), said
    return said


def _answered(result: Result) -> str:
    assert result.exception is None, repr(result.exception)
    assert result.exit_code == 0, result.output
    return result.output


def test_the_name_really_is_too_long_here(tmp_path: Path):
    """The fixture: without this the rows below would pass on a filesystem that takes it."""
    with pytest.raises(OSError) as raised:
        os.stat(tmp_path / LONG)

    assert raised.value.errno == errno.ENAMETOOLONG


@pytest.mark.parametrize(
    "argv",
    [
        ["diff", "t", "--baseline", LONG],
        ["snapshot", "t", "--out", LONG],
        ["dsm", "t", "--diff", LONG],
        ["hotspots", "t", "--functions", LONG],
        ["contracts", "t", "--config", LONG],
    ],
    ids=lambda argv: " ".join(argv[:3:2]),
)
def test_an_argument_whose_name_is_too_long_is_refused(project: Path, argv: list[str]):
    said = _one_line(_run(*argv))

    assert LONG in said


def test_a_changed_file_whose_name_is_too_long_is_one_archy_cannot_place(project: Path):
    """Not a refusal: a file that is not there is an answer `impact` already has."""
    assert f"? t/{LONG}" in _answered(_run("impact", "t", "--file", LONG))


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


def _affected(result: Result) -> str:
    output = _answered(result)
    assert "1 deleted or renamed .py file(s)" in output
    assert f"pkg/{LONG}.py" in output
    return output


@pytest.mark.parametrize("where", ["parent", "inside", "absolute"])
def test_affected_since_lists_a_removed_name_too_long_for_the_disk(
    removed_long_name: Path, where: str, monkeypatch
):
    """From inside the repository and by absolute path as well: seen from the parent
    the name is joined to PATH twice (#1952), which hid two more raising sites."""
    if where == "inside":
        monkeypatch.chdir(removed_long_name)
    path = {"parent": "t", "inside": ".", "absolute": str(removed_long_name)}[where]

    _affected(_run("affected", path, "--since", "HEAD~1"))


@pytest.mark.parametrize("where", ["parent", "inside"])
def test_such_a_name_piped_or_typed_is_a_removed_file_too(
    removed_long_name: Path, where: str, monkeypatch
):
    """One answer for one name, however it arrived."""
    if where == "inside":
        monkeypatch.chdir(removed_long_name)
    path, name = {"parent": ("t", f"t/pkg/{LONG}.py"), "inside": (".", f"pkg/{LONG}.py")}[where]

    _affected(CliRunner().invoke(main, ["affected", path, "--stdin"], input=f"{name}\n"))
    _affected(_run("affected", path, name))


def test_the_tool_lists_it_as_well(removed_long_name: Path):
    _, payload = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(removed_long_name), "mode": "affected", "since": "HEAD~1"},
    )

    assert payload is not None
    (name,) = payload["result"]["deleted"]
    assert name.endswith(f"pkg/{LONG}.py")


def test_a_tracked_link_to_such_a_name_is_followed_without_raising(project: Path, monkeypatch):
    """The link is a short name; what it points at is not."""
    (project / "pkg" / "link.py").symlink_to(f"{LONG}.py")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "a link to a long name")
    monkeypatch.chdir(project)

    _answered(_run("affected", ".", "--since", "HEAD~1"))
    _answered(_run("health", ".", "--since", "HEAD~1"))


def test_health_since_answers_across_such_a_commit(removed_long_name: Path):
    _answered(_run("health", "t", "--since", "HEAD~1"))


def test_health_since_answers_when_a_submodule_path_is_too_long(project: Path):
    """A gitlink (mode 160000) at such a path, added and then removed."""
    commit = subprocess.run(
        ["git", "-C", str(project), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(project, "update-index", "--add", "--cacheinfo", f"160000,{commit},{LONG}")
    git(project, "commit", "-q", "-m", "a submodule at a long path")
    for since in ("HEAD~1", "HEAD"):
        _answered(_run("health", "t", "--since", since))
    git(project, "update-index", "--force-remove", LONG)
    git(project, "commit", "-q", "-m", "and gone")

    _answered(_run("health", "t", "--since", "HEAD~1"))


def test_on_disk_is_false_only_for_a_name_too_long(tmp_path: Path, monkeypatch):
    assert on_disk(tmp_path) is True
    assert on_disk(tmp_path / "absent") is False
    assert on_disk(tmp_path / LONG) is False

    def denied(self: Path, **_: object) -> bool:
        raise PermissionError(errno.EACCES, "Permission denied", str(self))

    monkeypatch.setattr(Path, "exists", denied)
    with pytest.raises(PermissionError):
        on_disk(tmp_path)


def test_on_disk_is_false_where_exists_raises_for_the_length(tmp_path: Path, monkeypatch):
    """What Python before 3.14 does, on every version."""

    def too_long(self: Path, **_: object) -> bool:
        raise OSError(errno.ENAMETOOLONG, TOO_LONG, str(self))

    monkeypatch.setattr(Path, "exists", too_long)

    assert on_disk(tmp_path) is False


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
        # Kinds nobody listed: the system's own words.
        (OSError(errno.EROFS, "Read-only file system", "/ro/x"), "Read-only file system: /ro/x"),
        (
            OSError(errno.ENOSPC, "No space left on device", "/full"),
            "No space left on device: /full",
        ),
        (OSError(errno.ENAMETOOLONG, TOO_LONG, "/n/" + LONG), f"{TOO_LONG}: /n/{LONG}"),
        (NotADirectoryError(errno.ENOTDIR, "Not a directory", "/f/x"), "Not a directory: /f/x"),
        (OSError(errno.ELOOP, "Too many levels", "/l"), "Too many levels: /l"),
        # The three with a label of archy's own keep it.
        (PermissionError(errno.EACCES, "Permission denied", "/p"), "permission denied: /p"),
        (FileExistsError(errno.EEXIST, "File exists", "/e"), "path already exists: /e"),
        (IsADirectoryError(errno.EISDIR, "Is a directory", "/d"), "is a directory: /d"),
        # Two more of the unlabelled errnos.
        (OSError(errno.EDQUOT, "Disk quota exceeded", "/q"), "Disk quota exceeded: /q"),
        (OSError(errno.ESTALE, "Stale file handle", "/s"), "Stale file handle: /s"),
        # A labelled kind with no path keeps the label, then the error's own text.
        (
            PermissionError(errno.EACCES, "Permission denied"),
            "permission denied: [Errno 13] Permission denied",
        ),
        # An empty path, no path, or no words for it: the error's own text, whole.
        (OSError(errno.EROFS, "Read-only file system", ""), "[Errno 30] Read-only file system: ''"),
        (OSError(errno.ENOSPC, "No space left on device"), "[Errno 28] No space left on device"),
        (OSError(errno.EROFS, None, "/ro"), "[Errno 30] None: '/ro'"),
    ],
    ids=[
        "EROFS",
        "ENOSPC",
        "ENAMETOOLONG",
        "ENOTDIR",
        "ELOOP",
        "EACCES",
        "EEXIST",
        "EISDIR",
        "EDQUOT",
        "ESTALE",
        "label, no path",
        "empty path",
        "no path",
        "no words",
    ],
)
def test_an_os_error_about_the_path_is_a_refusal(error: OSError, said: str):
    assert is_unusable_path(error)
    assert unusable_path_message(error) == said
    assert _refused(_raising(error)) == f"Error: {said}"


@pytest.mark.parametrize(
    "error",
    [
        # archy put too much on git's command line: its own doing, with a line number.
        OSError(errno.E2BIG, "Argument list too long", "git"),
        OSError(errno.EBADF, "Bad file descriptor"),
        OSError(errno.EMFILE, "Too many open files", "/x"),
        OSError(errno.EIO, "Input/output error", "/x"),
        FileNotFoundError(errno.ENOENT, "No such file or directory", "/gone"),
        OSError("something with no errno"),
    ],
    ids=["E2BIG", "EBADF", "EMFILE", "EIO", "ENOENT", "no errno"],
)
def test_an_os_error_that_is_not_about_the_path_still_escapes(error: OSError):
    """A refusal would hide where it happened, and there is no flag to get that back."""
    assert not is_unusable_path(error)

    result = _raising(error)

    assert result.exception is error
    assert result.exit_code == 1


def test_a_tool_lets_such_an_error_escape_too(project: Path, monkeypatch):
    bug = OSError(errno.E2BIG, "Argument list too long", "git")

    def boom(*_: object, **__: object) -> None:
        raise bug

    monkeypatch.setattr("archy.mcp_runs_check.run_cycles", boom, raising=True)

    with pytest.raises(Exception) as escaped:
        call_tool(create_server(), "archy_cycles", {"path": str(project)})

    # mcp 1.x passes the raw text on and 2.x drops it; neither is archy's refusal.
    assert unusable_path_message(bug) not in str(escaped.value)


def test_an_error_that_is_not_the_systems_still_escapes():
    """The control: the group converts `OSError`, not whatever a bug raises."""
    group = _ArchyGroup()

    @group.command()
    def boom() -> None:
        raise KeyError("a bug")

    result = CliRunner().invoke(group, ["boom"])

    assert isinstance(result.exception, KeyError)
    assert result.exit_code == 1


def test_a_tool_refuses_a_path_error_with_the_reason(project: Path, monkeypatch):
    """mcp 2.x drops the text of an exception that is not a `ToolError`. Raised by
    hand, because whether a long name reaches `OSError` depends on the Python."""
    ro = OSError(errno.EROFS, "Read-only file system", "/ro/x")

    def refuse(*_: object, **__: object) -> None:
        raise ro

    monkeypatch.setattr("archy.mcp_runs_check.run_cycles", refuse, raising=True)

    with pytest.raises(ToolError) as refused:
        call_tool(create_server(), "archy_cycles", {"path": str(project)})

    # mcp 1.x puts "Error executing tool ..." in front.
    assert str(refused.value).endswith("Read-only file system: /ro/x")
    assert "Errno" not in str(refused.value)
