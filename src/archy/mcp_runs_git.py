"""The duplicates and what-to-refactor-next tool functions and the work behind them.

archy:owns        archy_duplicates, archy_what_to_refactor_next, run_duplicates,
                  run_function_hotspots, run_what_to_refactor_next
"""

from __future__ import annotations

from pathlib import Path

from archy.duplicates import (
    DEFAULT_MIN_SIZE,
    DuplicateGroup,
    NearDuplicates,
    classify_variants,
    compute_duplicates,
    compute_near_duplicates,
    demote_with_git,
    with_truncation,
)
from archy.gitlog import (
    is_shallow_history,
    resolve_repo_root,
    since_window_empty,
)
from archy.graph_assemble import unparsed_files
from archy.graph_discovery import discover_with_unreadable
from archy.hotspots import compute_function_hotspots
from archy.mcp_params import (
    CloneCoChange,
    FunctionFile,
    Lens,
    Members,
    MinNodes,
    MinRisk,
    NearMiss,
    ProjectPath,
    RefactorSince,
    ResponseFormat,
    TopN,
)
from archy.mcp_payloads import (
    DuplicateGroupSummary,
    DuplicatesPayload,
    RefactorPriorityEntry,
    WhatToRefactorPayload,
)
from archy.mcp_runs_core import (
    _load_graph,
    _module_files,
    _parse_project,
    _validate_refactor_lens,
    _validate_response_format,
    refuse_unused,
)
from archy.mcp_tools_common import _project_dir
from archy.refactor import DEFAULT_MIN_RISK, compute_refactor_priorities
from archy.refactor_lens import (
    RefactorNoteInputs,
    git_reason_for,
    refactor_churn,
    refactor_note,
    rows_for_lens,
    skipped_git_phrase,
    validate_since,
)
from archy.refactor_notes import (
    EMPTY_SCAN_NOTE,
    function_hotspots_note,
    function_hotspots_since_refusal,
    with_shallow_note,
)
from archy.scan_caveats import scan_caveats
from archy.scan_config import (
    graph_kwargs,
    resolve_max_modules,
)


def _summarize_duplicate_group(group: DuplicateGroup) -> DuplicateGroupSummary:
    first = group.members[0]
    return DuplicateGroupSummary(
        shape_hash=group.shape_hash,
        size=group.size,
        member_count=group.member_count,
        redundancy=group.redundancy,
        category=group.category,
        variant_reason=group.variant_reason,
        exact=group.exact,
        similarity=group.similarity,
        sample=f"{first.module}:{first.line} {first.qualified_name}",
    )


def run_duplicates(
    path: Path,
    *,
    response_format: str,
    min_nodes: int,
    top_n: int,
    members: int,
    co_change: bool = True,
    near_miss: bool = False,
) -> DuplicatesPayload:
    """Two-tier duplicate clusters for archy_duplicates.

    Reads per-function rows via the function-grained warm path (`parse_map`),
    classifies clusters into the primary/variant tiers, and shapes each tier by
    `response_format` (a per-cluster summary vs the full member lists). When
    `co_change` and git history is available, demotes primary clusters whose
    copies never co-change (issue #242); best-effort (no git -> unchanged). When
    `near_miss`, adds a lower-confidence Type-3 tier via token overlap (#246).
    """
    _validate_duplicates_args(response_format, min_nodes, top_n, members)
    modules, results = _parse_project(
        path, max_modules=resolve_max_modules(path), **graph_kwargs(path)
    )
    rows = classify_variants(
        compute_duplicates(modules, results, min_size=min_nodes, min_members=members),
        root=path,
    )
    if co_change:
        rows = demote_with_git(rows, path, modules)
    found = (
        compute_near_duplicates(modules, results, min_size=min_nodes)
        if near_miss
        else NearDuplicates()
    )
    near = list(found.groups)
    dups = [g for g in rows if g.category == "duplicate"]
    variants = [g for g in rows if g.category == "variant"]

    return DuplicatesPayload(
        min_nodes=min_nodes,
        modules_scanned=len(modules),
        unparsed_files=unparsed_files(modules, results, path.resolve()),
        unreadable_dirs=discover_with_unreadable(path, **graph_kwargs(path))[1],
        total=len(dups),
        exact_total=sum(1 for g in dups if g.exact),
        variant_total=len(variants),
        near_total=len(near),
        shown=min(top_n, len(dups)),
        duplicated_functions=sum(g.member_count for g in dups),
        duplicates=_shape_tier(dups, top_n, response_format),
        variants=_shape_tier(variants, top_n, response_format),
        near_miss=_shape_tier(near, top_n, response_format),
        near_truncated=found.truncated,
        note=with_truncation(
            _duplicates_note(len(dups), len(variants), min_nodes, modules_scanned=len(modules)),
            found.truncated,
        ),
    )


def _shape_tier(groups: list[DuplicateGroup], top_n: int, response_format: str) -> tuple:
    """A tier's top clusters: full member lists, or one summary per cluster."""
    top = groups[:top_n]
    if response_format == "full":
        return tuple(top)
    return tuple(_summarize_duplicate_group(g) for g in top)


def _validate_duplicates_args(
    response_format: str, min_nodes: int, top_n: int, members: int
) -> None:
    _validate_response_format(response_format)
    if min_nodes < 1:
        raise ValueError(f"min_nodes must be >= 1; got {min_nodes}")
    if top_n < 1:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    if members < 2:
        raise ValueError(f"members must be >= 2; got {members}")


def _duplicates_note(
    dup_count: int, variant_count: int, min_nodes: int, *, modules_scanned: int
) -> str | None:
    if modules_scanned == 0:
        return EMPTY_SCAN_NOTE
    if dup_count:
        return None
    note = (
        f"No likely-duplicate function bodies of >= {min_nodes} normalized "
        "nodes found; lower min_nodes to widen the search."
    )
    if variant_count:
        note += (
            f" ({variant_count} likely-intentional variant(s) were found but demoted: "
            "same-class / boilerplate / test / vendored / independent.)"
        )
    return note


def _validate_refactor_bounds(lens: str, top_n: int, min_risk: float) -> None:
    _validate_refactor_lens(lens)
    if top_n <= 0:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    if not 0.0 <= min_risk <= 1.0:
        raise ValueError(f"min_risk must be in [0, 1]; got {min_risk}")


def run_function_hotspots(
    path: Path, function_file: str, *, top_n: int, since: str | None, min_risk: float
) -> WhatToRefactorPayload:
    """The per-function ranking of one file (#902), in the what-to-refactor-next payload."""
    if top_n <= 0:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    if since is not None:
        raise ValueError(function_hotspots_since_refusal("since"))
    rows = compute_function_hotspots(path, function_file)
    return WhatToRefactorPayload(
        since=None,
        min_risk=min_risk,
        git_available=True,
        total=len(rows),
        shown=min(top_n, len(rows)),
        priorities=(),
        note=function_hotspots_note(function_file, len(rows)),
        function_file=function_file,
        functions=tuple(rows[:top_n]),
    )


def _window_is_empty(path: Path, since: str | None, git_available: bool | None) -> bool:
    """Whether git ran and the `since` window held no commits at all."""
    if not (since and git_available):
        return False
    repo = resolve_repo_root(path)
    return repo is not None and since_window_empty(repo, since)


def run_what_to_refactor_next(
    path: Path,
    *,
    lens: str = "fused",
    top_n: int,
    since: str | None,
    min_risk: float,
) -> WhatToRefactorPayload:
    _validate_refactor_bounds(lens, top_n, min_risk)
    validate_since(path, since)

    graph = _load_graph(path, internal_only=True)
    churn, no_commits = refactor_churn(path, lens, since)
    git_available = None if lens == "structural" else churn is not None

    empty_window = _window_is_empty(path, since, git_available)
    rows = rows_for_lens(
        compute_refactor_priorities(
            graph, churn=churn, min_risk=min_risk, churn_window_empty=empty_window
        ),
        lens,
    )
    shown = rows[:top_n]
    entries = tuple(
        RefactorPriorityEntry(
            module=r.module,
            path=r.path,
            lenses=r.lenses,
            priority=r.priority,
            cc_sum=None if lens == "structural" else r.cc_sum,
            churn=None if lens == "structural" else r.churn,
            hotspot_score=None if lens == "structural" else r.hotspot_score,
            edit_risk=r.edit_risk,
            propagation_cost=r.propagation_cost,
            instability=r.instability,
            fan_in=r.fan_in,
            rationale=r.rationale,
        )
        for r in shown
    )

    shallow = bool(git_available) and is_shallow_history(path)
    note = with_shallow_note(
        refactor_note(
            RefactorNoteInputs(
                lens=lens,
                has_rows=bool(rows),
                modules_scanned=graph.number_of_nodes(),
                git_available=git_available,
                min_risk=min_risk,
                missing_git=skipped_git_phrase(path, git_available, no_commits),
                git_reason=git_reason_for(path, git_available),
                no_commits=no_commits,
                empty_window_since=since if empty_window else None,
                # This caller passed the argument `since`, not a flag (#1804).
                since_option="since",
            )
        ),
        shallow,
    )

    return WhatToRefactorPayload(
        since=since,
        min_risk=min_risk,
        git_available=git_available,
        modules_scanned=graph.number_of_nodes(),
        unparsed_files=scan_caveats(graph).unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        total=len(rows),
        shown=len(entries),
        priorities=entries,
        note=note,
        shallow_history=shallow,
    )


def archy_what_to_refactor_next(
    path: ProjectPath,
    lens: Lens = "fused",
    top_n: TopN = 10,
    since: RefactorSince = None,
    min_risk: MinRisk = DEFAULT_MIN_RISK,
    function_file: FunctionFile = None,
) -> WhatToRefactorPayload:
    if function_file is not None:
        moved = {"lens": lens != "fused", "min_risk": min_risk != DEFAULT_MIN_RISK}
        refuse_unused(moved, needs="the module ranking, so leave function_file out")
        root = _project_dir(path)
        return run_function_hotspots(
            root,
            _module_files(root, [function_file])[0],
            top_n=top_n,
            since=since,
            min_risk=min_risk,
        )
    return run_what_to_refactor_next(
        _project_dir(path), lens=lens, top_n=top_n, since=since, min_risk=min_risk
    )


def archy_duplicates(
    path: ProjectPath,
    response_format: ResponseFormat = "summary",
    min_nodes: MinNodes = DEFAULT_MIN_SIZE,
    top_n: TopN = 20,
    members: Members = 2,
    co_change: CloneCoChange = True,
    near_miss: NearMiss = False,
) -> DuplicatesPayload:
    return run_duplicates(
        _project_dir(path),
        response_format=response_format,
        min_nodes=min_nodes,
        top_n=top_n,
        members=members,
        co_change=co_change,
        near_miss=near_miss,
    )
