"""The command line and environment for every `git` archy runs.

archy runs git inside the repository it analyses, and that repository's own
`.git/config` can tell git to start another program. Every call is built here so
those settings are switched off in one place.

archy:owns        git_command, git_env
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# Command-line `-c` outranks every config file.
_CONFIG = (
    "core.fsmonitor=false",
    f"core.hooksPath={os.devnull}",
    "log.showSignature=false",
)
_AFTER_SUBCOMMAND = {
    # A dirty submodule would make git run a second `git status` inside it, under
    # that submodule's own config.
    "diff": ("--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"),
    "log": ("--no-ext-diff", "--no-textconv"),
    "show": ("--no-ext-diff", "--no-textconv"),
    "blame": ("--no-textconv",),
}
# The subcommands that convert file contents, and so run `filter.*` commands.
_RUNS_FILTERS = frozenset({"archive", "blame", "diff"})
_REPOSITORY_SCOPES = frozenset({"local", "worktree"})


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
    """
    env = os.environ.copy()
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_ALLOW_PROTOCOL"] = "none"
    return env


def git_command(repo: Path, *args: str) -> list[str]:
    """The argv for `git -C repo args`; run it with `env=git_env()`.

    `args` is the subcommand and its arguments, optionally preceded by global flags.
    """
    at = next(i for i, arg in enumerate(args) if not arg.startswith("-"))
    subcommand = args[at]
    base = _base(repo)
    if subcommand in _RUNS_FILTERS:
        base += _without_repository_filters(repo)
    return [
        *base,
        *args[: at + 1],
        *_AFTER_SUBCOMMAND.get(subcommand, ()),
        *args[at + 1 :],
    ]


def _base(repo: Path) -> list[str]:
    options = [part for setting in _CONFIG for part in ("-c", setting)]
    return ["git", "-C", str(repo), "--no-pager", *options]


def _without_repository_filters(repo: Path) -> list[str]:
    """`-c` options that empty every filter the repository's own config defines.

    Their names are the repository's choice, so they have to be read first. A filter
    from the user's global or system config (git-lfs, say) is left alone.
    """
    options: list[str] = []
    for name in sorted(_repository_filters(repo)):
        if "=" in name:
            # `-c` would split the name there and leave the filter in place.
            raise ValueError(f"refusing to run git: unsupported filter name in {repo}: {name!r}")
        for key, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
            options += ["-c", f"filter.{name}.{key}={value}"]
    return options


def _repository_filters(repo: Path) -> set[str]:
    keys = _repository_keys(repo, r"^filter\.")
    # `filter.<name>.<variable>`, where the name may itself contain dots.
    names = {key[len("filter.") : key.rindex(".")] for key in keys if key.count(".") >= 2}
    # git-lfs, usually configured by the user, runs the extension commands it finds
    # in the repository's config.
    if _repository_keys(repo, r"^lfs\.extension\."):
        names.add("lfs")
    return names


def _repository_keys(repo: Path, pattern: str) -> list[str]:
    """The names matching `pattern` that the repository's own config sets."""
    scoped = _config_keys(repo, pattern, "--show-scope")
    if scoped is None:
        # git before 2.26 cannot say where a key came from: treat all as the repository's.
        return _config_keys(repo, pattern) or []
    return [
        key
        for scope, key in zip(scoped[::2], scoped[1::2], strict=False)
        if scope in _REPOSITORY_SCOPES
    ]


def _config_keys(repo: Path, pattern: str, *flags: str) -> list[str] | None:
    """NUL-delimited fields of the configured keys matching `pattern`, None if git refused."""
    proc = subprocess.run(
        [*_base(repo), "config", *flags, "--name-only", "-z", "--get-regexp", pattern],
        capture_output=True,
        env=git_env(),
    )
    # 1 is git's "no such key".
    if proc.returncode not in (0, 1):
        return None
    return [part.decode("utf-8", "surrogateescape") for part in proc.stdout.split(b"\0") if part]
