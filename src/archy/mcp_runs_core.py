"""The warm-index plumbing every MCP tool shares: managers, graph loading, argument checks.

archy:owns        refuse_unused, require_alias_bound, resolve_against,
                  score_components, take_alias, validate_impact_mode
archy:mirrored-by _build_graph -> archy.mcp_runs_brief, archy.mcp_runs_check,
                  _load_graph -> archy.mcp_runs, archy.mcp_runs_check,
                  archy.mcp_runs_git, archy.mcp_runs_graph,
                  _load_graph_pair -> archy.mcp_runs_check, archy.mcp_runs_diff,
                  _module_files -> archy.mcp_runs_git, archy.mcp_runs_graph,
                  archy.mcp_runs_health, _rank_desc -> archy.mcp_runs_diff,
                  archy.mcp_runs_graph,
                  _validate_response_format -> archy.mcp_runs_check,
                  archy.mcp_runs_git, archy.mcp_runs_graph,
                  refuse_unused -> archy.mcp_runs_check, archy.mcp_runs_git,
                  archy.mcp_runs_graph, resolve_against -> archy.mcp_runs,
                  archy.mcp_runs_graph, score_components -> archy.mcp_runs_check,
                  archy.mcp_runs_diff, take_alias -> archy.mcp_runs_diff,
                  archy.mcp_runs_graph, validate_impact_mode -> archy.mcp_runs,
                  archy.mcp_runs_graph
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TypeVar

import networkx as nx

from archy.argument_bounds import (
    GROUPINGS,
    IMPACT_MODES,
    LENSES,
    RESPONSE_FORMATS,
    WEIGHTS,
    require_one_of,
)
from archy.disk_names import on_disk
from archy.entrypoints import repo_root
from archy.graph import _parse_project as _scan_project
from archy.graph import build_graph, parse_project
from archy.graph_assemble import assemble_graph, internal_subgraph
from archy.graph_discovery import discover_modules
from archy.graph_models import DEFAULT_IGNORED_DIRS, IfPresent
from archy.graph_ref_scan import is_scanning_ref
from archy.layers_config import discover_config
from archy.mcp_payloads import ScoreComponents
from archy.scan_config import (
    graph_kwargs,
    resolve_max_modules,
)
from archy.score import Score, compute_score
from archy.source_files import read_source
from archy.state_paths import STATE_DIR, guard_state_file
from archy.watcher import IndexManager


def _rank_desc(pairs: Iterable[tuple[str, float]]) -> list[tuple[str, float]]:
    """`(name, value)` pairs ranked by value descending, ties by name ascending.

    The tie-break is part of the wire contract: summary lists must be stable
    across runs, and every ranked list in the `archy.mcp_runs_*` modules has to order ties the same
    way. One definition, so a change cannot land at one site and miss the others
    (#500).
    """
    return sorted(pairs, key=lambda t: (-t[1], t[0]))


def resolve_against(path: Path, files: list[Path]) -> list[Path]:
    """Anchor relative file args against the project root; leave absolutes alone."""
    return [path / f if not f.is_absolute() else f for f in files]


def _validate_response_format(response_format: str) -> None:
    require_one_of("response_format", response_format, RESPONSE_FORMATS)


def validate_impact_mode(mode: str) -> None:
    require_one_of("mode", mode, IMPACT_MODES)


def _validate_refactor_lens(lens: str) -> None:
    require_one_of("lens", lens, LENSES)


def _validate_group_by(group_by: str) -> None:
    require_one_of("group_by", group_by, GROUPINGS)


def _validate_weight(weight: str) -> None:
    require_one_of("weight", weight, WEIGHTS)


_ManagerKey = tuple[str, frozenset[str], frozenset[str], tuple[str, ...]]


_MANAGERS: dict[_ManagerKey, IndexManager] = {}


_MANAGERS_LOCK = threading.Lock()


def _manager_cache_key(root: Path, kwargs: dict) -> _ManagerKey:
    """Config-aware cache key for ``_manager_for``.

    The key folds in the graph-building kwargs (``ignored_dirs`` /
    ``extra_roots``) normalized exactly as ``IndexManager.__init__`` normalizes
    them, so two calls with the same effective config share a manager while a
    call with a *different* config gets its own. Keying on ``root`` alone would
    pin the first config seen and silently ignore later kwargs.

    Which names are `exclude_if_present:` entries is in the key too. An
    `IfPresent` compares equal to its name, so without it a name moved from
    one list to the other would reuse the manager that still warns, or still
    stays quiet, about its absence.
    """
    ignored = frozenset(kwargs.get("ignored_dirs", DEFAULT_IGNORED_DIRS))
    optional = frozenset(name for name in ignored if isinstance(name, IfPresent))
    extra = tuple(kwargs.get("extra_roots", ()))
    return (str(root), ignored, optional, extra)


def _project_root(path: Path) -> Path:
    """The directory a project's one manager and its cache are anchored on (#753).

    The directory holding the discovered archy.yaml, else the VCS root (the
    ceiling `entrypoints` uses), else `path` itself. An archy.yaml above the VCS
    root is a stray file in a parent directory, not this project's, so it does
    not move the anchor out of the repository.
    """
    start = path.resolve()
    vcs = repo_root(start)
    config = discover_config(start)
    if config is None:
        return vcs or start
    if vcs is None or config.parent.is_relative_to(vcs):
        return config.parent
    return vcs


def _owns_manager(root: Path) -> bool:
    """Whether `root` (resolved) may hold a manager and its `.archy/index.db` (#753).

    Read from the file system, not from the live managers, so the answer does
    not depend on which path a tool was called with first. `root` must be its
    own project root with no repository above it: a subfolder holding its own
    archy.yaml belongs to its repository's tree, and so does a repository
    nested in another one (a submodule, a vendored checkout).
    """
    if _project_root(root) != root:
        return False
    return root == root.parent or repo_root(root.parent) is None


def _retire_manager(manager: IndexManager) -> None:
    """Remove `manager` from the cache, then stop its watcher and connection."""
    with _MANAGERS_LOCK:
        for key in [k for k, value in _MANAGERS.items() if value is manager]:
            _MANAGERS.pop(key)
    manager.stop()


def _retire_managers_at_or_below(root: Path) -> None:
    """Stop managers whose root is `root` or a descendant of it.

    A subtree that stopped owning its tree (a repository appeared above it) or
    that now sits under a live project root must not keep its own watcher,
    connection, and `.archy/index.db` alive (#1615).
    """
    for key in [k for k in _MANAGERS if Path(k[0]).is_relative_to(root)]:
        _MANAGERS.pop(key).stop()


def _manager_for(path: Path, *, max_modules: int | None = None, **kwargs) -> IndexManager | None:
    """Get-or-create the per-(root, config) IndexManager, starting its watcher once.

    Returns None when `path` does not own its tree (see `_owns_manager`): a
    subdirectory, a subfolder holding its own archy.yaml, a repository nested
    in another, or a path inside the root of a live manager.
    A manager there would put a second `.archy/index.db` and a second recursive
    watcher inside the source tree, below the root's `/.archy/` ignore (#753), so
    the caller builds that subtree cold instead. A root with no discovered
    modules or with its own cache ignore rules also gets a cold scan.

    Managers live for the server's lifetime: one persistent cache connection
    and one debounced watcher per project, so repeated tool calls reuse a warm,
    background-synced index. ``kwargs`` (ignored_dirs / extra_roots) are part of
    the cache key, so changing the discovered config produces a fresh manager
    rather than reusing one built with stale kwargs.

    ``max_modules`` is the scan-size backstop (see graph.DEFAULT_MAX_MODULES). It
    is enforced on every call, warm or cold, via a cheap discovery walk BEFORE the
    recursive watcher is scheduled -- scheduling a watcher over a 40k-file
    vendored tree is itself costly, so a `ScanTooLargeError` must short-circuit
    before `start_watching`. A tree that grows past the limit while the server is
    up must raise on the next tool call too, or the MCP server answers where the
    CLI refuses (#1252). It is intentionally NOT part of the cache key (it is a
    guard, not part of the manager's identity).
    """
    root = path.resolve()
    key = _manager_cache_key(root, kwargs)
    with _MANAGERS_LOCK:
        if not _owns_manager(root) or _inside_live_root(root):
            _retire_managers_at_or_below(root)
            return None
        manager = _MANAGERS.get(key)
        if manager is None:
            manager = _start_manager(key, root, kwargs, max_modules)
        else:
            # The limit can change without changing the manager's cache key.
            manager.watch_limit = max_modules
            # Restart a watcher whose observer thread died (for example after
            # the project directory was moved away and back).
            manager.start_watching()
        return manager


def _inside_live_root(root: Path) -> bool:
    """Whether a live manager's root strictly contains `root`."""
    live_roots = {Path(k[0]) for k in _MANAGERS}
    return any(root != live and root.is_relative_to(live) for live in live_roots)


def _ignore_cache(root: Path) -> bool:
    """Keep the index and its SQLite sidecars out of git, leaving saved history visible."""
    ignore = root / STATE_DIR / ".gitignore"
    guard_state_file(ignore)
    ignore.parent.mkdir(exist_ok=True)
    rules = b"/.gitignore\n/index.db*\n"
    try:
        with ignore.open("xb") as handle:
            handle.write(rules)
    except FileExistsError:
        # A project with its own rules gets a cold scan rather than a new untracked file.
        return read_source(ignore, limit=len(rules)) == rules
    return True


def _start_manager(
    key: _ManagerKey, root: Path, kwargs: dict, max_modules: int | None
) -> IndexManager | None:
    """Create, watch and register the manager for `key`, under `_MANAGERS_LOCK`."""
    # The config for this root changed (different key, same path): retire
    # any manager built with the superseded config so we don't leak its
    # watcher thread + cache connection on the same directory. A root has
    # exactly one live config at a time, so at most one manager per root.
    for stale_key in [k for k in _MANAGERS if k[0] == key[0]]:
        _MANAGERS.pop(stale_key).stop()
    # Discovery enforces the size limit before we schedule a recursive watcher.
    # Warm calls already check it in their own sync (#1252).
    if not discover_modules(root, max_modules=max_modules, **kwargs) or not _ignore_cache(root):
        return None
    manager = IndexManager(root, max_modules=max_modules, **kwargs)
    manager.start_watching()  # best-effort; on-demand sync works regardless
    _MANAGERS[key] = manager
    return manager


def _build_graph(path: Path, *, max_modules: int | None = None, **kwargs):
    """Cache-backed build for the long-lived MCP server (its hot path).

    Routes through a per-root IndexManager (persistent connection + background
    watcher). Falls back to a cold `build_graph` if the cache cannot be used
    (read-only filesystem, permission error): the index is an optimization,
    never a dependency, so a tool call must still succeed without it.

    A `ScanTooLargeError` from the guard is NOT a cache failure, so it propagates
    rather than being retried by the cold path (which would re-raise anyway).
    """
    return _warm_or_cold(
        path, {**kwargs, "max_modules": max_modules}, IndexManager.build_graph, build_graph
    )


def _parse_project(path: Path, *, max_modules: int | None = None, **kwargs):
    """Function-grained warm path: `(modules, parse_results)` for archy_duplicates.

    The same warm-then-cold routing as `_build_graph`, through the manager's
    `parse_map` and falling back to `graph.parse_project`.
    """
    return _warm_or_cold(
        path, {**kwargs, "max_modules": max_modules}, IndexManager.parse_map, parse_project
    )


_T = TypeVar("_T")


def _warm_or_cold(
    path: Path,
    kwargs: dict,
    warm: Callable[..., _T],
    cold: Callable[..., _T],
) -> _T:
    """`warm(manager, max_modules=...)` via the per-root IndexManager, else `cold(path, ...)`.

    `kwargs` carries `max_modules` and the scan options to both routes; the warm
    callable takes `max_modules` because the manager checks the scan-size guard
    inside its own sync (#1252), where the discovery walk already happened.

    The cold path runs for a subtree that gets no manager (see `_manager_for`)
    and on a cache failure (`sqlite3.Error`, `OSError`). A `ScanTooLargeError`
    from the guard is neither, so it propagates rather than being retried by a
    cold scan that would raise it again.

    A scan of a git ref's checkout is always cold (#1233): the directory is gone
    when the call returns, so a manager and its watcher for it would only leak.
    """
    manager: IndexManager | None = None
    try:
        manager = None if is_scanning_ref() else _manager_for(path, **kwargs)
        if manager is not None:
            return warm(manager, max_modules=kwargs.get("max_modules"))
    except (sqlite3.Error, OSError):
        # `index clear`, `rm -rf .archy`, or a recreated project directory
        # leaves the manager holding a dead connection. Retire it so the next
        # call opens a fresh index instead of failing warm for the server's
        # lifetime (#1614).
        if manager is not None:
            _retire_manager(manager)
    return cold(path, **kwargs)


def _module_files(path: Path, refs: Sequence[str], graph: nx.DiGraph | None = None) -> list[str]:
    """Each of `refs` that names a module as that module's file, the rest unchanged.

    Tools report modules by dotted name and by path, so a tool that takes files
    takes both (#1958). Nothing is guessed: only an exact internal name is a module,
    and a ref spelled as a path never is. The graph is read once, if at all.
    """
    names = {ref for ref in refs if _may_be_a_module(path, ref)}
    if not names:
        return list(refs)
    graph = graph if graph is not None else _load_graph(path, internal_only=True)
    return [_file_of(graph, ref) if ref in names else ref for ref in refs]


def _may_be_a_module(path: Path, ref: str) -> bool:
    return bool(ref.strip()) and not _is_spelled_as_a_path(ref) and not on_disk(path / ref)


def _is_spelled_as_a_path(ref: str) -> bool:
    return ref.endswith((".py", ".pyi")) or "/" in ref or os.sep in ref


def _file_of(graph: nx.DiGraph, name: str) -> str:
    found = graph.nodes[name].get("path") if name in graph else None
    if not found:
        return name
    # The folder resolved and the file not: a linked `__init__.py` still names the
    # package it sits in, not the directory the link leads to.
    return str(Path(found).parent.resolve() / Path(found).name)


def _load_graph(path: Path, *, internal_only: bool):
    graph = _build_graph(path, max_modules=resolve_max_modules(path), **graph_kwargs(path))
    if internal_only:
        _strip_external(graph)
    return graph


def _strip_external(graph: nx.DiGraph) -> None:
    graph.remove_nodes_from({n for n, d in graph.nodes(data=True) if d.get("external")})


def _load_with_derived(path: Path) -> tuple[nx.DiGraph, dict[object, object]]:
    """The full graph and the per-generation dict of values derived from it (#814)."""

    def cold(root: Path, **kwargs) -> tuple[nx.DiGraph, dict[object, object]]:
        return build_graph(root, **kwargs), {}

    kwargs = {**graph_kwargs(path), "max_modules": resolve_max_modules(path)}
    return _warm_or_cold(path, kwargs, IndexManager.build_with_derived, cold)


def _load_for_move(
    path: Path,
) -> tuple[nx.DiGraph, nx.DiGraph, Score | None, tuple[tuple, dict]]:
    """`_load_graph_pair_and_known_score`, plus the parses a move rewrites."""

    def cold(root: Path, **kwargs) -> tuple[nx.DiGraph, dict[object, object], tuple[tuple, dict]]:
        modules, results, unreadable = _scan_project(root, **kwargs)
        full = assemble_graph(root, modules, results, unreadable_dirs=unreadable)
        return full, {}, (tuple(modules), results)

    kwargs = {**graph_kwargs(path), "max_modules": resolve_max_modules(path)}
    full, derived, parsed = _warm_or_cold(path, kwargs, IndexManager.build_with_parses, cold)
    known = derived.get(("score", True))
    return internal_subgraph(full), full, known if isinstance(known, Score) else None, parsed


def _derived_score(derived: dict[object, object], key: object, graph: nx.DiGraph) -> Score:
    """The score kept under `key`, computed from `graph` and kept when there is none."""
    score = derived.get(key)
    if not isinstance(score, Score):
        score = derived[key] = compute_score(graph)
    return score


def _load_scored(path: Path, *, internal_only: bool) -> tuple[nx.DiGraph, Score]:
    """`_load_graph` and its score, which a repeat call on an unchanged tree reuses.

    Scoring is most of a warm call's time (#814). The score is kept with the
    graph it was computed from, so the two cannot come from different trees.
    """
    graph, derived = _load_with_derived(path)
    if internal_only:
        _strip_external(graph)
    return graph, _derived_score(derived, ("score", internal_only), graph)


def _load_scored_pair(path: Path) -> tuple[nx.DiGraph, nx.DiGraph, Score]:
    """`_load_graph_pair` plus the internal graph's score, reused on an unchanged tree (#814).

    `snapshot` and `diff` score the internal graph on every call otherwise. The
    score is the one `_load_scored` keeps under the same key, so a `score` call
    and a `snapshot` call on one tree compute it once between them.
    """
    full, derived = _load_with_derived(path)
    internal = internal_subgraph(full)
    return internal, full, _derived_score(derived, ("score", True), internal)


def _load_graph_pair_and_known_score(
    path: Path,
) -> tuple[nx.DiGraph, nx.DiGraph, Score | None]:
    """`_load_graph_pair` plus the internal graph's score IF one is already kept (#814).

    Never computes it: a caller that would not otherwise score the whole graph
    (`simulate` skips the costly call-weighted pass) must not pay for it here.
    """
    full, derived = _load_with_derived(path)
    known = derived.get(("score", True))
    return internal_subgraph(full), full, known if isinstance(known, Score) else None


def _load_graph_pair(path: Path):
    """Return `(internal_only, full)` from ONE scan. Mirrors cli._load_graph_pair.

    Score and cycles want the internal-only graph; required-reach rules need the
    full one, because `must_reach` may name an external package.
    """
    full = _load_graph(path, internal_only=False)
    return internal_subgraph(full), full


def score_components(score: Score) -> ScoreComponents:
    """Project a Score's five axes into the MCP ScoreComponents shape."""
    return ScoreComponents(
        modularity=score.modularity,
        acyclicity=score.acyclicity,
        depth=score.depth,
        equality=score.equality,
        complexity=score.complexity,
    )


def refuse_unused(changed: Mapping[str, bool], *, needs: str) -> None:
    """Refuse an argument set away from its default that this call would not read (#1964).

    `changed` names each such argument with whether the caller moved it; `needs`
    is the setting that makes the call read it.
    """
    for name, is_set in changed.items():
        if is_set:
            raise ValueError(f"{name} needs {needs}; without it the argument is not read")


def take_alias(names: tuple[str, str], value: _T, given: _T | None, default: _T) -> _T:
    """The value of `names[0]`, which a caller may also pass as `names[1]` (#1966)."""
    name, alias = names
    if given is None:
        return value
    if value not in (default, given):
        raise ValueError(f"{alias} is another name for {name}; pass one of them")
    return given


def require_alias_bound(alias: str, given: int | None, low: int) -> None:
    """Refuse an aliased number under its bound, naming what the caller passed."""
    if given is not None and given < low:
        raise ValueError(f"{alias} must be >= {low}; got {given}")
