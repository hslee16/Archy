"""Map changed source files to impacted modules and test files.

Sibling of `archy.impact`: where `find_impact` returns the *entire* reverse-
reachable set with the chains explaining it, `find_affected` is the CI-shaped
variant that classifies the impacted set into "test files to run" and "other
modules touched" using either auto-detected test conventions or a user-supplied
glob. Traversal is unbounded unless the caller passes a depth, and then the
result counts what the cap left out (#1197). A changed file matching
`affected.run_all_when_changed` selects every test file (`archy.run_all`).

The intended use is `git diff --name-only | archy affected --stdin`:
given the changed files in a PR, surface the precise set of tests whose
behavior could be affected. Internal-only at launch (see
`docs/SPEC_INDEX_AND_INSTALL.md` Q3); third-party / vendored code is out
of scope until real user demand surfaces.

archy:owns        Affected, find_affected
archy:mirrored-by Affected -> archy.affected_since, archy.affected_workspace,
                  archy.cli_graph, archy.cli_render_graph, archy.mcp_runs_graph,
                  find_affected -> archy.cli_graph, archy.mcp_runs_graph
"""

from __future__ import annotations

import os
import re
from functools import partial
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.disk_names import on_disk
from archy.graph_hints import hint_unresolved, suggest_modules
from archy.graph_models import UnresolvedHint
from archy.impact import (
    OPAQUE_OUTSIDE_CAVEAT,
    RUNTIME_EDGES_CAVEAT,
    STATIC_ONLY_CAVEAT,
    OpaqueSite,
    _index_by_path,
    opaque_sites_in,
    opaque_sites_outside,
)
from archy.reach import with_package_init_edges
from archy.run_all import RunAllHits, RunAllMatch, RunAllRule, compile_glob
from archy.scan_caveats import scan_caveats

DELETED_OR_RENAMED_REASON = (
    "deleted or renamed; archy scans the current tree, so its dependents are not selected"
)

_FILTER_MATCHED_NOTHING = (
    "matches no file in the graph "
    "(paths are project-relative; only files inside a package, and test files, are scanned)"
)

# Auto-detected test conventions. A node is treated as a test if its
# path (relative to project root, POSIX) matches any of these, *or* any
# path segment equals "tests". Conventions chosen to match what pytest
# itself discovers by default; users with a different layout pass
# --filter explicitly.
_AUTO_TEST_GLOBS: tuple[str, ...] = (
    "**/test_*.py",
    "**/*_test.py",
)
_AUTO_TEST_DIR = "tests"

_RUN_ALL_NO_TESTS_CAVEAT = (
    "The whole suite was selected but archy found no test file, so this list is empty. "
    "Run your test runner without a file list."
)

# A changed file under `tests/` is selected even when it only holds helpers, so
# a selection of nothing else is as good as an empty one (#1175).
_CHANGED_HELPERS_ONLY_CAVEAT = (
    "The only tests selected are changed files not named test_*.py or *_test.py, "
    "which may hold no test. "
) + RUNTIME_EDGES_CAVEAT


class Affected(BaseModel):
    """Result of `find_affected`. JSON-stable: tuples are sorted."""

    model_config = ConfigDict(frozen=True)

    changed: tuple[str, ...]
    unresolved: tuple[str, ...]
    deleted: tuple[str, ...]
    impacted_modules: tuple[str, ...]
    impacted_tests: tuple[str, ...]
    # The cap the caller asked for; None is the full reverse closure.
    depth: int | None
    # Test files and other modules the unbounded walk selects and `depth` left
    # out (#1197). Both 0 when `depth` is None.
    tests_beyond_depth: int = 0
    modules_beyond_depth: int = 0
    # Set when a changed conftest applies to every test file, so that selecting
    # the whole suite does not read as a bug (#1175), or when a changed file is
    # in `run_all_matches`.
    whole_suite_reason: str | None = None
    # Changed files that archy.yaml says select the whole suite (#1178).
    run_all_matches: tuple[RunAllMatch, ...] = ()
    run_all_unmatched_patterns: tuple[str, ...] = ()
    # Changed modules whose file name does not say "test". Not on the wire: it
    # only decides `empty_caveat`.
    changed_not_test_named: tuple[str, ...] = Field(default=(), exclude=True)
    test_filter: str | None = None
    # As `Impact.opaque_sites`, over `changed` and everything impacted.
    opaque_sites: tuple[OpaqueSite, ...] = ()
    opaque_sites_omitted: int = 0
    opaque_sites_outside: tuple[OpaqueSite, ...] = ()
    opaque_sites_outside_omitted: int = 0
    unreadable_dirs: tuple[str, ...] = ()
    # Files that did not parse cleanly (#1187): tests behind them may be unselected.
    unparsed_files: tuple[str, ...] = ()
    # Near misses for `unresolved` (#631), as `Impact.unresolved_hints`.
    unresolved_hints: tuple[UnresolvedHint, ...] = ()
    # The uv workspace members the change reaches, by project name (#1180); empty
    # when the project is not a uv workspace.
    workspace_members: tuple[str, ...] = ()

    # `computed_field` for the same reason as `Impact.empty_caveat`: a plain
    # property is dropped by `model_dump()` and so never reaches the MCP wire.
    @computed_field
    @property
    def opaque_sites_caveat(self) -> str | None:
        if not self.whole_suite_reason and self.opaque_sites_outside:
            return OPAQUE_OUTSIDE_CAVEAT
        return None

    @computed_field
    @property
    def empty_caveat(self) -> str | None:
        if self.run_all:
            return None if self.impacted_tests else _RUN_ALL_NO_TESTS_CAVEAT
        if not self.changed or not set(self.impacted_tests) <= set(self.changed_not_test_named):
            return None
        if self.tests_beyond_depth:
            # The static-only caveats would say no import edge reaches a test.
            return (
                f"{self.tests_beyond_depth} test file(s) lie beyond depth={self.depth}, so the "
                "cap cut this selection short. Omit the depth to select them."
            )
        if self.impacted_tests:
            return _CHANGED_HELPERS_ONLY_CAVEAT
        return STATIC_ONLY_CAVEAT

    @computed_field
    @property
    def run_all(self) -> bool:
        """A changed file matched `affected.run_all_when_changed`."""
        return bool(self.run_all_matches)

    @computed_field
    @property
    def nothing_resolved(self) -> bool:
        """No file resolved to a module, so "0 tests affected" answers nothing.

        Deleted or renamed files do not count as unresolved here: they have their
        own explanation (`deleted_reason`), and a run of only those is not a
        lookup that failed. Never true with `run_all`, which selects tests
        without looking a module up.
        """
        return bool(self.unresolved) and not self.changed and not self.run_all

    @computed_field
    @property
    def partly_resolved(self) -> bool:
        """Some files resolved and some did not, so the selection is partial (#1176).

        Deleted or renamed files are left to `deleted_reason`, as in
        `nothing_resolved`. With `run_all` the selection is the whole suite, not
        a partial one.
        """
        return bool(self.unresolved) and bool(self.changed) and not self.run_all

    @computed_field
    @property
    def deleted_reason(self) -> str | None:
        if self.deleted:
            return DELETED_OR_RENAMED_REASON
        return None


def find_affected(
    graph: nx.DiGraph,
    files: list[Path],
    *,
    project_root: Path,
    depth: int | None = None,
    test_filter: str | None = None,
    run_all: RunAllRule | None = None,
) -> Affected:
    """Return modules and tests transitively affected by `files`.

    Traversal is the full reverse-reachable set, matching
    `archy.impact.find_impact`. `depth`, if provided, stops it after that many
    hops, and `tests_beyond_depth` / `modules_beyond_depth` count what the
    unbounded walk would have added. `test_filter`, if
    provided, is a recursive glob (`**` matches any number of path
    segments) evaluated against project-relative POSIX paths; when
    omitted, the built-in pytest conventions in `_AUTO_TEST_GLOBS` plus
    "any path segment named 'tests'" are used. Raises `ValueError` when
    `test_filter` matches no file in the graph, because then every test
    would be reported as a non-test (see `_refuse_unmatched_filter`).

    `impacted_tests` and `impacted_modules` are disjoint by construction:
    every impacted module is in exactly one of them. `impacted_tests` is what
    to run, so unlike `impacted_modules` it can hold changed files (#1175).
    Implicit package-initialization edges count as one hop each.

    A file matching `run_all` puts every test file in `impacted_tests`, and is
    left out of `unresolved` and `deleted`: the whole suite answers for it.
    """
    _require_depth(depth)
    hits = run_all.hits(files, project_root) if run_all else RunAllHits()
    changed, unresolved, deleted, unresolved_hints = _look_up(graph, files, project_root, hits)

    reached = _ancestors(with_package_init_edges(graph), changed, depth=depth)

    is_test = _test_classifier(project_root, test_filter)
    if test_filter is not None:
        _refuse_unmatched_filter(graph, test_filter, project_root, is_test)
    impacted, everything = (_internal_dependents(graph, nodes, changed) for nodes in reached)
    select = partial(_select_tests, graph, changed, is_test=is_test)
    tests, modules = select(impacted)
    tests_beyond, modules_beyond = _count_beyond(select, impacted, everything, (tests, modules))
    if hits.matches:
        # `modules` holds no test file, so only `tests` grows.
        tests |= _tests_under(graph, project_root.resolve(), is_test)
        tests_beyond = 0

    # `impacted` too: conftest expansion drops the conftest itself, which is
    # where plugin loading usually sits.
    seen = impacted | tests | modules
    opaque_sites, opaque_sites_omitted = opaque_sites_in(graph, changed, seen)
    outside, outside_omitted = opaque_sites_outside(graph, changed, seen)

    return Affected(
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        unparsed_files=scan_caveats(graph).unparsed_files,
        opaque_sites=opaque_sites,
        opaque_sites_omitted=opaque_sites_omitted,
        opaque_sites_outside=outside,
        opaque_sites_outside_omitted=outside_omitted,
        changed=tuple(sorted(changed)),
        unresolved=tuple(sorted(unresolved)),
        unresolved_hints=unresolved_hints,
        deleted=tuple(sorted(deleted)),
        impacted_modules=tuple(sorted(modules)),
        impacted_tests=tuple(sorted(tests)),
        depth=depth,
        tests_beyond_depth=tests_beyond,
        modules_beyond_depth=modules_beyond,
        test_filter=test_filter,
        whole_suite_reason=hits.reason
        or _whole_suite_reason(graph, changed, project_root, is_test),
        run_all_matches=hits.matches,
        run_all_unmatched_patterns=hits.unmatched_patterns,
        changed_not_test_named=_not_test_named(graph, changed),
    )


def _require_depth(depth: int | None) -> None:
    if depth is not None and depth < 1:
        raise ValueError(f"depth must be >= 1, got {depth}")


def _look_up(
    graph: nx.DiGraph, files: list[Path], project_root: Path, hits: RunAllHits
) -> tuple[set[str], list[str], list[str], tuple[UnresolvedHint, ...]]:
    """(changed modules, unresolved, deleted, hints), leaving out what `hits` answers for."""
    changed, unresolved, deleted = _resolve_files(graph, files, project_root)
    unresolved, deleted = (
        [f for f in paths if f not in hits.inputs] for paths in (unresolved, deleted)
    )
    deleted, unresolved, hints = _reclassify_typos(graph, deleted, unresolved, project_root)
    return changed, unresolved, deleted, hints


def _resolve_files(
    graph: nx.DiGraph, files: list[Path], project_root: Path
) -> tuple[set[str], list[str], list[str]]:
    """`files` as (changed modules, unresolved paths, deleted or renamed paths)."""
    modules_at = _index_by_path(graph)
    changed: set[str] = set()
    unresolved: list[str] = []
    deleted: list[str] = []
    for f in files:
        resolved = Path(os.path.realpath(f))
        qualnames = modules_at.get(resolved)
        if qualnames:
            changed.update(qualnames)
        elif _is_deleted_or_renamed(resolved, project_root):
            deleted.append(str(f))
        else:
            unresolved.append(str(f))
    return changed, unresolved, deleted


def _reclassify_typos(
    graph: nx.DiGraph, deleted: list[str], unresolved: list[str], project_root: Path
) -> tuple[list[str], list[str], tuple[UnresolvedHint, ...]]:
    """Move a "deleted" path with a close match to `unresolved`, and hint every near miss.

    A mistyped `.py` path does not exist, so it is first classed as deleted, which
    reads as a typo of nothing (#631). A path that is close to a current module is
    far more likely a typo or a rename than a deletion, so it is reported with the
    suggestion instead. A path with no near miss stays deleted and its output is
    unchanged.
    """
    # No `base`: each ref already holds PATH, and is read from the working directory
    # as `_resolve_files` read it. Joining `project_root` again doubled PATH (#1952).
    hints = hint_unresolved(graph, [*unresolved, *deleted])
    near = {h.ref for h in hints}
    typos = [d for d in deleted if d in near]
    return (
        [d for d in deleted if d not in near],
        [*unresolved, *typos],
        hints,
    )


def _split_tests(graph: nx.DiGraph, impacted: set[str], is_test) -> tuple[set[str], set[str]]:
    """`impacted` as (tests, other modules)."""
    tests = {q for q in impacted if (path := graph.nodes[q].get("path")) and is_test(Path(path))}
    return tests, impacted - tests


def _refuse_unmatched_filter(
    graph: nx.DiGraph, test_filter: str, project_root: Path, is_test
) -> None:
    """Raise `ValueError` when no file in `graph` matches `test_filter`.

    Every file the filter misses counts as a non-test, so a typo moved each test
    into `impacted_modules` and the empty `impacted_tests` then read as "no
    static edge reaches this" (#660). The check runs over the whole graph, not
    the impacted set: a filter that matches a test but no impacted one is a
    true empty answer. Refusing is a design choice following AGENTS.md, "A name
    that matched nothing is a refusal"; no lint enforces that rule, and the
    stdout of `--quiet` is the path list xargs reads, so a reason cannot go there.
    Near misses are directories, written as filters, because that is the form
    the caller has to type next.
    """
    paths = [Path(raw) for _, data in graph.nodes(data=True) if (raw := data.get("path"))]
    if any(is_test(path) for path in paths):
        return
    root = project_root.resolve()
    directories = {
        parent.as_posix()
        for path in paths
        if (rel := _rel_to_root(path, root)) is not None
        for parent in rel.parents
        if parent != Path(".")
    }
    literal = re.split(r"[*?]", test_filter, maxsplit=1)[0].rstrip("/")
    near = suggest_modules(directories, literal)
    hint = f"; did you mean {', '.join(f'{d}/**' for d in near)}?" if near else ""
    raise ValueError(f"test filter {test_filter!r} {_FILTER_MATCHED_NOTHING}{hint}")


def _select_tests(
    graph: nx.DiGraph, changed: set[str], impacted: set[str], is_test
) -> tuple[set[str], set[str]]:
    """(tests to run, other impacted modules)."""
    tests, modules = _split_tests(graph, impacted, is_test)
    # A changed conftest goes in even when it is not classified as a test, so it expands.
    tests |= _changed_tests(graph, changed, is_test) | _conftests(graph, changed)
    return _expand_conftests(graph, tests, modules, is_test)


def _count_beyond(
    select, impacted: set[str], everything: set[str], selected: tuple[set[str], set[str]]
) -> tuple[int, int]:
    """(test files, other modules) that `select(everything)` adds to `selected`.

    `selected` is `select(impacted)`, passed in because selecting is slow with many
    conftests. Selections are compared, not the walks, so a conftest past the cap
    counts the tests it serves and not itself.
    """
    if impacted == everything:
        return 0, 0
    tests, modules = selected
    every_test, every_module = select(everything)
    return len(every_test - tests), len(every_module - modules)


def _changed_tests(graph: nx.DiGraph, changed: set[str], is_test) -> set[str]:
    """The changed files that are themselves tests to run.

    `__init__.py` is left out, as in `_tests_under`: it holds no test, and the
    modules inside its package reach it through the implicit init edges.
    """
    tests, _ = _split_tests(graph, changed, is_test)
    return {q for q in tests if Path(graph.nodes[q]["path"]).name != "__init__.py"}


def _not_test_named(graph: nx.DiGraph, names: set[str]) -> tuple[str, ...]:
    """Those whose file name matches no `_AUTO_TEST_GLOBS`, whatever `--filter` says.

    A filter such as `tests/**` matches helpers too, so it cannot tell a test
    from one; the file name is the only evidence used.
    """
    patterns = [compile_glob(g) for g in _AUTO_TEST_GLOBS]
    return tuple(
        sorted(
            q
            for q in names
            if not any(p.fullmatch(Path(graph.nodes[q]["path"]).name) for p in patterns)
        )
    )


def _conftests(graph: nx.DiGraph, names: set[str]) -> set[str]:
    return {
        q
        for q in names
        if (path := graph.nodes[q].get("path")) and Path(path).name == "conftest.py"
    }


def _tests_under(graph: nx.DiGraph, directory: Path, is_test) -> set[str]:
    """Every test-classified file in or below `directory`."""
    found: set[str] = set()
    for q, data in graph.nodes(data=True):
        if data.get("external"):
            continue
        npath = data.get("path")
        if not npath:
            continue
        np = _in_tree(Path(npath))
        if np.name in {"conftest.py", "__init__.py"}:
            continue
        if is_test(np) and np.is_relative_to(directory):
            found.add(q)
    return found


def _expand_conftests(
    graph: nx.DiGraph,
    tests: set[str],
    modules: set[str],
    is_test,
) -> tuple[set[str], set[str]]:
    """Replace ``conftest.py`` nodes with the tests they serve.

    A ``conftest.py`` is classified as a test only because of its path (under
    ``tests/`` or matching ``--filter``), or it lands in ``impacted_modules``
    when it sits outside those conventions (e.g. a repo-root conftest). Either
    way it is not itself a runnable test file: expand it to every
    test-classified graph node whose path is in or below the conftest's
    directory, then drop the conftest.
    """
    tests = set(tests)
    modules = set(modules)
    for cq in _conftests(graph, tests | modules):
        served = _tests_under(graph, _in_tree(Path(graph.nodes[cq]["path"])).parent, is_test)
        tests.discard(cq)
        modules.discard(cq)
        tests |= served
    return tests, modules


def _whole_suite_reason(
    graph: nx.DiGraph, changed: set[str], project_root: Path, is_test
) -> str | None:
    """Why every test file is selected, when a changed conftest applies to all of them."""
    conftests = _conftests(graph, changed)
    if not conftests:
        return None  # `_tests_under` resolves every node; skip it for most runs
    root = project_root.resolve()
    suite = _tests_under(graph, root, is_test)
    if not suite:
        return None
    for path in sorted(_in_tree(Path(graph.nodes[q]["path"])) for q in conftests):
        if _tests_under(graph, path.parent, is_test) == suite:
            return (
                f"{path.relative_to(root).as_posix()} changed and applies to every test file "
                "archy found, so the whole suite is selected"
            )
    return None


def _is_deleted_or_renamed(path: Path, project_root: Path) -> bool:
    """A project `.py` the scan could not have read.

    `resolve` follows parents that still exist when the file itself is gone.
    A file that is present was visible to the scan, so it stays unresolved
    even when it is not a module.
    """
    if path.suffix != ".py":
        return False
    # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
    resolved = Path(os.path.realpath(path))
    # `realpath` leaves a link in place only when it loops. Such a path is there,
    # though it does not "exist".
    if on_disk(resolved) or any(os.path.islink(p) for p in (resolved, *resolved.parents)):
        return False
    return _rel_to_root(resolved, project_root.resolve()) is not None


def _ancestors(
    graph: nx.DiGraph, sources: set[str], *, depth: int | None
) -> tuple[set[str], set[str]]:
    """(reverse-reachable from `sources` within `depth` hops, reachable at any distance).

    Layer `n` of a multi-source BFS holds the nodes whose nearest source is `n`
    hops away. Both sets hold the sources, and they are equal when `depth` is None.
    """
    reverse = graph.reverse(copy=False)
    layers = list(nx.bfs_layers(reverse, [s for s in sources if s in reverse]))
    kept = layers if depth is None else layers[: depth + 1]
    return {q for layer in kept for q in layer}, {q for layer in layers for q in layer}


def _internal_dependents(graph: nx.DiGraph, reached: set[str], changed: set[str]) -> set[str]:
    return {q for q in reached - changed if not graph.nodes[q].get("external")}


def _test_classifier(project_root: Path, test_filter: str | None):
    """Return a callable `path -> bool` that decides if `path` is a test file.

    If `test_filter` is given, only that glob applies (single-pattern mode,
    so users can express tighter or looser rules than the defaults).
    Otherwise the auto-detection rules apply: filename matches `test_*.py`
    or `*_test.py`, OR any path segment equals `tests`.
    """
    root = project_root.resolve()

    if test_filter is not None:
        pattern = compile_glob(test_filter)

        def _user(path: Path) -> bool:
            rel = _rel_to_root(path, root)
            if rel is None:
                return False
            return bool(pattern.fullmatch(rel.as_posix()))

        return _user

    auto_patterns = [compile_glob(g) for g in _AUTO_TEST_GLOBS]

    def _auto(path: Path) -> bool:
        rel = _rel_to_root(path, root)
        if rel is None:
            return False
        if any(p.fullmatch(rel.as_posix()) for p in auto_patterns):
            return True
        return _AUTO_TEST_DIR in rel.parts

    return _auto


def _in_tree(path: Path) -> Path:
    """`path` with its directory resolved: a symlinked file stays where it sits (#1575)."""
    return path.parent.resolve() / path.name


def _rel_to_root(path: Path, root: Path) -> Path | None:
    """`path` relative to `root`, its directory resolved, or None if it falls outside.

    Both classifier closures need the project-relative path; centralizing the
    resolve + `relative_to` guard keeps the out-of-tree handling identical.
    """
    try:
        return _in_tree(path).relative_to(root)
    except ValueError:
        return None
