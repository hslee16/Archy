"""The command line and environment for every `git` archy runs.

archy runs git inside the repository it analyses, and that repository's own
`.git/config` can tell git to start another program. Every call is built here so
those settings are switched off in one place.

archy:owns        TextRun, git_command, git_env, run_git, run_git_text, scratch_index
archy:mirrored-by git_env -> archy.gitlog, archy.hotspots, archy.state_paths,
                  run_git -> archy.gitcheckout, archy.gitcheckout_overlay,
                  archy.state_paths
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Generator, Mapping
from pathlib import Path
from typing import IO, TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from typing_extensions import Unpack

# Command-line `-c` outranks every config file.
_CONFIG = (
    "core.fsmonitor=false",
    f"core.hooksPath={os.devnull}",
    "log.showSignature=false",
    # A split index keeps its entries in `.git/sharedindex.*`, which git looks for
    # in the repository and not beside GIT_INDEX_FILE. Writing a copy of such an
    # index would write a shared file there and expire the one in use (#1803).
    "core.splitIndex=false",
)
_AFTER_SUBCOMMAND = {
    # A dirty submodule would make git run a second `git status` inside it, under
    # that submodule's own config.
    "diff": ("--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"),
    "log": ("--no-ext-diff", "--no-textconv"),
    "show": ("--no-ext-diff", "--no-textconv"),
    "blame": ("--no-textconv",),
}
# git-lfs is usually configured by the user, but it downloads, and runs programs,
# as the repository's own `.lfsconfig` and config tell it to.
_ALWAYS_EMPTIED = frozenset({"lfs"})
# What `-c` sets for each such name.
_SWITCHED_OFF = {
    "filter": (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")),
    "hook": (("enabled", "false"),),
}
_PROGRAM_KEYS = r"^(filter|hook)\."
# The subcommands that convert file contents or refresh the index, and so run
# `filter.*` commands or configured hooks.
_RUNS_FILTERS = frozenset({"archive", "blame", "diff"})
_REPOSITORY_SCOPES = frozenset({"local", "worktree"})


_MISLEADING_ENV = (
    "GIT_CONFIG",
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
)


def git_env() -> dict[str, str]:
    """The environment for `git -C <project>` commands.

    A git hook exports `GIT_DIR` (and sometimes `GIT_WORK_TREE`); with either
    set, `-C` no longer makes git discover the worktree from the directory it
    was given. A pre-commit hook running archy on a subdirectory then resolves
    the wrong top-level and scans the wrong files (#1622). Strip just those two
    discovery overrides and let `-C` do what the caller asked.

    A partial clone fetches missing objects on demand, over a transport the
    repository chooses. archy makes no connection, so both ways of allowing one
    are closed (the second for a git too old for the first).

    `GIT_CONFIG` redirects `git config`, which lists the programs to switch off,
    and nothing else, so it would hide them from archy while git ran them. The
    pathspec variables change what the paths archy passes match.
    """
    env = os.environ.copy()
    for name in _MISLEADING_ENV:
        env.pop(name, None)
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_ALLOW_PROTOCOL"] = "none"
    return env


@contextlib.contextmanager
def scratch_index(repo: Path, *, submodule: bool = False) -> Generator[dict[str, str]]:
    """The environment for a `git diff` against the working tree that must leave
    the repository as it found it.

    Such a diff refreshes the index's record of file times and writes `.git/index`
    back when one changed (#1803). `--no-optional-locks` does not stop that, and
    the settings that do make git list every touched file as modified. So git is
    pointed at a copy of the index: it refreshes the copy, and the answer is the
    one it would have given. The refresh is not kept, so a tree whose files were
    all touched is read again by each call until some other git command records it.

    A git hook exports `GIT_INDEX_FILE`, the index of the repository being
    committed. That is not a submodule's index, so for one it is set aside.
    """
    env = git_env()
    if submodule:
        env.pop("GIT_INDEX_FILE", None)
    found = run_git_text(repo, "rev-parse", "--git-path", "index", env=env)
    with tempfile.TemporaryDirectory(prefix="archy-index-") as scratch:
        copy = Path(scratch) / "index"
        if found.returncode == 0 and _copied(repo / found.stdout.rstrip("\n"), copy):
            env["GIT_INDEX_FILE"] = str(copy)
        yield env


def _copied(index: Path, copy: Path) -> bool:
    """Whether there is an index, now copied, for git to be pointed at.

    With its time: git trusts a file's recorded size and time only when the
    index is newer than them, so a copy stamped "now" would hide an edit made
    in the same second as the last commit.
    """
    try:
        shutil.copy2(index, copy)
    except FileNotFoundError:
        # Nothing was ever staged: git has no index to refresh, and creates none.
        return False
    except OSError as exc:
        # Running on the real index would write it, so this is a refusal.
        raise ValueError(f"cannot copy the git index to compare with a ref: {exc}") from exc
    return True


def git_command(repo: Path, *args: str) -> list[str]:
    """The argv for `git -C repo args`; run it with `env=git_env()`.

    `args` is the subcommand and its arguments, optionally preceded by global flags.
    """
    at = next(i for i, arg in enumerate(args) if not arg.startswith("-"))
    subcommand = args[at]
    base = _base(repo)
    if subcommand in _RUNS_FILTERS:
        base += _without_repository_programs(repo)
    return [
        *base,
        *args[: at + 1],
        *_AFTER_SUBCOMMAND.get(subcommand, ()),
        *args[at + 1 :],
    ]


# What a run raises and returns, named here so that no other module has a reason
# to import `subprocess`: one that cannot name it cannot start git around `git_env()`.
GitFailed = subprocess.CalledProcessError
# `GitFailed`, and a run that outlived its `timeout`.
GitRunError = subprocess.SubprocessError
TextDone = subprocess.CompletedProcess[str]


def run_git(
    repo: Path, *args: str, check: bool = False, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run `git -C repo args` and capture its output as bytes.

    Every git a caller asks for is started by this or by `run_git_text`; the one
    other start is `_config_keys`, which `git_command` needs before there is a
    command line to run. The environment is `git_env()` unless the caller passes
    one made from it: what `scratch_index` yields, or `git_env()` with a locale added.
    """
    return subprocess.run(
        git_command(repo, *args),
        capture_output=True,
        check=check,
        env=git_env() if env is None else env,
    )


class TextRun(TypedDict, total=False):
    """How `run_git_text` runs git. Named after `subprocess.run`'s keywords, with
    the two differences noted below."""

    check: bool
    timeout: float | None
    encoding: str | None
    # `surrogateescape` unless given: it keeps the bytes of a path that is not
    # UTF-8 instead of failing the decode.
    errors: str
    # A file the output goes to as bytes; only stderr is then captured. Without
    # one the output is captured, where `subprocess.run` would let it through.
    stdout: IO[bytes] | None


def run_git_text(
    repo: Path, *args: str, env: Mapping[str, str] | None = None, **how: Unpack[TextRun]
) -> subprocess.CompletedProcess[str]:
    """Run `git -C repo args` and capture its output as text; `run_git` for the rest."""
    stdout = how.get("stdout")
    return subprocess.run(
        git_command(repo, *args),
        stdout=subprocess.PIPE if stdout is None else stdout,
        stderr=subprocess.PIPE,
        text=True,
        encoding=how.get("encoding"),
        errors=how.get("errors", "surrogateescape"),
        check=how.get("check", False),
        timeout=how.get("timeout"),
        env=git_env() if env is None else env,
    )


def _base(repo: Path) -> list[str]:
    options = [part for setting in _CONFIG for part in ("-c", setting)]
    return ["git", "-C", str(repo), "--no-pager", *options]


def _without_repository_programs(repo: Path) -> list[str]:
    """`-c` options that switch off git-lfs and the filters and hooks the repository defines.

    The repository chooses those names, so they have to be read first. Any other
    filter or hook from the user's global or system config is left alone.
    `core.hooksPath` does not cover a hook defined in config (git 2.54).
    """
    names = _repository_names(repo)
    options: list[str] = []
    for section, name in sorted(names | {("filter", lfs) for lfs in _ALWAYS_EMPTIED}):
        if "=" in name:
            # `-c` would split the name there and leave the program in place.
            raise ValueError(f"refusing to run git: unsupported {section} name in {repo}: {name!r}")
        for key, value in _SWITCHED_OFF[section]:
            options += ["-c", f"{section}.{name}.{key}={value}"]
    return options


def _repository_names(repo: Path) -> set[tuple[str, str]]:
    """`(section, name)` of each filter and hook the repository's own config touches."""
    scoped = _config_keys(repo, "--show-scope")
    if scoped is None:
        # git before 2.26 cannot say where a key came from: treat all as the repository's.
        keys = _config_keys(repo) or []
    else:
        keys = [
            key
            for scope, key in zip(scoped[::2], scoped[1::2], strict=False)
            if scope in _REPOSITORY_SCOPES
        ]
    # `<section>.<name>.<variable>`, where the name may itself contain dots.
    return {
        (key[: key.index(".")], key[key.index(".") + 1 : key.rindex(".")])
        for key in keys
        if key.count(".") >= 2
    }


def _config_keys(repo: Path, *flags: str) -> list[str] | None:
    """NUL-delimited fields of the `filter.*` and `hook.*` keys, None if git refused."""
    proc = subprocess.run(
        [*_base(repo), "config", *flags, "--name-only", "-z", "--get-regexp", _PROGRAM_KEYS],
        capture_output=True,
        env=git_env(),
    )
    # 1 is git's "no such key".
    if proc.returncode not in (0, 1):
        return None
    return [part.decode("utf-8", "surrogateescape") for part in proc.stdout.split(b"\0") if part]
