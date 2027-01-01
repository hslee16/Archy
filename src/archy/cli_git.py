"""Commands that read git history: `hotspots`, `coupling`, `duplicates`, `what-to-refactor-next`.

archy:owns        coupling, duplicates, hotspots, what_to_refactor_next
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict, TypeVar

import click
import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.cli_app import (
    Refusal,
    _load_graph,
    _require,
    format_option,
    main,
    path_argument,
    since_option,
)
from archy.cli_render_common import _unreadable_note
from archy.cli_render_git import (
    _coupling_to_dict,
    _coupling_to_text,
    _duplicates_to_dict,
    _duplicates_to_text,
    _function_hotspots_to_dict,
    _function_hotspots_to_text,
    _HistoryFlags,
    _hotspots_to_dict,
    _hotspots_to_text,
    _refactor_to_dict,
    _refactor_to_text,
    _RefactorView,
    _text_with_truncation,
    _truncation_marked,
)
from archy.coupling import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_MIN_SUPPORT,
    compute_coupling,
    git_cochange,
    internal_module_paths,
)
from archy.duplicates import (
    classify_variants,
    compute_duplicates,
    compute_near_duplicates,
    demote_with_git,
)
from archy.gitlog import (
    InvalidSinceError,
    NoCommitsError,
    git_churn,
    is_shallow_history,
    no_history_phrase,
    resolve_repo_root,
    resolve_since_log_args,
    since_window_empty,
)
from archy.graph import parse_project
from archy.graph_assemble import unparsed_files
from archy.graph_discovery import discover_with_unreadable
from archy.hotspots import compute_function_hotspots, compute_hotspots
from archy.path_kinds import is_test_path, project_relative_path
from archy.refactor import (
    DEFAULT_MIN_RISK,
    compute_refactor_priorities,
)
from archy.refactor_lens import (
    git_reason_for,
    missing_git_phrase,
    refactor_churn,
    rows_for_lens,
    validate_since,
)
from archy.refactor_notes import function_hotspots_since_refusal
from archy.scan_caveats import scan_caveats
from archy.scan_config import scan_args


class _HotspotsOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    top_n: int
    since: str | None
    functions_file: str | None
    fmt: str


class _CouplingOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    top_n: int
    since: str | None
    min_support: int
    min_confidence: float
    include_tests: bool
    fmt: str


class _DuplicatesOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    min_nodes: int
    top_n: int
    min_members: int
    co_change: bool
    near_miss: bool
    fmt: str


class _RefactorOptions(BaseModel):
    model_config = ConfigDict(frozen=True)

    lens: str
    top_n: int
    since: str | None
    min_risk: float
    fmt: str


class _HotspotsView(TypedDict):
    """The keyword arguments `_hotspots_to_dict` and `_hotspots_to_text` share."""

    top_n: int
    since: str | None
    flags: _HistoryFlags


class _CouplingView(TypedDict):
    """The keyword arguments `_coupling_to_dict` and `_coupling_to_text` share."""

    top_n: int
    since: str | None
    min_support: int
    flags: _HistoryFlags


_Options = TypeVar("_Options", bound=BaseModel)


def _bundled(model: type[_Options]) -> Callable[[Callable[[Path, _Options], None]], Callable]:
    """Hand a command its click options as one `model`, keeping every option name.

    Click still sees the options attached to the wrapper, so flags, help text and
    the keyword names it passes are unchanged; the command body gets `(path, opts)`.
    """

    def decorate(command: Callable[[Path, _Options], None]) -> Callable:
        @functools.wraps(command)
        def invoke(path: Path, **options: object) -> None:
            command(path, model(**options))

        return invoke

    return decorate


def _emit(fmt: str, as_dict: Callable[[], dict], as_text: Callable[[], str]) -> None:
    """Print one command's result as sorted JSON or as text, rendering only the one asked for."""
    if fmt == "json":
        click.echo(json.dumps(as_dict(), indent=2, sort_keys=True))
    else:
        click.echo(as_text())


@main.command()
@path_argument()
@click.option(
    "--top",
    "top_n",
    type=int,
    default=20,
    show_default=True,
    help="Maximum hotspots to show.",
)
@since_option()
@click.option(
    "--functions",
    "functions_file",
    default=None,
    metavar="FILE",
    help=(
        "Rank the functions inside this project-relative file by cyclomatic "
        "complexity x commits behind their lines (git blame), instead of ranking files."
    ),
)
@format_option()
@_bundled(_HotspotsOptions)
def hotspots(path: Path, opts: _HotspotsOptions) -> None:
    """Rank files by cyclomatic complexity x git churn.

    Produces a "refactor these first" priority list. CC comes from the
    v0.17 tree-sitter walker (per-module `cc_sum`); churn is per-file
    commit count from a one-pass `git log --name-only`. Files that score
    zero on either axis are dropped.

    With `--functions FILE`, ranks the functions inside one file instead, so a
    large module says which function to look at first. `--since` does not apply
    to it and is refused.
    """
    # Validate before any graph/git work so a bad --top fails fast and
    # consistently (a non-positive value otherwise silently truncated the
    # list: --top 0 showed nothing, --top -1 dropped the lowest-score row).
    _require(opts.top_n >= 1, "top", ">= 1", opts.top_n)
    if opts.functions_file is not None:
        _refuse_since_with_functions(opts.since)
        _hotspots_in_file(path, opts.functions_file, opts.top_n, opts.fmt)
        return
    _preflight_history(path, opts.since, _hotspots_history_refusal)
    g = _load_graph(path, internal_only=True)
    rows = compute_hotspots(g, churn=_file_churn_or_exit(path, opts.since))
    empty_window = _empty_since_window(path, opts.since, rows)
    shared = _HotspotsView(
        top_n=opts.top_n,
        since=opts.since,
        flags=_HistoryFlags(
            empty_window=empty_window,
            shallow=is_shallow_history(path),
            modules_scanned=g.number_of_nodes(),
        ),
    )
    _emit(
        opts.fmt,
        lambda: _hotspots_to_dict(rows, **shared),
        lambda: _hotspots_to_text(rows, **shared),
    )


def _file_churn_or_exit(path: Path, since: str | None):
    """Per-file churn for `hotspots`, or the CLI error saying why there is none."""
    try:
        with _since_errors():
            churn = git_churn(path, since=since)
    except NoCommitsError as exc:
        raise Refusal(
            f"{path} is a git repository with no commit history yet; "
            "`archy hotspots` needs commits to compute per-file churn."
        ) from exc
    if churn is None:
        raise _hotspots_history_refusal(path)
    return churn


def _hotspots_history_refusal(path: Path) -> Refusal:
    plain = f"{path} is not inside a git repository (or git is unavailable)"
    return Refusal(
        f"{no_history_phrase(path, plain)}; "
        "`archy hotspots` needs git history to compute per-file churn."
    )


def _hotspots_in_file(path: Path, file: str, top_n: int, fmt: str) -> None:
    """`archy hotspots --functions FILE`: rank the functions of one file."""
    try:
        rows = compute_function_hotspots(path, file)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    _emit(
        fmt,
        lambda: _function_hotspots_to_dict(file, rows, top_n=top_n),
        lambda: _function_hotspots_to_text(file, rows, top_n=top_n),
    )


def _refuse_since_with_functions(since: str | None) -> None:
    if since is not None:
        raise Refusal(function_hotspots_since_refusal("--since"))


@main.command()
@path_argument()
@click.option(
    "--top",
    "top_n",
    type=int,
    default=20,
    show_default=True,
    help="Maximum coupled pairs to show.",
)
@since_option(
    help=(
        "Restrict history to commits after this date "
        "(e.g. 2024-01-01, 2 weeks ago) or git ref "
        "(tag/branch/SHA); invalid values are refused."
    ),
)
@click.option(
    "--min-support",
    type=int,
    default=DEFAULT_MIN_SUPPORT,
    show_default=True,
    help="Minimum focused commits touching both modules for a pair to count.",
)
@click.option(
    "--min-confidence",
    type=float,
    default=DEFAULT_MIN_CONFIDENCE,
    show_default=True,
    help="Minimum coupling strength (co-change commits / the rarer module's commits).",
)
@click.option(
    "--include-tests",
    is_flag=True,
    default=False,
    help="Include test modules (default: source-only; test co-change is mostly noise).",
)
@format_option()
@_bundled(_CouplingOptions)
def coupling(path: Path, opts: _CouplingOptions) -> None:
    """Rank module pairs that co-change in git history but share no import/call edge.

    Behavioral (temporal) coupling the structural graph can't see: two modules
    that keep changing together yet have no edge between them signal a hidden
    dependency or a missing abstraction. Strength is `confidence = co-change
    commits / the rarer module's commits`; sweeping (bulk) commits are
    normalized away internally so they don't couple everything they touch.
    Test modules are excluded by default (a test co-changing with the module it
    covers is expected, and on test-heavy repos it buries the source-to-source
    couplings that matter); pass `--include-tests` to keep them. Advisory only
    (never changes `archy score`); a pair means "check the other when you touch
    one," not "these must be merged." Needs git history.
    """
    _require(opts.top_n >= 1, "top", ">= 1", opts.top_n)
    _require(opts.min_support >= 1, "min-support", ">= 1", opts.min_support)
    _require(
        0.0 < opts.min_confidence <= 1.0,
        "min-confidence",
        "in (0, 1]",
        opts.min_confidence,
    )
    _preflight_history(path, opts.since, _coupling_history_refusal)
    g = _load_graph(path, internal_only=True)
    cochange = _cochange_or_exit(path, g, opts)
    rows = compute_coupling(
        g, cochange, min_support=opts.min_support, min_confidence=opts.min_confidence
    )
    empty_window = _empty_since_window(path, opts.since, rows)
    shared = _CouplingView(
        top_n=opts.top_n,
        since=opts.since,
        min_support=opts.min_support,
        flags=_HistoryFlags(
            empty_window=empty_window,
            shallow=is_shallow_history(path),
            modules_scanned=g.number_of_nodes(),
        ),
    )
    _emit(
        opts.fmt,
        lambda: _coupling_to_dict(rows, **shared),
        lambda: _coupling_to_text(rows, **shared),
    )


def _cochange_or_exit(path: Path, g: nx.DiGraph, opts: _CouplingOptions):
    """Co-change counts over the kept modules, or the CLI error saying why there are none."""
    keep = frozenset(
        p
        for p in internal_module_paths(g)
        if opts.include_tests or not is_test_path(project_relative_path(p, path))
    )
    with _since_errors():
        cochange = git_cochange(path, since=opts.since, keep_paths=keep)
    if cochange is None:
        raise _coupling_history_refusal(path)
    return cochange


def _coupling_history_refusal(path: Path) -> Refusal:
    plain = f"{path} is not inside a git repository, has no commit history, or git is unavailable"
    return Refusal(
        f"{no_history_phrase(path, plain)}; "
        "`archy coupling` needs git history to compute co-change."
    )


def _preflight_history(path: Path, since: str | None, missing: Callable[[Path], Refusal]) -> None:
    """Reject an invalid git window or missing repo without building an import graph."""
    repo = resolve_repo_root(path)
    if repo is None:
        # Preserve malformed-config errors, without entering graph discovery.
        scan_args(path)
        raise missing(path)
    # The history functions also validate the window when they read the log.
    # Keep their later checks: objects can disappear between preflight and read.
    if since:
        with _since_errors(config_path=path):
            resolve_since_log_args(repo, since)


@main.command()
@path_argument()
@click.option(
    "--min-nodes",
    "min_nodes",
    type=int,
    default=30,
    show_default=True,
    help="Minimum normalized AST-node count; smaller functions are ignored as trivial.",
)
@click.option(
    "--top",
    "top_n",
    type=int,
    default=20,
    show_default=True,
    help="Maximum duplicate clusters to show.",
)
@click.option(
    "--members",
    "min_members",
    type=int,
    default=2,
    show_default=True,
    help="Minimum functions in a cluster for it to count as duplication.",
)
@click.option(
    "--co-change/--no-co-change",
    "co_change",
    default=True,
    show_default=True,
    help="Demote clusters whose copies never co-change in git history (needs git).",
)
@click.option(
    "--near-miss",
    "near_miss",
    is_flag=True,
    default=False,
    help="Also find Type-3 (gapped) clones by token overlap, with their exact copies (slower).",
)
@format_option()
@_bundled(_DuplicatesOptions)
def duplicates(path: Path, opts: _DuplicatesOptions) -> None:
    """Surface clusters of functions with identical normalized body shape.

    Folds identifiers and literals to placeholders, hashes the body's AST shape,
    and clusters matches (see `archy.duplicates`). Output is two tiers: "likely
    duplicate(s)" to investigate, and demoted "variant(s)" that are likely
    intentional (same-class siblings, boilerplate, test/vendored copies, and -
    with `--co-change`, the default when git is present - copies whose files are
    actively maintained yet never change together, i.e. deliberately independent
    implementations). `--near-miss` adds a lower-confidence Type-3 tier: gapped
    clones (a copy with statements inserted/removed) that the exact shape-hash
    cannot see, found by token-multiset overlap. Advisory only (never changes
    `archy score`); a cluster means "investigate," not "provably identical."
    Refactorability is a semantic call, so the ~50% precision ceiling is left to
    the reader's judgment. Trivial functions below `--min-nodes` are skipped.
    """
    # Validate before any parse work so bad flags fail fast and consistently.
    _require(opts.min_nodes >= 1, "min-nodes", ">= 1", opts.min_nodes)
    _require(opts.top_n >= 1, "top", ">= 1", opts.top_n)
    _require(opts.min_members >= 2, "members", ">= 2", opts.min_members)
    modules, parse_results = _parse_or_exit(path)
    rows = classify_variants(
        compute_duplicates(
            modules, parse_results, min_size=opts.min_nodes, min_members=opts.min_members
        ),
        root=path,
    )
    if opts.co_change:
        rows = demote_with_git(rows, path, modules)
    near_truncated = False
    if opts.near_miss:
        # Type-3 recall layer (#246): opt-in token-overlap pass between shapes
        # the exact hash keeps apart, appended as `near_miss` groups the
        # renderers show in their own lower-confidence section.
        found = compute_near_duplicates(modules, parse_results, min_size=opts.min_nodes)
        rows = rows + list(found.groups)
        near_truncated = found.truncated
    unreadable = discover_with_unreadable(path, **scan_args(path))[1]
    _emit(
        opts.fmt,
        lambda: _truncation_marked(
            _duplicates_to_dict(
                rows,
                top_n=opts.top_n,
                min_nodes=opts.min_nodes,
                modules_scanned=len(modules),
                unparsed=unparsed_files(modules, parse_results, path.resolve()),
                unreadable=unreadable,
            ),
            near_truncated,
        ),
        lambda: (
            _text_with_truncation(
                _duplicates_to_text(
                    rows,
                    top_n=opts.top_n,
                    min_nodes=opts.min_nodes,
                    modules_scanned=len(modules),
                ),
                near_truncated,
            )
            + _unreadable_note(unreadable)
        ),
    )


def _parse_or_exit(path: Path):
    """Parse the project for the duplicate scan, refusing one that is too large."""
    return parse_project(path, **scan_args(path))


@main.command(name="what-to-refactor-next")
@path_argument()
@click.option(
    "--lens",
    type=click.Choice(["fused", "behavioral", "structural"]),
    default="fused",
    show_default=True,
    help="Rank by both signals, CC x churn hotspots, or git-free edit-risk.",
)
@click.option(
    "--top",
    "top_n",
    type=int,
    default=10,
    show_default=True,
    help="Maximum priorities to show.",
)
@since_option()
@click.option(
    "--min-risk",
    type=float,
    default=DEFAULT_MIN_RISK,
    show_default=True,
    help="Structural floor: a module must clear this edit-risk to be surfaced.",
)
@format_option()
@_bundled(_RefactorOptions)
def what_to_refactor_next(path: Path, opts: _RefactorOptions) -> None:
    """Refactor priorities through fused, behavioral or structural lenses.

    By default, merges the behavioral lens (`archy hotspots`) and the structural lens
    (edit-risk) into a summed priority, so a module flagged by both generally
    outranks a comparable single-lens module (a dominant single-lens signal
    can still rank first). Without git the behavioral lens is skipped and the
    fused ranking is structural-only. An empty list means the selected lens
    found nothing above its floor, or the --since window held no commits; the
    note says which.

    --lens behavioral keeps hotspot-labeled rows ranked by CC x churn, and
    refuses with exit 2 without git history, as `archy hotspots` does.
    --lens structural skips churn and ranks by edit-risk; inside a git
    repository --since is still validated.
    The default fused lens preserves the combined ranking.

    The hotspot label requires at least 5% of the project's maximum CC x
    churn score. In the fused ranking lower scores keep their rank but lose
    the hotspot label and rationale, and a row below both labeling floors has
    no lenses; --lens behavioral leaves those rows out.
    """
    _require(opts.top_n >= 1, "top", ">= 1", opts.top_n)
    _require(0.0 <= opts.min_risk <= 1.0, "min-risk", "in [0, 1]", opts.min_risk)
    _preflight_refactor_history(path, opts)
    g = _load_graph(path, internal_only=True)
    with _since_errors():
        churn, no_commits = refactor_churn(path, opts.lens, opts.since)
    # Asking git why costs a process, so only when the churn lens had nothing to read.
    skipped = opts.lens != "structural" and churn is None
    missing_git = missing_git_phrase(path, no_commits) if skipped else ""
    if opts.lens == "behavioral" and churn is None:
        raise _behavioral_history_refusal(missing_git)
    git_available = None if opts.lens == "structural" else churn is not None
    empty_window = bool(git_available) and _empty_since_window(path, opts.since, ())
    priorities = compute_refactor_priorities(
        g, churn=churn, min_risk=opts.min_risk, churn_window_empty=empty_window
    )
    rows = rows_for_lens(priorities, opts.lens)
    view = _RefactorView(
        unparsed_files=scan_caveats(g).unparsed_files,
        unreadable_dirs=scan_caveats(g).unreadable_dirs,
        top_n=opts.top_n,
        since=opts.since,
        min_risk=opts.min_risk,
        git_available=git_available,
        lens=opts.lens,
        missing_git=missing_git,
        git_reason=git_reason_for(path, git_available),
        no_commits=no_commits,
        flags=_HistoryFlags(
            empty_window=empty_window,
            shallow=bool(git_available) and is_shallow_history(path),
            modules_scanned=g.number_of_nodes(),
        ),
    )
    _emit(
        opts.fmt,
        lambda: _refactor_to_dict(rows, view),
        lambda: _refactor_to_text(rows, view) + _unreadable_note(view.unreadable_dirs),
    )


def _preflight_refactor_history(path: Path, opts: _RefactorOptions) -> None:
    """Validate the selected lens's history before graph discovery."""
    with _since_errors(config_path=path):
        validate_since(path, opts.since)
    if opts.lens == "behavioral" and resolve_repo_root(path) is None:
        scan_args(path)
        raise _behavioral_history_refusal(missing_git_phrase(path, False))


def _behavioral_history_refusal(missing_git: str) -> Refusal:
    return Refusal(
        f"{missing_git}; the behavioral lens needs git "
        "history. Use --lens structural for a git-free signal."
    )


@contextmanager
def _since_errors(*, config_path: Path | None = None) -> Generator[None]:
    """Keep invalid git-history windows behind the CLI error boundary.

    Preflight callers preserve malformed-config precedence without doing a graph scan.
    Later callers have already validated config, so they omit ``config_path``.
    """
    try:
        yield
    except InvalidSinceError as exc:
        if config_path is not None:
            scan_args(config_path)
        raise Refusal(str(exc)) from exc


def _empty_since_window(path: Path, since: str | None, rows: object) -> bool:
    """True when ``since`` selected an empty commit window and ``rows`` is empty.

    Shared by hotspots / coupling / what-to-refactor-next so the
    ``if since and not rows: resolve_repo_root; since_window_empty`` block
    lives in one place.
    """
    if not since or rows:
        return False
    repo = resolve_repo_root(path)
    if repo is None:
        return False
    return since_window_empty(repo, since)
