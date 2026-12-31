"""Change coupling (temporal coupling): module pairs that change together in
git history but share no import/call edge (advisory, not a score axis).

The import + call graph captures *structural* coupling. This captures
*behavioral* coupling (Gall et al.; Tornhill / CodeScene's logical-coupling
lineage, the same git history `archy hotspots` mines): two modules that change
together commit after commit yet have no edge between them signal a hidden
dependency or a missing abstraction the structural analysis cannot see. The
output is deliberately filtered to pairs the graph *misses* (no import/call edge
either direction), so it complements the graph rather than restating it, and the
framing is agent-actionable ("you're editing X; Y historically co-changes, check
Y").

Co-change is noisy: a single sweeping commit (a reformat, a mass rename, a
license-header pass) touches hundreds of files and would couple all of them.
Two defenses, both required before the signal is trustworthy:

* **Commit-size normalization** - a commit touching more than `max_commit_files`
  `.py` files is dropped entirely (from both the pair counts and the per-file
  denominators), so only focused commits vote. This is why `git_cochange`'s
  per-file `counts` differ from `gitlog.git_churn` (which caps nothing): the
  coupling denominator is "focused commits touching this file", the honest base
  for "when I touch it in a real change, how often does the other come along".
* **A coupling-strength threshold** - `confidence = support / min(count_a,
  count_b)` is association-rule confidence from the less frequently changed
  file to the other. A minimum `support` filters out pairs with too little
  evidence. Code Maat's degree of coupling uses the average of the two counts
  as its denominator.

Both defaults are calibrated on the bench, same FP discipline as the duplicate
(§12b) and dead-code (§12) studies; see `docs/research/RESEARCH_METRICS.md` §7.
Advisory only, never folded into `archy score`.

Known limitations (all advisory-tolerable): a module that changes mostly in
sweeps but co-changes with another in a handful of *focused* commits can show
high `confidence` on thin evidence, since sweeps are excluded from both the
numerator and the denominator; the displayed `support` (commit count) is the
honest evidence base and `min_support` is the backstop. A frequently changed
hub file can have high confidence with many rarely changed files even when
only a small fraction of its own commits touch any one of them. Merge-commit conflict
resolutions are invisible under the default `git log` (which shows no diff for
merges), so co-change that happens only in an evil merge is undercounted.

archy:owns        CoChangeData, CoChangeHint, CouplingPair, co_changed_with,
                  compute_coupling, git_cochange, internal_module_paths, link_rank
archy:mirrored-by compute_coupling -> archy.cli_git, bench.coupling_sweep,
                  internal_module_paths -> archy.cli_git, archy.mcp_runs_graph,
                  bench.coupling_sweep
"""

from __future__ import annotations

import subprocess
from collections import Counter
from collections.abc import Callable, Iterable
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.disk_names import DiskNames
from archy.gitcmd import git_command, git_env
from archy.gitlog import (
    NameStatusEntry,
    fold_rename,
    normalize_py_path,
    parse_name_status_z,
    resolve_repo_root,
    resolve_since_log_args,
)
from archy.path_kinds import is_test_path

# Placeholder defaults; calibrated on the bench (bench/coupling_sweep.py ->
# bench/coupling_results.md) before shipping, mirroring how the duplicate
# `--min-nodes` and hotspot churn-window defaults were settled.
DEFAULT_MIN_SUPPORT = 5
DEFAULT_MIN_CONFIDENCE = 0.5
# A commit touching more than this many `.py` files is a sweeping change
# (reformat / mass rename / dependency bump), not a focused edit that couples
# its files. Above the cap the C(n, 2) pairs it would mint are pure noise, so it
# is dropped wholesale.
DEFAULT_MAX_COMMIT_FILES = 30


class CoChangeData(NamedTuple):
    """Raw co-change tallies from one `git log` pass over focused commits.

    A `NamedTuple`, not a frozen pydantic model: this is internal plumbing
    (like `git_churn`'s bare `dict` return), and `pair_support` can hold
    millions of entries on a large repo, so paying pydantic per-item validation
    to build it would be wasteful and buys nothing (it is never serialized).

    `counts`: per-file focused-commit count (the confidence denominator).
    `pair_support`: focused commits touching both files, keyed by the file-path
    pair sorted so `(a, b)` and `(b, a)` collapse to one entry.
    """

    counts: dict[str, int]
    pair_support: dict[tuple[str, str], int]


class CouplingPair(BaseModel):
    """One behaviorally-coupled, structurally-unconnected module pair.

    Modules are ordered (`module_a < module_b`) for deterministic output.
    `support` is the number of focused commits touching both; `confidence` is
    `support / min(count_a, count_b)`, the fraction of the rarer module's
    focused commits that also touched the other - the primary ranking key.
    """

    model_config = ConfigDict(frozen=True)

    module_a: str
    module_b: str
    path_a: str
    path_b: str
    support: int
    confidence: float
    count_a: int
    count_b: int


class CoChangeHint(BaseModel):
    """A directional co-change hint for one edited (target) module.

    `module` is the structurally-unconnected module that historically
    co-changes with `coupled_to` (an edited module), so the reader should check
    it even though the import graph shows no dependency. `confidence` / `support`
    are the same coupling strength / commit count as `CouplingPair`. Directional
    (unlike the symmetric `CouplingPair`) so it can hang off a blast-radius
    result as "you edited X; historically Y co-changes, check Y".
    """

    model_config = ConfigDict(frozen=True)

    module: str
    path: str
    coupled_to: str
    confidence: float
    support: int


def git_cochange(
    root: Path,
    *,
    since: str | None = None,
    max_commit_files: int = DEFAULT_MAX_COMMIT_FILES,
    keep_paths: frozenset[str] | None = None,
) -> CoChangeData | None:
    """Mine co-change tallies from `git log`, or `None` if `root` is not a repo.

    One `git log -z -M --name-status --format=%H` pass: each commit is a `%H`
    marker followed by its NUL-delimited name-status records, so files are
    bucketed per commit (unlike `git_churn`, whose per-file pass discards the
    grouping).
    Rename (`R`) / copy (`C`) lines count the current path, and `R` links are
    remembered so a file's pre-rename history folds onto its final path -
    keeping a co-change pair stable across a `git mv` instead of splitting it.

    `max_commit_files` drops sweeping commits (see module docstring).
    `keep_paths`, when given, restricts counting to those resolved paths (the
    project's internal module files); this both scopes the result to rankable
    pairs and bounds `pair_support` on large repos, where the unrestricted
    cross product would be enormous.

    Rename folding shares `git_churn`'s model: if a path is reused after a
    `git mv` (a *new* `a.py` created after `a.py` was renamed to `b.py`), both
    fold onto `b.py`, so the reused path's history is attributed to the current
    file. This is a rare edge that needs `min_support` recurrences to surface a
    pair, accepted for parity with the churn pass.
    """
    repo_root = resolve_repo_root(root)
    if repo_root is None:
        return None

    try:
        log_proc = subprocess.run(
            _log_command(repo_root, since),
            capture_output=True,
            text=True,
            errors="surrogateescape",
            check=True,
            env=git_env(),
        )
    except subprocess.CalledProcessError:
        return None

    commits, renames = _group_commits(parse_name_status_z(log_proc.stdout))
    names = DiskNames(root.resolve())

    # A folded path can occur in thousands of commits. Resolve it once per log.
    @cache
    def normalized(path: str) -> str | None:
        return normalize_py_path(repo_root, path, names)

    return _count_cochanges(
        (_py_files(raw_files, renames, normalized) for raw_files in commits),
        max_commit_files=max_commit_files,
        keep_paths=keep_paths,
    )


def _log_command(repo_root: Path, since: str | None) -> list[str]:
    """The `git log` call whose output `_group_commits` reads."""
    # `-M` forces rename detection regardless of the user's `diff.renames` config
    # so the `R` records the rename-folding relies on are always present. `-z`
    # keeps quotes, tabs, backslashes and newlines in paths raw; without it git
    # C-quotes them and they never join to a graph node (#1628).
    cmd = git_command(
        repo_root,
        "log",
        "--root",  # Count the initial commit even with log.showRoot=false.
        "-M",
        "-z",
        "--name-status",
        "--format=%H",
    )
    if since:
        cmd.extend(resolve_since_log_args(repo_root, since))
    return cmd


def _group_commits(
    entries: Iterable[NameStatusEntry],
) -> tuple[list[list[str]], dict[str, str]]:
    """The current paths each commit touched, and where each renamed path ended up."""
    commits: list[list[str]] = []
    current: list[str] = []
    current_commit: str | None = None
    renames: dict[str, str] = {}
    for entry in entries:
        if entry.commit is not None and entry.commit != current_commit:
            if current:
                commits.append(current)
            current = []
            current_commit = entry.commit
        current.append(_current_path(entry, renames))
    if current:
        commits.append(current)
    return commits, renames


def _current_path(entry: NameStatusEntry, renames: dict[str, str]) -> str:
    """The path one record leaves behind, recording it in `renames` if it moved."""
    if entry.status[:1] not in ("R", "C"):
        return entry.paths[0]
    old, new = entry.paths
    if entry.status[:1] == "R":
        renames[old] = fold_rename(renames, new)
    return new


def _py_files(
    raw_files: list[str], renames: dict[str, str], normalize: Callable[[str], str | None]
) -> set[str]:
    """One commit's `.py` files, resolved and folded onto their final names."""
    paths = (normalize(fold_rename(renames, raw)) for raw in raw_files)
    return {path for path in paths if path is not None}


def _count_cochanges(
    commits: Iterable[set[str]], *, max_commit_files: int, keep_paths: frozenset[str] | None
) -> CoChangeData:
    """Tally files and file pairs over the focused commits."""
    counts: Counter[str] = Counter()
    pair_support: Counter[tuple[str, str]] = Counter()
    for all_py in commits:
        # The cap measures the WHOLE commit's `.py` footprint, before scoping to
        # internal modules: a 300-file reformat that grazes three modules is
        # still a sweep, and those three did not meaningfully co-change. Drop it
        # wholesale rather than let the incidental pair through.
        if not all_py or len(all_py) > max_commit_files:
            continue
        touched = all_py if keep_paths is None else all_py & keep_paths
        for f in touched:
            counts[f] += 1
        for a, b in combinations(sorted(touched), 2):
            pair_support[(a, b)] += 1
    return CoChangeData(counts=dict(counts), pair_support=dict(pair_support))


def internal_module_paths(graph: nx.DiGraph) -> dict[str, tuple[str, ...]]:
    """Map each internal module's resolved file path to the qualnames it has.

    Keyed by `str(Path(path).resolve())` so it joins directly against the
    resolved paths `git_cochange` emits. External nodes and nodes without a
    path are skipped. Links can give one file several modules (#1820); the
    ones `link_rank` puts first are named: the module that sits at the file,
    or every package whose `__init__.py` links to it.
    """
    found: dict[str, dict[tuple[bool, bool], list[str]]] = {}
    for node, data in sorted(graph.nodes(data=True)):
        path = data.get("path")
        if path and not data.get("external"):
            key = str(Path(path).resolve())
            found.setdefault(key, {}).setdefault(link_rank(path, key), []).append(node)
    return {key: tuple(at[min(at)]) for key, at in found.items()}


def link_rank(path: str | Path, real: str) -> tuple[bool, bool]:
    """Where a module at `path` stands among those of the file `real`; lowest names the file.

    First the module that sits at the file, then a link to it, and last a link
    named as a test: that one is the file under a name pytest collects.
    """
    return str(path) != real, is_test_path(Path(path).name)


def compute_coupling(
    graph: nx.DiGraph,
    cochange: CoChangeData,
    *,
    min_support: int = DEFAULT_MIN_SUPPORT,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> list[CouplingPair]:
    """Rank internal module pairs by co-change confidence, no structural edge.

    A pair is surfaced only if both endpoints are internal modules, they have
    NO import/call edge in either direction (the graph already covers structural
    coupling), `support >= min_support`, and `confidence >= min_confidence`.
    Ranked by `(-confidence, -support, module_a, module_b)`.
    """
    path_to_modules = internal_module_paths(graph)
    out: list[CouplingPair] = []
    for (path_a, path_b), support in cochange.pair_support.items():
        if support < min_support:
            continue
        count_a = cochange.counts.get(path_a, 0)
        count_b = cochange.counts.get(path_b, 0)
        denom = min(count_a, count_b)
        if denom == 0:  # defensive: a supported pair always has positive counts
            continue
        confidence = support / denom
        if confidence < min_confidence:
            continue
        for module_a, module_b in _unconnected_modules(graph, path_to_modules, (path_a, path_b)):
            # Order the two endpoints so output is deterministic and each pair
            # appears once; carry each module's own path and count alongside it.
            first, second = sorted([(module_a, path_a, count_a), (module_b, path_b, count_b)])
            out.append(
                CouplingPair(
                    module_a=first[0],
                    module_b=second[0],
                    path_a=first[1],
                    path_b=second[1],
                    support=support,
                    confidence=confidence,
                    count_a=first[2],
                    count_b=second[2],
                )
            )
    out.sort(key=lambda c: (-c.confidence, -c.support, c.module_a, c.module_b))
    return out


def _unconnected_modules(
    graph: nx.DiGraph, path_to_modules: dict[str, tuple[str, ...]], paths: tuple[str, str]
) -> list[tuple[str, str]]:
    """Each module at one of `paths` with each at the other, where neither imports the other."""
    at_a, at_b = (path_to_modules.get(path, ()) for path in paths)
    return [
        (module_a, module_b)
        for module_a in at_a
        for module_b in at_b
        if not (graph.has_edge(module_a, module_b) or graph.has_edge(module_b, module_a))
    ]


def co_changed_with(
    graph: nx.DiGraph,
    cochange: CoChangeData,
    targets: frozenset[str],
    *,
    exclude: frozenset[str] = frozenset(),
    min_support: int = DEFAULT_MIN_SUPPORT,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> list[CoChangeHint]:
    """Modules that co-change with a `targets` set but have no structural edge to it.

    Reuses `compute_coupling`'s pair logic, then keeps each no-edge pair with
    exactly one endpoint in `targets` (a pair fully inside `targets` is two
    modules already being edited together, not a hint). The other endpoint is
    the hint; a partner in `exclude` (e.g. modules already in the blast radius)
    or itself a target is dropped, so hints surface only the *hidden* couplings.
    Ranked by `(-confidence, -support, module)`.
    """
    pairs = compute_coupling(
        graph, cochange, min_support=min_support, min_confidence=min_confidence
    )
    found = [hint for hint in (_hint(pair, targets) for pair in pairs) if hint is not None]
    hints = [(hint, file) for hint, file in found if hint.module not in exclude]
    hints.sort(key=lambda found: (-found[0].confidence, -found[0].support, found[0].module))
    # One hint for a module and a target file: a file that is two targets (two
    # packages sharing an `__init__`) pairs with the module once for each (#1820).
    first = {(hint.module, file): hint for hint, file in reversed(hints)}
    return [hint for hint, file in hints if first[hint.module, file] is hint]


def _hint(pair: CouplingPair, targets: frozenset[str]) -> tuple[CoChangeHint, str] | None:
    """The end of `pair` outside `targets` and the file of the end inside, when one is.

    Both inside is two modules already edited together, and neither is no hint.
    """
    ends = [(pair.module_a, pair.path_a), (pair.module_b, pair.path_b)]
    inside = [end for end in ends if end[0] in targets]
    outside = [end for end in ends if end[0] not in targets]
    if len(inside) != 1:
        return None
    (target, target_path), (partner, partner_path) = inside[0], outside[0]
    hint = CoChangeHint(
        module=partner,
        path=partner_path,
        coupled_to=target,
        confidence=pair.confidence,
        support=pair.support,
    )
    return hint, target_path
