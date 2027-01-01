"""Duplicate-function detection via AST-shape hashing (advisory, not a score axis).

Clusters functions whose *normalized* body shape is identical: identifiers and
literals are folded to placeholders before hashing (see
`archy.complexity._analyze_body`), so two functions that differ only by names,
literal values or layout (commas, semicolons, optional parentheses, comments, the
docstring) land in the same cluster. A minimum `size` (normalized AST-node
count) threshold skips trivial getters and stubs, whose shapes collide but are
not duplication in the refactor-this sense.

This is a same-shape cluster *surfacer*, not a precision oracle. Output is split
into two tiers by a semantic de-noiser (`classify_variants`): a primary "likely
duplicate" tier (investigate these) and a demoted "variant" tier of
likely-intentional clusters (same-class siblings, `@overload` stubs, trivial
boilerplate, and path-isolated copies - clusters wholly in test suites or
vendoring/isolation dirs, issue #247). Nothing is hidden; the variant tier is
down-ranked, not dropped.
Within the primary tier, `exact` marks byte-identical (Type-1) clusters: the
concrete (un-normalized) body hashes match, so these are real copy-paste, the
highest-confidence slice (~63% precision on a 12-repo re-validation, ~74% on
non-test source, vs ~50% for the tier overall; §12d).

Refactorability is a *semantic* judgment that syntax cannot fully make. The clone
literature is blunt about this: Kapser & Godfrey found up to 71% of real clones
are benign (parameterized "templating" siblings, boilerplate, per-backend
variants), so ~50% refactorability precision is the expected ceiling for any
similarity-only detector, and no production tool (SourcererCC, NiCad, Deckard)
solves the benign-vs-refactorable split - they measure Type-1/2/3 similarity, a
different question. The one non-ML signal that measurably breaks the ceiling is
change-history co-change (a cluster whose members co-change consistently is
refactorable; one that never co-changes is benign, ~94% precision in the
literature). `demote_independent` consumes it (issue #242, via the
change-coupling machinery from #131): a primary cluster whose copies live in
actively-maintained files that never co-change is demoted to the `variant` tier
(reason `"independent"`), lifting primary precision above the syntactic ceiling.
The calling agent remains the final semantic judge. See
`docs/research/RESEARCH_METRICS.md` §12c/§12f.

All of the above is exact AST-shape hashing, which finds only Type-1/2 clones; a
single inserted/reordered statement moves the hash (measured ~0% Type-3 recall,
§12g). `compute_near_duplicates` (issue #246) adds an opt-in, lower-confidence
`"near_miss"` tier for Type-3 (gapped) recall: a graded token-multiset overlap
(`extract_token_bags`, the same folding hashed as a *set* not a sequence) that a
small edit barely perturbs. See §12h.

Never folded into `archy score`. Even at ~50% it beats dead-code detection, which
the same FP discipline rejected outright at ~100% FP.

Unlike module-grained diagnostics (`hotspots`, `dsm`) that read the shared
`nx.DiGraph`, this one is function-grained: the graph keeps only per-module CC
aggregates, so `compute_duplicates` consumes the `(modules, parse_results)` pair
from `archy.graph.parse_project` instead.

archy:owns        DuplicateGroup, DuplicateMember, NearDuplicates, classify_variants,
                  compute_duplicates, compute_near_duplicates, demote_independent,
                  demote_with_git, with_truncation
archy:mirrored-by DuplicateGroup -> archy.cli_render_git, archy.mcp_payloads,
                  archy.mcp_runs_git, bench.diff_duplicates_precision,
                  classify_variants -> archy.cli_git, archy.mcp_runs_git,
                  bench.diff_duplicates_precision, bench.duplicates_cochange_sweep,
                  compute_duplicates -> archy.cli_git, archy.mcp_runs_git,
                  bench.diff_duplicates_precision, bench.duplicates_cochange_sweep,
                  compute_near_duplicates -> archy.cli_git, archy.mcp_runs_git,
                  bench.diff_duplicates_precision, bench.near_duplicates_sweep,
                  demote_independent -> bench.diff_duplicates_precision,
                  bench.duplicates_cochange_sweep, demote_with_git -> archy.cli_git,
                  archy.mcp_runs_git, with_truncation -> archy.cli_render_git,
                  archy.mcp_runs_git
"""

from __future__ import annotations

import warnings
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import combinations, islice
from pathlib import Path
from typing import NamedTuple, TypeVar

from pydantic import BaseModel, ConfigDict

from archy.complexity import (
    FunctionFeatures,
    extract_function_features,
    extract_token_bags,
)
from archy.coupling import git_cochange, link_rank
from archy.graph_models import Module
from archy.parse_models import FunctionComplexity, ParseResult
from archy.path_kinds import is_test_path, project_relative_path

_V = TypeVar("_V")

# 30 is the calibrated shipping default: the FP spot-check (RESEARCH_METRICS.md
# section 12) showed the trivial-boilerplate false positives (property shims,
# one-line delegations) cluster below ~30 normalized nodes, while dropping the
# floor lower floods the list and raising it much higher starts losing genuine
# small duplicates. The floor removes only the trivial tail; the two-tier
# de-noiser (classify_variants) handles the structural intentional-clone classes,
# and co-change history (#131) is the semantic precision layer beyond that.
DEFAULT_MIN_SIZE = 30
DEFAULT_MIN_MEMBERS = 2

# Change-coupling demotion thresholds (issue #242), calibrated on the bench.
# A primary cluster whose copies live in >=2 actively-maintained files that
# never co-change is deliberately independent (per-backend siblings, symmetric
# methods) -> demote. `min_evidence` is the guard against demoting a real but
# rarely-touched duplicate: absence of co-change is only meaningful when both
# files change often enough to have HAD the chance to move together.
DEFAULT_COCHANGE_MIN_SUPPORT = 3
DEFAULT_COCHANGE_MIN_CONFIDENCE = 0.3
DEFAULT_COCHANGE_MIN_EVIDENCE = 5

# Type-3 near-miss thresholds (issue #246), calibrated on the bench (§12h). The
# exact shape-hash catches Type-1/2 but nothing gapped; the token-multiset overlap
# below finds Type-3 clones (a small edit changes the bag only slightly). The
# similarity floor is high (0.85) because the normalized-token vocabulary is tiny,
# so a loose threshold collides unrelated same-shaped functions; the spot-check
# put the FP tail there in coincidental trivial-method (dunder) matches, with the
# top-ranked clusters (async/sync twins, parallel validators) genuine.
DEFAULT_MIN_SIMILARITY = 0.85
# Global cap on pairwise token comparisons in the near-miss pass, the safety
# valve against a size-band with thousands of same-sized functions on a giant
# repo. If hit, the pass returns what it found within budget and says so, both as
# `NearDuplicates.truncated` for payloads and as a warning for library callers.
# Real repos do hit it (#812).
DEFAULT_MAX_NEAR_COMPARISONS = 5_000_000
# What every surface says when it did. `min_nodes` is the one lever a CLI or MCP
# caller has.
NEAR_TRUNCATED_NOTE = (
    "Near-miss results are INCOMPLETE: the pass stopped at its token-comparison "
    "budget, so clusters may be missing, partial or split, near_total is not a "
    "count, and a similarity may read high. For the near-miss tier, a higher "
    "min_nodes (CLI: --min-nodes) leaves fewer pairs to compare."
)


def with_truncation(note: str | None, truncated: bool) -> str | None:
    """A payload `note`, plus the near-miss warning when the pass stopped early."""
    if not truncated:
        return note
    return f"{note} {NEAR_TRUNCATED_NOTE}" if note else NEAR_TRUNCATED_NOTE


class DuplicateMember(BaseModel):
    """One function participating in a duplicate cluster.

    `module` is the module qualname (the `parse_results` key); `qualified_name`
    is the in-module dotted name (e.g. `Foo.bar`); `path` + `line` give the
    file:line citation.
    """

    model_config = ConfigDict(frozen=True)

    module: str
    qualified_name: str
    path: str
    line: int


class DuplicateGroup(BaseModel):
    """A cluster of functions sharing one normalized body shape.

    `size` is the shared normalized AST-node count; `redundancy`
    (`size * (member_count - 1)`) approximates how many normalized nodes could
    be removed by deduplicating down to a single definition, and is the primary
    ranking key.

    `category` is `"duplicate"` (a likely-real duplicate) or `"variant"` (a
    likely-intentional cluster demoted by the semantic de-noiser); a third value
    `"near_miss"` (issue #246) is produced separately by `compute_near_duplicates`
    for Type-3 (gapped) clones, whose members do not all share one `shape_hash`,
    so it carries a graded `similarity` instead. `variant_reason` names which de-noise signal fired
    (`overload` / `property` / `vendored` / `test` / `trivial` / `same_class` /
    `independent`). `vendored` / `test` are pure-path signals (issue #247): every
    member sits in a vendoring/isolation dir or a test suite, so the shared body is
    deliberate isolation or frozen test scaffolding, not refactorable copy-paste.
    `independent` is the git co-change signal (issue #242, set by
    `demote_independent`): the copies live in actively-maintained files that never
    change together, i.e. deliberately parallel implementations. `same_class`
    is the free structural signal (all members are methods of one class); it is set
    by `compute_duplicates`, while `variant_reason` / `category` are finalized by
    `classify_variants` (source + paths) and then `demote_independent` (git).
    """

    model_config = ConfigDict(frozen=True)

    shape_hash: str
    size: int
    member_count: int
    redundancy: int
    members: tuple[DuplicateMember, ...]
    same_class: bool = False
    variant_reason: str | None = None
    category: str = "duplicate"
    exact: bool = False
    # Set only for `category == "near_miss"` (Type-3 clusters from
    # `compute_near_duplicates`, issue #246): the group's weakest pairwise token
    # overlap (multiset Jaccard). None for exact/near-shape clusters, which share
    # one `shape_hash` and so have no graded similarity.
    similarity: float | None = None


def _read_cached(
    cache: dict[str, dict[int, _V]], path: str, extract: Callable[[bytes], dict[int, _V]]
) -> dict[int, _V]:
    """Memoize `extract(file_bytes)` (a per-def-line map) by path, reading each
    file at most once across a duplicate pass. A file that cannot be read caches
    as `{}` so its per-function signals abstain rather than crash. Shared by the
    source-reading (`classify_variants`) and token-bag (`compute_near_duplicates`)
    passes."""
    cached = cache.get(path)
    if cached is None:
        try:
            cached = extract(Path(path).read_bytes())
        except OSError:
            cached = {}
        cache[path] = cached
    return cached


def _sized_functions(
    modules: list[Module], parse_results: dict[str, ParseResult], min_size: int
) -> Iterator[tuple[str, str, FunctionComplexity]]:
    """Yield `(module_qualname, resolved_path, fn)` for each function clearing the
    size floor with a non-empty shape - the candidate set shared by the exact
    (`compute_duplicates`) and near-miss (`compute_near_duplicates`) passes. The
    resolved `path` matches what `git_cochange` / a graph node emit."""
    for qual, path in _one_module_per_file(modules).items():
        result = parse_results.get(qual)
        if result is not None:
            yield from ((qual, path, fn) for fn in result.functions if _clears_floor(fn, min_size))


def _one_module_per_file(modules: list[Module]) -> dict[str, str]:
    """`{module: its file, links followed}`, one module for each file.

    Links can make one file several modules (#1820), and it is no copy of
    itself. The one `link_rank` puts first is named, the module that sits at
    the file if there is one; among equals, the first by name.
    """
    # Resolved, as git names a symlinked file by its target.
    at = [(str(m.path.resolve()), m) for m in modules]
    at.sort(key=lambda found: (link_rank(found[1].path, found[0]), found[1].qualname))
    owner: dict[str, str] = {}
    for path, module in at:
        owner.setdefault(path, module.qualname)
    return {qual: path for path, qual in owner.items()}


def _clears_floor(fn: FunctionComplexity, min_size: int) -> bool:
    """A non-empty shape at or above the size floor."""
    return bool(fn.shape_hash) and fn.size >= min_size


def _member(qual: str, path: str, fn: FunctionComplexity) -> DuplicateMember:
    return DuplicateMember(module=qual, qualified_name=fn.qualified_name, path=path, line=fn.line)


def _member_sort_key(m: DuplicateMember) -> tuple[str, int, str]:
    """Order within a group, shared so the exact and near-miss tiers cannot drift."""
    return (m.module, m.line, m.qualified_name)


def compute_duplicates(
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    *,
    min_size: int = DEFAULT_MIN_SIZE,
    min_members: int = DEFAULT_MIN_MEMBERS,
) -> list[DuplicateGroup]:
    """Cluster functions by normalized body shape across all modules.

    Buckets every function whose `size >= min_size` by its `shape_hash`, keeps
    buckets with at least `min_members` members, and returns them ranked by
    `(-redundancy, -size, -member_count, shape_hash)`. Clustering is by
    `shape_hash` alone; the 128-bit blake2b digest makes accidental collision
    negligible, so a composite key is unnecessary.

    Raises `ValueError` for `min_members < 2` (a group of one is not a
    duplicate); the invariant lives here so every caller inherits it, not just
    the CLI.
    """
    if min_members < 2:
        raise ValueError(f"min_members must be >= 2; got {min_members}")
    buckets: dict[str, list[DuplicateMember]] = {}
    size_by_hash: dict[str, int] = {}
    for qual, path, fn in _sized_functions(modules, parse_results, min_size):
        buckets.setdefault(fn.shape_hash, []).append(_member(qual, path, fn))
        size_by_hash[fn.shape_hash] = fn.size

    groups: list[DuplicateGroup] = []
    for shape_hash, members in buckets.items():
        if len(members) < min_members:
            continue
        ordered = tuple(sorted(members, key=_member_sort_key))
        size = size_by_hash[shape_hash]
        groups.append(
            DuplicateGroup(
                shape_hash=shape_hash,
                size=size,
                member_count=len(ordered),
                redundancy=size * (len(ordered) - 1),
                members=ordered,
                same_class=_same_class(ordered),
            )
        )
    groups.sort(key=lambda g: (-g.redundancy, -g.size, -g.member_count, g.shape_hash))
    return groups


def _jaccard(a: Counter[str], b: Counter[str]) -> float:
    """Multiset Jaccard: |a & b| / |a | b| over token counts.

    Symmetric and size-penalizing, unlike the overlap coefficient: with the tiny
    normalized-token vocabulary a small function's bag is a subset of almost any
    larger one, so overlap-coefficient would score containment 1.0; Jaccard
    instead drops as the sizes diverge, which is the behavior a near-clone
    threshold needs.
    """
    return _jaccard_of_totals(a, a.total(), b, b.total())


def _jaccard_of_totals(a: Counter[str], total_a: int, b: Counter[str], total_b: int) -> float:
    """`_jaccard` for bags whose totals are already known.

    The pass runs millions of these, and `a & b` and `a | b` each build a new
    Counter (#812). |a | b| is |a| + |b| - |a & b|, so only the overlap needs
    walking, over the smaller bag.
    """
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    get = large.get
    inter = 0
    for token, count in small.items():
        other = get(token)
        if other:
            inter += count if count < other else other
    union = total_a + total_b - inter
    return inter / union if union else 0.0


# A bag and its total, computed once per function rather than once per pair.
_Weighed = tuple[Counter[str], int]


def _out_of_reach(smaller: int, larger: int, floor: float) -> bool:
    """Whether the totals alone put a pair under `floor`.

    The overlap is at most the smaller bag and the union at least the larger.
    Divide, as the similarity itself does: `floor * larger` and `smaller / floor`
    round differently and lose pairs sitting exactly on a floor such as 0.28.
    """
    return bool(larger) and smaller / larger < floor


def _similarity_toward(floor: float, a: _Weighed, b: _Weighed) -> float:
    """`_jaccard_of_totals`, or 0.0 for a pair that cannot reach `floor`."""
    total_a, total_b = a[1], b[1]
    if _out_of_reach(min(total_a, total_b), max(total_a, total_b), floor):
        return 0.0
    return _jaccard_of_totals(a[0], total_a, b[0], total_b)


class _Candidate(NamedTuple):
    qual: str
    path: str
    fn: FunctionComplexity
    bag: Counter[str]
    # Every `(qual, path, fn)` of this shape, this one included. Empty means only itself.
    copies: tuple[tuple[str, str, FunctionComplexity], ...] = ()

    @property
    def functions(self) -> tuple[tuple[str, str, FunctionComplexity], ...]:
        return self.copies or ((self.qual, self.path, self.fn),)


class NearDuplicates(BaseModel):
    """The near-miss pass, with whether it got to the end."""

    model_config = ConfigDict(frozen=True)

    groups: tuple[DuplicateGroup, ...] = ()
    # True when the comparison budget ran out, so an absent clone proves nothing.
    truncated: bool = False


def compute_near_duplicates(
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    *,
    min_size: int = DEFAULT_MIN_SIZE,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    max_comparisons: int = DEFAULT_MAX_NEAR_COMPARISONS,
) -> NearDuplicates:
    """Type-3 (gapped) clone clusters via token-multiset overlap (issue #246).

    The exact `shape_hash` finds Type-1/2 clones but nothing gapped (one inserted
    statement moves the hash; §12g measured ~0% Type-3 recall). This pass
    compares the normalized-token *multiset* (`extract_token_bags`, the same
    folding `shape_hash` hashes as a sequence) with a graded `min_similarity`
    threshold, which a small edit barely perturbs. Returns `category="near_miss"`
    groups carrying a `similarity` (that of the two least alike members, which
    can be under the floor in a group linked by a chain).

    Functions with `size >= min_size` are candidates, one per `shape_hash`: a
    shape with exact copies is compared once, and a group that matches it lists
    every copy, so those functions can be in an exact cluster as well (#1244). A
    group needs two different shapes, and ranks by how many it has, not by how
    many copies. Because
    Jaccard `>= t` forces the two sizes within a factor `1/t`, candidates are
    sorted by size and each is compared only forward while the size stays in
    band - the cheap prefilter that avoids the O(n^2) blow-up the tiny token
    vocabulary would otherwise cause (no rare tokens to index on). A global
    `max_comparisons` budget bounds giant repos; exceeding it warns and sets
    `truncated`.
    """
    sized = list(_sized_functions(modules, parse_results, min_size))
    items = _near_miss_candidates(sized)
    components, edge_weight, truncated = _cluster_by_similarity(
        items, min_similarity, max_comparisons
    )
    grouped = [m for m in components.values() if len(m) >= DEFAULT_MIN_MEMBERS]
    weakest, cut_short = _weakest_pairs(items, grouped, edge_weight, max_comparisons)
    truncated = truncated or cut_short

    ranked = [
        (_near_miss_group(items, members_idx, similarity), len(members_idx))
        for members_idx, similarity in zip(grouped, weakest, strict=True)
    ]
    # Copies are the exact tier's redundancy, so they must not lift a group here.
    ranked.sort(key=lambda r: (-(r[0].similarity or 0.0), -r[0].size * (r[1] - 1), -r[0].size))
    return NearDuplicates(groups=tuple(g for g, _ in ranked), truncated=truncated)


def _near_miss_candidates(sized: list[tuple[str, str, FunctionComplexity]]) -> list[_Candidate]:
    """One function per shape, carrying its copies and token bag, sorted by size.

    Each file is re-parsed at most once.
    """
    by_shape: dict[str, list[tuple[str, str, FunctionComplexity]]] = {}
    for entry in sized:
        by_shape.setdefault(entry[2].shape_hash, []).append(entry)
    bags_by_path: dict[str, dict[int, Counter[str]]] = {}
    items: list[_Candidate] = []
    for copies in by_shape.values():
        qual, path, fn = copies[0]
        # Copies share their normalized tokens, so one bag stands for them all.
        bag = _read_cached(bags_by_path, path, extract_token_bags).get(fn.line)
        if bag:
            items.append(_Candidate(qual, path, fn, bag, tuple(copies)))
    items.sort(key=lambda it: it.fn.size)
    return items


def _weighed(items: list[_Candidate]) -> list[_Weighed]:
    return [(item.bag, item.bag.total()) for item in items]


class _Components:
    """Union-find over item indices, with path halving."""

    def __init__(self, count: int) -> None:
        self._parent = list(range(count))

    def find(self, x: int) -> int:
        parent = self._parent
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        self._parent[self.find(a)] = self.find(b)

    def members(self) -> dict[int, list[int]]:
        """Each root's member indices, in ascending index order."""
        components: dict[int, list[int]] = {}
        for idx in range(len(self._parent)):
            components.setdefault(self.find(idx), []).append(idx)
        return components


def _pairs_in_band(items: list[_Candidate], min_similarity: float) -> Iterator[tuple[int, int]]:
    """Each `(i, j)`, `i < j`, whose sizes are close enough to reach the floor.

    `items` is sorted by size ascending, so for each `i` the scan over `j` stops
    at the first size out of reach: no later `j` is in band.
    """
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _out_of_reach(items[i].fn.size, items[j].fn.size, min_similarity):
                break
            yield i, j


def _cluster_by_similarity(
    items: list[_Candidate], min_similarity: float, max_comparisons: int
) -> tuple[dict[int, list[int]], dict[frozenset[int], float], bool]:
    """Connected components of the pairs at or above `min_similarity`, each edge's weight,
    and whether the comparison budget ran out first (which also warns).
    """
    components = _Components(len(items))
    edge_weight: dict[frozenset[int], float] = {}
    budget = max_comparisons
    truncated = False
    weighed = _weighed(items)
    for i, j in _pairs_in_band(items, min_similarity):
        if budget <= 0:
            truncated = True
            break
        budget -= 1
        sim = _similarity_toward(min_similarity, weighed[i], weighed[j])
        if sim >= min_similarity:
            components.union(i, j)
            edge_weight[frozenset((i, j))] = sim
    if truncated:
        warnings.warn(
            f"near-miss: hit the {max_comparisons} token-comparison budget; results "
            "may be incomplete.",
            stacklevel=3,
        )
    return components.members(), edge_weight, truncated


def _weakest_pairs(
    items: list[_Candidate],
    groups: list[list[int]],
    edge_weight: dict[frozenset[int], float],
    max_comparisons: int,
) -> tuple[list[float], bool]:
    """The similarity of the two least alike members of each group, and whether
    the budget ran out first (which also warns).

    A group is linked by chains, so two members can be less alike than any link
    between them. The minimum over the links alone printed 0.87 over a pair at
    0.76, under the floor (#1913). Past the budget, a group's figure covers only
    the pairs reached and so may read high.
    """
    budget = max_comparisons
    weakest: list[float] = []
    cut_short = False
    for members in groups:
        linked = [
            edge_weight[key]
            for key in map(frozenset, combinations(members, 2))
            if key in edge_weight
        ]
        unlinked = (p for p in combinations(members, 2) if frozenset(p) not in edge_weight)
        compared = [_jaccard(items[i].bag, items[j].bag) for i, j in islice(unlinked, budget)]
        budget -= len(compared)
        cut_short = cut_short or next(unlinked, None) is not None
        weakest.append(min([*linked, *compared]))
    if cut_short:
        warnings.warn(
            f"near-miss: hit the {max_comparisons} token-comparison budget while "
            "scoring groups; a group's similarity may read high.",
            stacklevel=3,
        )
    return weakest, cut_short


def _near_miss_group(
    items: list[_Candidate], members_idx: list[int], similarity: float
) -> DuplicateGroup:
    # A near-miss group's members differ in size (unlike an exact cluster's
    # one shared size), so use the median as the representative for ranking.
    functions = [f for k in members_idx for f in items[k].functions]
    sizes = sorted(fn.size for _, _, fn in functions)
    rep_size = sizes[len(sizes) // 2]
    members = tuple(
        sorted(
            (_member(*f) for f in functions),
            key=_member_sort_key,
        )
    )
    return DuplicateGroup(
        shape_hash="",
        size=rep_size,
        member_count=len(members),
        redundancy=rep_size * (len(members) - 1),
        members=members,
        category="near_miss",
        similarity=similarity,
    )


def _same_class(members: tuple[DuplicateMember, ...]) -> bool:
    """True when every member is a method of one and the same class.

    Detected from the dotted `qualified_name`: a method's parent is everything
    before the last segment (`Foo.bar` -> `Foo`), so all members must share one
    `(module, parent)` and have a non-empty parent. Module-level functions (no
    dot) have no parent class and never count, so genuinely duplicated free
    functions in one module stay in the primary tier.
    """
    scopes = set()
    for m in members:
        if "." not in m.qualified_name:
            return False
        scopes.add((m.module, m.qualified_name.rsplit(".", 1)[0]))
    return len(scopes) == 1


def classify_variants(
    groups: list[DuplicateGroup], *, root: Path | None = None
) -> list[DuplicateGroup]:
    """Finalize each group's `category` / `variant_reason` from member source.

    Demotes likely-intentional clusters (issue #242) to the `"variant"` tier:
    `@overload` stubs, trivial `@property` shims, pure-boilerplate bodies, and
    same-class sibling methods. Reads each member file at most once; a member
    whose file cannot be read is treated as featureless (its signals abstain).
    For members under `root`, path signals use project-relative paths;
    member paths stay unchanged for source reads and returned results.
    """
    features_by_path: dict[str, dict[int, FunctionFeatures]] = {}

    def features_for(path: str) -> dict[int, FunctionFeatures]:
        return _read_cached(features_by_path, path, extract_function_features)

    classified: list[DuplicateGroup] = []
    for group in groups:
        feats = [features_for(m.path).get(m.line) for m in group.members]
        reason = _variant_reason(group, feats, root=root)
        classified.append(
            group.model_copy(
                update={
                    "variant_reason": reason,
                    "category": "variant" if reason is not None else "duplicate",
                    "exact": _is_exact(feats),
                }
            )
        )
    return classified


def demote_with_git(
    groups: list[DuplicateGroup], path: Path, modules: list[Module]
) -> list[DuplicateGroup]:
    """Use only the scanned files' co-change history. Outside git, keep the tiers as-is."""
    keep = frozenset(str(m.path.resolve()) for m in modules)
    cochange = git_cochange(path, keep_paths=keep)
    if cochange is None:
        return groups
    return demote_independent(groups, counts=cochange.counts, pair_support=cochange.pair_support)


def demote_independent(
    groups: list[DuplicateGroup],
    *,
    counts: dict[str, int],
    pair_support: dict[tuple[str, str], int],
    min_support: int = DEFAULT_COCHANGE_MIN_SUPPORT,
    min_confidence: float = DEFAULT_COCHANGE_MIN_CONFIDENCE,
    min_evidence: int = DEFAULT_COCHANGE_MIN_EVIDENCE,
) -> list[DuplicateGroup]:
    """Demote primary clusters whose copies never co-change to the variant tier (#242).

    The one non-ML signal that breaks the ~50% syntactic precision ceiling
    (RESEARCH_METRICS §12c): a duplicate cluster whose member modules co-change
    in git is real shared logic drifting together (refactor it); one whose
    files are actively maintained yet never move together is deliberately
    independent (per-backend implementations, symmetric methods) - demote it,
    reason `"independent"`.

    `counts` / `pair_support` come from `coupling.git_cochange` (per-file focused
    commit counts and per-file-pair co-change support, keyed by sorted resolved
    path); the dicts are passed raw rather than the `CoChangeData` type to keep
    this module free of a `coupling` import. Only re-checks clusters still in the
    primary tier; an already-demoted cluster keeps its reason. Uninformative cases abstain:
    a same-file cluster (co-change can't distinguish its members) and a cluster
    any of whose files is below `min_evidence` commits (too little history to
    call it independent rather than merely stable).
    """
    floor = _CoChangeFloor(
        min_support=min_support, min_confidence=min_confidence, min_evidence=min_evidence
    )
    return [
        _as_independent(group) if _is_independent(group, counts, pair_support, floor) else group
        for group in groups
    ]


class _CoChangeFloor(BaseModel):
    """The thresholds `demote_independent` applies to co-change history."""

    model_config = ConfigDict(frozen=True)

    min_support: int
    min_confidence: float
    min_evidence: int


def _as_independent(group: DuplicateGroup) -> DuplicateGroup:
    return group.model_copy(update={"category": "variant", "variant_reason": "independent"})


def _is_independent(
    group: DuplicateGroup,
    counts: dict[str, int],
    pair_support: dict[tuple[str, str], int],
    floor: _CoChangeFloor,
) -> bool:
    """Whether a primary cluster's copies are actively maintained yet never co-change.

    Abstains (False) for an already-demoted cluster, a same-file cluster, and a
    cluster any of whose files has fewer than `floor.min_evidence` commits.
    """
    if group.category != "duplicate":
        return False
    distinct = sorted({m.path for m in group.members})
    if len(distinct) < 2 or any(counts.get(p, 0) < floor.min_evidence for p in distinct):
        return False
    # `distinct` is sorted, so `combinations` yields (a, b) with a < b,
    # matching `pair_support`'s sorted keys. confidence = support / the rarer
    # file's commit count (same metric as `coupling`, inlined to avoid the
    # import cycle). One co-changing pair is enough to call the copies coupled.
    pair_floor = (floor.min_support, floor.min_confidence)
    return not _any_pair_co_changes(distinct, counts, pair_support, pair_floor)


def _any_pair_co_changes(
    distinct: list[str],
    counts: dict[str, int],
    pair_support: dict[tuple[str, str], int],
    floor: tuple[int, float],
) -> bool:
    """Whether any two of `distinct` (sorted) co-change at or above `floor`.

    `floor` is `(min_support, min_confidence)`.
    """
    min_support, min_confidence = floor
    return any(
        (support := pair_support.get((a, b), 0)) >= min_support
        and (denom := min(counts.get(a, 0), counts.get(b, 0))) > 0
        and support / denom >= min_confidence
        for a, b in combinations(distinct, 2)
    )


def _is_exact(feats: list[FunctionFeatures | None]) -> bool:
    """True when every member's body is byte-identical (a Type-1 clone).

    Requires every member to be readable and to share one non-empty
    `concrete_hash`. These are the highest-confidence duplicates: real
    copy-paste, not parameterized siblings that merely share a normalized shape.
    """
    if not feats or any(f is None for f in feats):
        return False
    hashes = {f.concrete_hash for f in feats if f is not None}
    return len(hashes) == 1 and "" not in hashes


# Path segments that mark a file as vendored / dependency-isolated: code copied
# in on purpose (pip's `_vendor`, `third_party`) or re-implemented to avoid an
# import (ansible `module_utils` ships to remote targets, so it must not import
# controller-side packages). A byte-identical body across two such files is
# deliberate isolation, not refactorable duplication (issue #247, class 1).
_VENDOR_SEGMENTS = frozenset(
    {"_vendor", "vendored", "third_party", "site-packages", "module_utils"}
)


def _is_vendored_path(path: str) -> bool:
    """True when any path segment marks the file as vendored / isolation code."""
    return any(seg in _VENDOR_SEGMENTS for seg in Path(path).parts)


def _has_decorator(feat: FunctionFeatures | None, suffix: str) -> bool:
    return feat is not None and any(d.rsplit(".", 1)[-1] == suffix for d in feat.decorators)


def _variant_reason(
    group: DuplicateGroup, feats: list[FunctionFeatures | None], *, root: Path | None = None
) -> str | None:
    """Which de-noise signal (if any) makes this cluster a likely-intentional variant.

    Precedence: overload -> property -> vendored -> test -> trivial -> same_class.
    The decorator and `is_trivial` signals read member source; `vendored` / `test`
    are path-based (issue #247) and so fire even when a member file is unreadable.
    Every signal requires *all* members to qualify: a cross-tier cluster (one test
    or vendored member sharing a body with real source) stays primary, since that
    is a genuine "your source duplicates isolated code" finding worth surfacing.
    The decorator/path checks require *every* member to carry the marker (an API
    surface is expanded uniformly, a copy-paste usually is not).
    """
    present = [f for f in feats if f is not None]
    for reason, holds in _VARIANT_SIGNALS:
        if holds(group, feats, present, root):
            return reason
    return None


def _all_overloads(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return bool(present) and all(_has_decorator(f, "overload") for f in feats)


def _all_trivial_properties(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return (
        bool(present)
        and all(_has_decorator(f, "property") for f in feats)
        and all(f.is_trivial for f in present)
    )


def _all_vendored(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return all(_is_vendored_path(project_relative_path(m.path, root)) for m in group.members)


def _all_in_tests(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return all(is_test_path(project_relative_path(m.path, root)) for m in group.members)


def _all_trivial(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return bool(present) and all(f.is_trivial for f in present)


def _is_same_class_group(
    group: DuplicateGroup,
    feats: list[FunctionFeatures | None],
    present: list[FunctionFeatures],
    root: Path | None = None,
) -> bool:
    return group.same_class


# Order is the precedence: overload -> property -> vendored -> test -> trivial -> same_class.
_VARIANT_SIGNALS = (
    ("overload", _all_overloads),
    ("property", _all_trivial_properties),
    ("vendored", _all_vendored),
    ("test", _all_in_tests),
    ("trivial", _all_trivial),
    ("same_class", _is_same_class_group),
)
