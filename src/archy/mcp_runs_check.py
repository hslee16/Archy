"""The work behind the check, contracts and cycles tools.

archy:owns        run_check, run_cycles
archy:mirrored-by run_cycles -> archy.mcp_runs, archy.mcp_tools_check
"""

from __future__ import annotations

from pathlib import (
    Path,
)

from archy.cycles import (
    Cycle,
    CycleScan,
    scan_cycles,
)
from archy.graph import (
    internal_module_count,
    zero_modules_reason,
)
from archy.layers import (
    SdpViolation,
    compute_coverage,
    contracts_unverified,
    discover_config,
    find_reach_violations,
    find_sdp_violations,
    find_violations,
    load_config,
)
from archy.mcp_payloads import (
    CheckErrorPayload,
    CheckPayload,
)
from archy.mcp_runs_core import (
    _build_graph,
    _load_graph,
)
from archy.scan_config import (
    resolve_exclude_type_checking,
    scan_kwargs,
)


def run_cycles(
    path: Path,
    *,
    min_size: int,
    internal_only: bool,
    exclude_type_checking: bool | None = None,
) -> list[Cycle] | CycleScan:
    """Cycles in `path`: a bare list, or a `CycleScan` when TYPE_CHECKING exclusion is on.

    The list shape is what every caller saw before #520, so it stays the default.
    Exclusion returns the object because an exclusion that empties the list
    would otherwise leave no trace of itself.
    """
    if min_size < 1:
        raise ValueError(f"min_size must be >= 1; got {min_size}")
    graph = _load_graph(path, internal_only=internal_only)
    if internal_module_count(graph) == 0:
        # A bare `[]` here would read as "no cycles"; an agent cannot tell it from
        # a clean project, so refuse with the reason (#523).
        raise ValueError(
            zero_modules_reason(path, "checked", graph.graph.get("unreadable_dirs", ()))
        )
    exclude = resolve_exclude_type_checking(path, exclude_type_checking)
    scan = scan_cycles(graph, min_size=min_size, exclude_type_checking=exclude)
    return scan if exclude or scan.has_scan_notes else list(scan.cycles)


def run_check(path: Path, *, config_path: Path | None) -> CheckPayload | CheckErrorPayload:
    if config_path is None:
        discovered = discover_config(path)
        if discovered is None:
            # Tier-3 recoverable precondition: no config to check against. In-band
            # (isError:false) so the agent can branch and create/point at a config,
            # not a raise. A *malformed* config below still raises (tier 2).
            return CheckErrorPayload(
                error=f"no archy.yaml found near {path}; pass config_path or create one."
            )
        config_path = discovered
    config = load_config(config_path)
    graph = _build_graph(path, **scan_kwargs(config))
    violations = find_violations(graph, config)
    reach_violations = find_reach_violations(graph, config)
    sdp_violations: list[SdpViolation] = []
    if config.sdp.enabled:
        sdp_violations = find_sdp_violations(graph, tolerance=config.sdp.tolerance)
    sdp_fails_gate = bool(sdp_violations) and config.sdp.mode == "error"
    coverage = compute_coverage(graph, config)
    # The presence floor gates `passed` here exactly as it gates the CLI's exit
    # code. Wiring it into one surface and not the other was the first cut, and
    # it left the AGENT-FACING surface reporting passed=true on the degenerate
    # single-module solution the check exists to catch: the case an agent in a
    # course-correction loop most needs to be told about.
    presence_fails = (
        config.min_layers_present is not None
        and coverage.layers_present < config.min_layers_present
    )
    unverified = contracts_unverified(config, coverage, violations)
    return CheckPayload(
        config_path=str(config_path),
        violations=tuple(violations),
        sdp_violations=tuple(sdp_violations),
        sdp_mode=config.sdp.mode,
        required_violations=tuple(reach_violations),
        passed=(
            not violations and not reach_violations and not sdp_fails_gate and not presence_fails
        ),
        coverage=coverage,
        presence_fails=presence_fails,
        min_layers_present=config.min_layers_present,
        namespace_gaps=tuple(graph.graph.get("namespace_gaps", ())),
        unreadable_dirs=tuple(graph.graph.get("unreadable_dirs", ())),
        unparsed_files=tuple(graph.graph.get("unparsed_files", ())),
        transitive_checked=False,
        transitive_unverified_reason=(
            (
                f"{config.forbid_declared()}, but this check "
                "governs too little of the graph to verify them; it sees DIRECT edges only. "
                "Call archy_check(contracts=True) to evaluate them transitively via "
                "import-linter, which sees paths a direct-edge check cannot."
            )
            if unverified
            else None
        ),
    )
