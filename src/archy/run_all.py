"""Changed files that select the whole suite: `affected.run_all_when_changed` (#1178).

A lockfile or a shared data file can break any test and has no import edge, so a
project lists such files in archy.yaml. There is no default list. Patterns are
recursive globs over whole files, relative to the directory holding archy.yaml.

archy:owns        RunAllHits, RunAllMatch, RunAllRule, compile_glob,
                  refuse_outside_unless_run_all
archy:mirrored-by RunAllRule -> archy.affected, archy.cli_graph, archy.scan_config,
                  compile_glob -> archy.affected, archy.health,
                  refuse_outside_unless_run_all -> archy.cli_graph, archy.mcp_runs_graph
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from itertools import takewhile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.gitlog import refuse_files_outside, resolve_changed_paths, resolve_repo_root
from archy.glob_match import GlobBuilder, GlobMatcher
from archy.graph_models import DEFAULT_IGNORED_DIRS


class RunAllMatch(BaseModel):
    """A changed file and the first pattern it matched."""

    model_config = ConfigDict(frozen=True)

    # POSIX path relative to the directory holding archy.yaml.
    file: str
    pattern: str


class RunAllHits(BaseModel):
    """What one set of changed files did against the rule."""

    model_config = ConfigDict(frozen=True)

    matches: tuple[RunAllMatch, ...] = ()
    # `str()` of each input path that matched, to take it out of "unresolved".
    inputs: frozenset[str] = frozenset()
    # Patterns that match no changed file and no file on disk, so likely typos.
    unmatched_patterns: tuple[str, ...] = ()

    @property
    def reason(self) -> str | None:
        if not self.matches:
            return None
        first, rest = self.matches[0], len(self.matches) - 1
        more = f" ({rest} more changed file(s) also match)" if rest else ""
        return (
            f"{first.file} changed and matches `{first.pattern}` in "
            f"affected.run_all_when_changed{more}, so every test file archy found is selected"
        )


class RunAllRule(BaseModel):
    """The patterns of one archy.yaml and the directory they are relative to."""

    model_config = ConfigDict(frozen=True)

    base: Path
    patterns: tuple[str, ...]

    def hits(self, files: list[Path], project_root: Path) -> RunAllHits:
        """Match `files`, as `resolve_changed_paths(project_root, ...)` returns them.

        Existence is not required, so a deleted data file or lockfile still counts.
        """
        base = self.base.resolve()
        compiled = [(pattern, compile_glob(pattern)) for pattern in self.patterns]
        repo = resolve_repo_root(project_root)
        by_input = {
            str(file): match
            for file in files
            if (match := _first_match(_names(file, project_root, repo, base), compiled)) is not None
        }
        found = {match.file: match for match in by_input.values()}
        used = {match.pattern for match in found.values()}
        return RunAllHits(
            matches=tuple(found[name] for name in sorted(found)),
            inputs=frozenset(by_input),
            unmatched_patterns=tuple(
                pattern
                for pattern, regex in compiled
                if pattern not in used and not _matches_on_disk(base, pattern, regex)
            ),
        )


def refuse_outside_unless_run_all(path: Path, files: list[Path], rule: RunAllRule | None) -> None:
    """`refuse_files_outside`, leaving out the files `rule` answers for (#1198).

    A lockfile or CI config at the repository root is outside PATH on purpose and
    is what `run_all_when_changed` exists to match, so it is not a mistake.
    """
    resolved = resolve_changed_paths(path, files)
    answered = rule.hits(resolved, path).inputs if rule else frozenset()
    refuse_files_outside(
        path, [f for f, r in zip(files, resolved, strict=True) if str(r) not in answered]
    )


def _names(file: Path, project_root: Path, repo: Path | None, base: Path) -> Iterator[str]:
    """Every spelling of `file` relative to `base` that a pattern may match."""
    for candidate in _candidates(file, project_root, repo):
        yield from _names_under(candidate, base)


def _candidates(file: Path, project_root: Path, repo: Path | None) -> list[Path]:
    """`file`, and for a missing one the same relative path at the git work-tree root.

    `git diff --name-only` prints root-relative paths. `resolve_changed_paths`
    re-anchors them only when they exist inside PATH, which leaves out a deleted
    file and the root lockfile of a project in a subdirectory.
    """
    if repo is None or file.exists():
        return [file]
    if not file.is_relative_to(project_root):
        return [file]
    return [file, repo / file.relative_to(project_root)]


def _names_under(path: Path, base: Path) -> Iterator[str]:
    """`path` relative to `base`, both as written and with a symlinked file followed."""
    absolute = path.absolute()
    # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
    followed = Path(os.path.realpath(absolute))
    for form in (Path(os.path.realpath(absolute.parent)) / absolute.name, followed):
        if form.is_relative_to(base):
            yield form.relative_to(base).as_posix()


def _first_match(
    names: Iterator[str], compiled: list[tuple[str, GlobMatcher]]
) -> RunAllMatch | None:
    for name in names:
        for pattern, regex in compiled:
            if regex.fullmatch(name):
                return RunAllMatch(file=name, pattern=pattern)
    return None


def _matches_on_disk(base: Path, pattern: str, regex: GlobMatcher) -> bool:
    """Whether any file under `base` matches, walking only below the literal prefix."""
    segments = pattern.split("/")
    literal = list(takewhile(lambda s: "*" not in s and "?" not in s, segments))
    if len(literal) == len(segments):
        return base.joinpath(*literal).is_file()
    for directory, subdirs, names in os.walk(base.joinpath(*literal)):
        subdirs[:] = [d for d in subdirs if d not in DEFAULT_IGNORED_DIRS]
        relative = Path(directory).relative_to(base)
        if any(regex.fullmatch((relative / name).as_posix()) for name in names):
            return True
    return False


# One glob token. `**` only crosses path separators when it is a *complete* path
# segment, i.e. bounded by `/` (or the string start/end) on both sides, matching
# git/pathlib `full_match` semantics: `**/<rest>` matches zero or more leading
# segments, a bare trailing `**` any remainder. A `**` glued to other characters
# (`**.py`, `a/**b`) degrades to a single in-segment `*`, so it cannot leak across
# `/` and silently over-select nested paths.
_GLOB_TOKEN = re.compile(
    r"(?P<dirs>(?<![^/])\*\*/)"
    r"|(?P<rest>(?<![^/])\*\*\Z)"
    r"|(?P<star>\*\*?)"
    r"|(?P<one>\?)"
    r"|(?P<literal>[^*?]+)"
)


def compile_glob(pattern: str) -> GlobMatcher:
    """Compile a recursive glob to a matcher.

    Semantics match the common "gitignore-ish" recursive glob:
    - `**` matches any number of path segments (including zero)
    - `*` matches anything except `/`
    - `?` matches a single character except `/`
    - everything else is literal

    This is reimplemented rather than using `fnmatch.translate` because
    `fnmatch` has no concept of `**`, and rather than using
    `PurePath.match` because recursive `**` only landed in Python 3.13
    and archy targets 3.10+.
    """
    glob = GlobBuilder()
    for token in _GLOB_TOKEN.finditer(pattern):
        _append_token(glob, token)
    return glob.matcher()


def _append_token(glob: GlobBuilder, token: re.Match[str]) -> None:
    # Every literal is taken as written: a hand-maintained allowlist of regex
    # metacharacters once omitted `[`/`]`, so a `--filter` holding them raised.
    kind = token.lastgroup
    assert kind is not None
    if kind == "literal":
        glob.literal(token.group())
    elif kind == "dirs":
        glob.optional_prefix("/")
    elif kind == "one":
        glob.one("/")
    else:
        glob.repeat("\n" if kind == "rest" else "/")
