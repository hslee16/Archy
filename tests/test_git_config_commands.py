"""A repository's own git config must not make archy's git calls start a program.

Each case first runs the same git command bare and requires the marker to appear, so
a fixture that stopped reaching its setting fails instead of passing on nothing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import gitcmd
from archy.cli import main
from archy.gitcmd import git_command, git_env
from tests.git_helpers import git

pytestmark = pytest.mark.skipif("sys.platform == 'win32'", reason="marker is a shell script")


def _make_repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    """`(repo, marker, script)`: two commits, and a script that records each run."""
    repo, marker = tmp_path / "repo", tmp_path / "ran"
    (repo / "pkg").mkdir(parents=True)
    script = tmp_path / "mark.sh"
    script.write_text(f"#!/bin/sh\necho ran >> '{marker}'\ncat 2>/dev/null\n")
    script.chmod(0o755)
    git(repo, "init", "-q")
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "a.py").write_text("def f():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    (repo / "pkg" / "a.py").write_text("def f():\n    return 2\n")
    git(repo, "commit", "-qam", "two")
    return repo, marker, script


def _dirty(repo: Path) -> None:
    (repo / "pkg" / "a.py").write_text("def f():\n    return 30\n")


def _attributes(repo: Path, line: str) -> None:
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text(line + "\n")


def _fsmonitor(repo: Path, script: Path) -> None:
    git(repo, "config", "core.fsmonitor", str(script))


def _filter(key: str):
    def arm(repo: Path, script: Path) -> None:
        git(repo, "config", f"filter.odd.name.{key}", str(script))
        git(repo, "config", "filter.odd.name.required", "true")
        _attributes(repo, "*.py filter=odd.name")
        _dirty(repo)

    return arm


def _included_filter(repo: Path, script: Path) -> None:
    (repo / ".git" / "more").write_text(f'[filter "x"]\n\tclean = {script}\n')
    git(repo, "config", "include.path", "more")
    _attributes(repo, "*.py filter=x")
    _dirty(repo)


def _worktree_filter(repo: Path, script: Path) -> None:
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.x.clean", str(script))
    _attributes(repo, "*.py filter=x")
    _dirty(repo)


def _textconv(repo: Path, script: Path) -> None:
    git(repo, "config", "diff.x.textconv", str(script))
    _attributes(repo, "*.py diff=x")


def _external_diff(repo: Path, script: Path) -> None:
    git(repo, "config", "diff.external", str(script))
    _dirty(repo)


def _hook(repo: Path, script: Path) -> None:
    hook = repo / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(script.read_bytes())
    hook.chmod(0o755)
    # A stale stat cache is what makes git rewrite the index.
    _stale_stat(repo)


def _stale_stat(repo: Path, at: int = 1_000_000) -> None:
    os.utime(repo / "pkg" / "a.py", (at, at))


def _signature(repo: Path, script: Path) -> None:
    head = subprocess.run(
        git_command(repo, "cat-file", "commit", "HEAD"),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    headers, message = head.split("\n\n", 1)
    signed = (
        f"{headers}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----"
    )
    sha = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"],
        input=f"{signed}\n\n{message}",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(repo, "update-ref", "HEAD", sha)
    git(repo, "config", "log.showSignature", "true")
    git(repo, "config", "gpg.program", str(script))


def _lazy_fetch(repo: Path, script: Path) -> None:
    """A partial clone whose missing blob is fetched over a transport that runs a command."""
    blob = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD:pkg/a.py"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    # git waits for this one to speak, so it must not wait on git with `cat`.
    silent = script.with_name("silent.sh")
    silent.write_text(script.read_text().replace("cat 2>/dev/null\n", "exit 1\n"))
    silent.chmod(0o755)
    for key, value in (
        ("core.repositoryformatversion", "1"),
        ("extensions.partialclone", "origin"),
        ("remote.origin.promisor", "true"),
        ("remote.origin.url", f"ext::{silent}"),
        ("protocol.ext.allow", "always"),
    ):
        git(repo, "config", key, value)


_DIFF = ("diff", "--name-status", "-z", "-M", "HEAD", "--")
_BLAME = ("blame", "-w", "-p", "--", "pkg/a.py")
_ARCHIVE = ("archive", "--format=tar", "HEAD")
_LS = ("ls-files", "--", "*.py")
_LOG = ("log", "-1", "--format=%H")
_SHOW = ("show", "HEAD:pkg/a.py")

# (id, setting, command archy runs, which bare git needs to reach the setting too)
_ROUTES = [
    ("fsmonitor-ls-files", _fsmonitor, _LS),
    ("fsmonitor-blame", _fsmonitor, _BLAME),
    ("clean-blame", _filter("clean"), _BLAME),
    ("process-blame", _filter("process"), _BLAME),
    ("clean-diff", _filter("clean"), _DIFF),
    ("smudge-archive", _filter("smudge"), _ARCHIVE),
    ("included-filter", _included_filter, _BLAME),
    ("worktree-filter", _worktree_filter, _BLAME),
    ("textconv-blame", _textconv, _BLAME),
    ("external-diff", _external_diff, ("diff", "HEAD")),
    # A bare `diff` rewrites a stale index; no command archy runs is known to.
    ("index-hook", _hook, ("diff",)),
    ("signature-log", _signature, _LOG),
    ("lazy-fetch-show", _lazy_fetch, _SHOW),
]


def _git_version() -> tuple[int, ...]:
    text = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout
    return tuple(int(part) for part in text.split()[2].split(".")[:2])


@pytest.mark.parametrize("arm, ours", [r[1:] for r in _ROUTES], ids=[r[0] for r in _ROUTES])
def test_repository_config_starts_no_program(tmp_path: Path, arm, ours):
    repo, marker, script = _make_repo(tmp_path)
    arm(repo, script)
    subprocess.run(["git", "-C", str(repo), *ours], capture_output=True, check=False, timeout=60)
    assert marker.exists(), "bare git no longer reaches this setting"
    marker.unlink()
    if arm is _hook:
        _stale_stat(repo, at=2_000_000)

    proc = subprocess.run(
        git_command(repo, *ours), capture_output=True, check=False, env=git_env(), timeout=60
    )

    assert not marker.exists()
    # Switched off, not broken: only the fetch that was refused may fail.
    assert (proc.returncode == 0) is (arm is not _lazy_fetch), proc.stderr


@pytest.mark.parametrize(
    "command", [["health", ".", "--since", "HEAD~1"], ["diff", ".", "--since", "HEAD~1"]]
)
def test_history_commands_start_no_program(tmp_path: Path, monkeypatch, command):
    repo, marker, script = _make_repo(tmp_path)
    _fsmonitor(repo, script)
    git(repo, "config", "filter.x.clean", str(script))
    git(repo, "config", "filter.x.smudge", str(script))
    _attributes(repo, "*.py filter=x")
    monkeypatch.chdir(repo)

    result = CliRunner().invoke(main, command)

    assert result.exit_code == 0, result.output
    assert not marker.exists()


def test_a_filter_from_the_users_own_config_still_runs(tmp_path: Path, monkeypatch):
    repo, marker, script = _make_repo(tmp_path)
    config = tmp_path / "global"
    config.write_text(f'[filter "x"]\n\tsmudge = {script}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    _attributes(repo, "*.py filter=x")

    subprocess.run(git_command(repo, *_ARCHIVE), capture_output=True, check=True, env=git_env())

    assert marker.exists()


def test_without_show_scope_every_filter_is_switched_off(tmp_path: Path, monkeypatch):
    repo, _marker, script = _make_repo(tmp_path)
    git(repo, "config", "filter.x.clean", str(script))
    real = gitcmd._config_keys
    monkeypatch.setattr(
        gitcmd,
        "_config_keys",
        lambda repo, *flags: None if flags else real(repo),
    )

    # git 2.55 lets an empty `process` alone mask the other two; all are set anyway.
    emptied = {"filter.x.clean=", "filter.x.smudge=", "filter.x.process="}
    assert emptied <= set(git_command(repo, "blame"))


@pytest.mark.parametrize("command", [_ARCHIVE, _BLAME, _DIFF])
def test_the_users_lfs_filter_never_runs(tmp_path: Path, monkeypatch, command):
    repo, marker, script = _make_repo(tmp_path)
    config = tmp_path / "global"
    config.write_text(f'[filter "lfs"]\n\tsmudge = {script}\n\tclean = {script}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    _attributes(repo, "*.py filter=lfs")

    subprocess.run(git_command(repo, *command), capture_output=True, check=True, env=git_env())

    assert not marker.exists()


def test_a_hook_defined_in_the_repository_config_is_switched_off(tmp_path: Path):
    repo, _marker, script = _make_repo(tmp_path)
    git(repo, "config", "hook.odd.name.command", str(script))
    git(repo, "config", "hook.odd.name.event", "post-index-change")

    assert "hook.odd.name.enabled=false" in git_command(repo, "diff")


def test_a_hook_from_the_users_own_config_is_left_alone(tmp_path: Path, monkeypatch):
    repo, _marker, script = _make_repo(tmp_path)
    config = tmp_path / "global"
    config.write_text(f'[hook "mine"]\n\tcommand = {script}\n\tevent = post-index-change\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))

    assert "hook.mine.enabled=false" not in git_command(repo, "diff")


@pytest.mark.skipif(_git_version() < (2, 54), reason="hooks can be defined in config from git 2.54")
def test_a_configured_hook_does_not_run_during_a_diff(tmp_path: Path):
    repo, marker, script = _make_repo(tmp_path)
    git(repo, "config", "hook.x.command", str(script))
    git(repo, "config", "hook.x.event", "post-index-change")
    target = repo / "pkg" / "a.py"
    stat = target.stat()

    os.utime(target, (stat.st_atime, stat.st_mtime - 100))
    subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True, check=False)
    assert marker.exists(), "bare git no longer reaches this setting"
    marker.unlink()
    os.utime(target, (stat.st_atime, stat.st_mtime - 200))
    subprocess.run(git_command(repo, "diff"), capture_output=True, check=True, env=git_env())

    assert not marker.exists()


def test_a_filter_name_that_cannot_be_overridden_is_refused(tmp_path: Path):
    repo, _marker, script = _make_repo(tmp_path)
    git(repo, "config", "filter.a=b.clean", str(script))

    with pytest.raises(ValueError, match="unsupported filter name"):
        git_command(repo, "blame")


@pytest.mark.parametrize(
    ("subcommand", "flags"),
    [
        ("diff", ["--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"]),
        ("log", ["--no-ext-diff", "--no-textconv"]),
        ("show", ["--no-ext-diff", "--no-textconv"]),
        ("blame", ["--no-textconv"]),
    ],
)
def test_each_subcommand_carries_its_flags(
    tmp_path: Path, subcommand: str, flags: list[str]
) -> None:
    """Not every one of these has a route that shows its absence, so pin them here."""
    argv = git_command(tmp_path, subcommand, "HEAD")

    after = argv[argv.index(subcommand) + 1 :]
    assert after[: len(flags)] == flags
