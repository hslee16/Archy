"""The check, cycles and score tool functions, and the work behind them.

archy:owns        archy_check, archy_cycles, archy_score, run_check, run_cycles,
                  run_score, run_score_comparison
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import networkx as nx

from archy.cycles import (
    CycleScan,
    scan_cycles,
    shortened,
)
from archy.depth_chain import find_depth_chain
from archy.diff_since import baseline_at_ref
from archy.forbid_handoff import Handoff, no_verdict, still_unverified
from archy.graph_assemble import zero_modules_reason
from archy.graph_discovery import unmatched_excludes
from archy.graph_models import internal_module_count
from archy.history import (
    _strict_record_skipped,
    commit_timestamp,
    git_metadata,
    record_warning,
    row_from_score,
    score_gate,
    seed_advice,
)
from archy.history import append as append_history
from archy.layers_check import (
    compute_coverage,
    count_excluded_type_checking,
    find_reach_violations,
    find_sdp_violations,
    find_violations,
)
from archy.layers_config import discover_config, load_config
from archy.layers_models import NO_RULES_REASON, LayerConfig, LayerCoverage, SdpViolation, Violation
from archy.mcp_params import (
    CompareTo,
    ConfigPath,
    Contracts,
    ContractsConfig,
    CycleFormat,
    CyclesInternalOnly,
    ExcludeTypeChecking,
    LastN,
    MinSize,
    ProjectPath,
    Record,
    ScoreInternalOnly,
    StrictScore,
    Tolerance,
    View,
)
from archy.mcp_payloads import (
    CheckErrorPayload,
    CheckPayload,
    ContractsPayload,
    ScoreGate,
    ScorePayload,
    TrendPage,
)
from archy.mcp_runs_contracts import contracts_verdict, run_contracts, with_forbid_not_run
from archy.mcp_runs_core import (
    _build_graph,
    _load_graph,
    _load_graph_pair,
    _load_scored,
    _validate_response_format,
    refuse_unused,
    score_components,
)
from archy.mcp_runs_history import run_trend
from archy.mcp_tools_common import _inside_project, _project_dir
from archy.scan_caveats import scan_caveats
from archy.scan_config import (
    graph_kwargs,
    resolve_exclude_type_checking,
    scan_kwargs,
)
from archy.score_compare import Surface, compare_to_ref
from archy.score_thresholds import TOLERANCE


def run_cycles(
    path: Path,
    *,
    min_size: int,
    internal_only: bool,
    exclude_type_checking: bool | None = None,
) -> CycleScan:
    """Cycles in `path`, always as one object (#1959).

    A bare list reached mcp 1.x clients as no content at all when it was empty,
    and changed shape whenever the scan had something to add.
    """
    if min_size < 1:
        raise ValueError(f"min_size must be >= 1; got {min_size}")
    graph = _load_graph(path, internal_only=internal_only)
    if internal_module_count(graph) == 0:
        # A bare `[]` here would read as "no cycles"; an agent cannot tell it from
        # a clean project, so refuse with the reason (#523).
        raise ValueError(zero_modules_reason(path, "checked", scan_caveats(graph).unreadable_dirs))
    exclude = resolve_exclude_type_checking(path, exclude_type_checking)
    return scan_cycles(graph, min_size=min_size, exclude_type_checking=exclude)


def run_check(
    path: Path,
    *,
    config_path: Path | None,
    contracts: bool = False,
    contracts_config_path: str | None = None,
) -> CheckPayload | CheckErrorPayload:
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
    config = load_config(config_path, scan_root=path)
    scan = scan_kwargs(config)
    graph = _build_graph(path, **scan)
    violations = find_violations(graph, config)
    reach_violations = find_reach_violations(graph, config)
    sdp_violations = _sdp_violations(graph, config)
    sdp_fails_gate = bool(sdp_violations) and config.sdp.mode == "error"
    coverage = compute_coverage(graph, config)
    # The presence floor gates `passed` here exactly as it gates the CLI's exit
    # code. Wiring it into one surface and not the other was the first cut, and
    # it left the AGENT-FACING surface reporting passed=true on the degenerate
    # single-module solution the check exists to catch: the case an agent in a
    # course-correction loop most needs to be told about.
    presence_fails = _below_presence_floor(config, coverage)
    result = CheckPayload(
        config_path=str(config_path),
        violations=tuple(violations),
        type_checking_violations_excluded=count_excluded_type_checking(graph, config),
        sdp_violations=tuple(sdp_violations),
        sdp_enabled=config.sdp.enabled,
        sdp_mode=config.sdp.mode,
        required_violations=tuple(reach_violations),
        passed=(
            not violations and not reach_violations and not sdp_fails_gate and not presence_fails
        ),
        coverage=coverage,
        presence_fails=presence_fails,
        min_layers_present=config.min_layers_present,
        namespace_gaps=scan_caveats(graph).namespace_gaps,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        unparsed_files=scan_caveats(graph).unparsed_files,
        unmatched_excludes=unmatched_excludes(
            path, ignored_dirs=scan["ignored_dirs"], extra_roots=scan["extra_roots"]
        ),
        transitive_checked=False,
        transitive_unverified_reason=_direct_check_reason(config, coverage, violations),
    )
    if contracts:
        contracts_file = _resolve_optional(path, contracts_config_path, "contracts_config_path")
        return _with_contracts(result, path, contracts_file, graph)
    return result


def _sdp_violations(graph: nx.DiGraph, config: LayerConfig) -> list[SdpViolation]:
    if not config.sdp.enabled:
        return []
    return find_sdp_violations(graph, tolerance=config.sdp.tolerance)


def _below_presence_floor(config: LayerConfig, coverage: LayerCoverage) -> bool:
    """Whether fewer layers have modules than `min_layers_present` asks for."""
    floor = config.min_layers_present
    return floor is not None and coverage.layers_present < floor


# How an MCP client asks `archy_check` for the transitive pass.
_CONTRACTS_FLAG = "archy_check(contracts=True)"


def _direct_check_reason(
    config: LayerConfig, coverage: LayerCoverage, violations: list[Violation]
) -> str | None:
    """Why this direct-edge check leaves the `forbid` rules unverified, if it does."""
    reason = config.no_rules_reason()
    if reason is not None:
        return f"{reason}."
    handoff = Handoff(subject="check", flag=_CONTRACTS_FLAG)
    unverified = handoff.unverified(config, coverage, violations)
    return unverified.sentence if unverified is not None else None


def run_score(
    path: Path,
    *,
    internal_only: bool,
    record: bool,
    strict: bool,
    strict_tolerance: float,
) -> ScorePayload:
    if not 0.0 <= strict_tolerance <= 1.0:
        raise ValueError(f"strict_tolerance must be in [0, 1]; got {strict_tolerance}")

    graph, score = _load_scored(path, internal_only=internal_only)
    if score.inputs.module_count == 0:
        _refuse_empty_score(path, graph, record=record, strict=strict)
    history_path = path / ".archy" / "history.jsonl"

    gate = (
        _score_gate(
            history_path,
            score.overall,
            strict_tolerance,
            internal_only=internal_only,
            record=record,
        )
        if strict
        else None
    )

    record_skipped = _strict_record_skipped(record, _gate_failed(gate))
    unrecorded = None
    if record and record_skipped is None:
        commit, branch = git_metadata(path)
        unrecorded = record_warning(path, commit)
        append_history(
            history_path,
            row_from_score(
                score,
                commit=commit,
                branch=branch,
                committed_at=commit_timestamp(path, commit),
                internal_only=internal_only,
            ),
        )

    return ScorePayload(
        overall=score.overall,
        components=score_components(score),
        inputs=score.inputs,
        gate=gate,
        record_warning=unrecorded,
        record_skipped=record_skipped,
        depth_chain=find_depth_chain(graph),
        namespace_gaps=scan_caveats(graph).namespace_gaps,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        unparsed_files=scan_caveats(graph).unparsed_files,
        unmatched_excludes=unmatched_excludes(path, **graph_kwargs(path)),
    )


def _gate_failed(gate: ScoreGate | None) -> bool:
    """A strict gate ran (it is `None` otherwise) and did not pass."""
    return gate is not None and not gate.passed


def run_score_comparison(
    path: Path, ref: str, *, gating: Mapping[str, bool] | None = None
) -> ScorePayload:
    """`archy_score(compare_to=ref)`: the current score with its `comparison`.

    `gating` names the arguments of a gating or recording call, each with whether
    the caller used it; any used one is refused, because a comparison only reports.
    """
    if used := [name for name, on in (gating or {}).items() if on]:
        raise ValueError(
            f"compare_to only reports a change, so it cannot be combined with {', '.join(used)}."
        )
    surface = Surface(
        load_pair=_load_graph_pair,
        scan=graph_kwargs,
        option="compare_to",
        load_baseline=baseline_at_ref,
    )
    compared = compare_to_ref(path, ref, surface)
    comparison = compared.comparison
    current = compared.current
    graph = compared.graph
    return ScorePayload(
        overall=current.score.overall,
        components=score_components(current.score),
        inputs=current.score.inputs,
        comparison=comparison,
        depth_chain=find_depth_chain(graph),
        namespace_gaps=scan_caveats(graph).namespace_gaps,
        unreadable_dirs=comparison.unreadable_dirs,
        unparsed_files=comparison.unparsed_files,
        unmatched_excludes=unmatched_excludes(path, **graph_kwargs(path)),
    )


def _refuse_empty_score(path: Path, graph: nx.DiGraph, *, record: bool, strict: bool) -> None:
    """A score over zero modules is neither recorded nor gated; reading it is allowed."""
    if record or strict:
        raise ValueError(
            f"{zero_modules_reason(path, 'scored', scan_caveats(graph).unreadable_dirs)}; "
            "refusing to "
            f"{'record' if record else 'gate against history'}"
        )


def _score_gate(
    history_path: Path, current: float, tolerance: float, *, internal_only: bool, record: bool
) -> ScoreGate:
    gate = score_gate(history_path, current, tolerance, internal_only=internal_only, record=record)
    # The CLI command is not something an MCP caller can run (#1963).
    gate["reason"] = gate["reason"].replace(
        seed_advice(history_path, internal_only=internal_only),
        f"Call `archy_score` with `record=true` (internal_only={str(internal_only).lower()}) "
        "to seed the baseline.",
    )
    return ScoreGate(**gate)


def _resolve_optional(root: Path, value: str | None, name: str) -> Path | None:
    """A caller's path argument inside the project, or None when not given."""
    return _inside_project(root, value, name) if value else None


def _gating_arguments(
    internal_only: bool, record: bool, strict: bool, strict_tolerance: float
) -> dict[str, bool]:
    """Which arguments of a gating or recording score call the caller moved."""
    return {
        "strict": strict,
        # A passed default cannot be told from an omitted one over MCP.
        "strict_tolerance": strict_tolerance != TOLERANCE,
        "record": record,
        "internal_only=False": not internal_only,
    }


def _history_view(
    root: Path, *, last_n: int, compare_to: str | None, gating: Mapping[str, bool]
) -> TrendPage:
    """`archy_score(view='history')`, which reads past runs and scores nothing."""
    if compare_to is not None:
        raise ValueError("compare_to needs view='current'; view='history' reads past runs.")
    refuse_unused(gating, needs="view='current'")
    return run_trend(root, last_n=last_n)


def _refuse_unread_tolerance(strict: bool, tolerance: float) -> None:
    # An out-of-range tolerance is left to `run_score`, which refuses it as such.
    if not strict and 0.0 <= tolerance <= 1.0:
        refuse_unused({"strict_tolerance": tolerance != TOLERANCE}, needs="strict=true")


def archy_score(
    path: ProjectPath,
    view: View = "current",
    internal_only: ScoreInternalOnly = True,
    record: Record = False,
    strict: StrictScore = False,
    strict_tolerance: Tolerance = TOLERANCE,
    last_n: LastN = 10,
    compare_to: CompareTo = None,
) -> ScorePayload | TrendPage:
    root = _project_dir(path)
    gating = _gating_arguments(internal_only, record, strict, strict_tolerance)
    if view == "history":
        return _history_view(root, last_n=last_n, compare_to=compare_to, gating=gating)
    if view != "current":
        raise ValueError(f"view must be 'current' or 'history'; got {view!r}")
    refuse_unused({"last_n": last_n != 10}, needs="view='history'")
    if compare_to is not None:
        return _short_chain(run_score_comparison(root, compare_to, gating=gating))
    _refuse_unread_tolerance(strict, strict_tolerance)
    return _short_chain(
        run_score(
            root,
            internal_only=internal_only,
            record=record,
            strict=strict,
            strict_tolerance=strict_tolerance,
        )
    )


def _short_chain(score: ScorePayload) -> ScorePayload:
    chain = score.depth_chain
    return score if chain is None else score.model_copy(update={"depth_chain": chain.shortened()})


def archy_cycles(
    path: ProjectPath,
    min_size: MinSize = 2,
    internal_only: CyclesInternalOnly = True,
    exclude_type_checking: ExcludeTypeChecking = None,
    response_format: CycleFormat = "summary",
) -> CycleScan:
    _validate_response_format(response_format)
    scan = run_cycles(
        _project_dir(path),
        min_size=min_size,
        internal_only=internal_only,
        exclude_type_checking=exclude_type_checking,
    )
    if response_format == "full":
        return scan
    return scan.model_copy(update={"cycles": tuple(map(shortened, scan.cycles))})


def _no_rules_contracts_reason(unverifiable_reason: str | None, payload: ContractsPayload) -> str:
    """Why no-rules check stays unverified, with any contracts failure appended."""
    reason = f"{NO_RULES_REASON}."
    if unverifiable_reason:
        reason += f" {unverifiable_reason}"
    elif payload.error:
        reason += f" {no_verdict(_CONTRACTS_FLAG, payload.error)}"
    return reason


def _direct_contracts_reason(
    result: CheckPayload,
    config: LayerConfig,
    payload: ContractsPayload,
    checked: bool,
    unverifiable_reason: str | None,
) -> str | None:
    """Why a check with rules stays unverified after the contracts attempt."""
    if unverifiable_reason:
        return unverifiable_reason
    if checked:
        return None
    if result.transitive_unverified_reason is not None:
        return still_unverified(config.forbid_declared(), _CONTRACTS_FLAG, payload.error)
    if payload.error is not None:
        return no_verdict(_CONTRACTS_FLAG, payload.error)
    return None


def _with_contracts(
    result: CheckPayload, root: Path, contracts_file: Path | None, graph: nx.DiGraph
) -> CheckPayload:
    """`result` with the transitive contracts run, and what that run could settle."""
    # `run_check` already judged whether the config it scanned declares any
    # rule, so that answer is taken from its result, not from a second read.
    # Which `forbid` rules exist is not in the payload, so that is read again
    # below, as the derived contracts run does.
    no_rules = result.transitive_unverified_reason == f"{NO_RULES_REASON}."
    payload = run_contracts(
        root, config_filename=contracts_file, archy_config=Path(result.config_path), graph=graph
    )
    # Only a verdict counts as "checked". Requesting contracts and having
    # import-linter turn out to be missing leaves the rules exactly as
    # unverified as not asking, so reporting transitive_checked=True
    # there would reintroduce the bug this field exists to close (#343).
    # A contract that could not have failed is not a verdict either, so
    # it leaves the rules as unverified as a missing import-linter does
    # (#457). Same rule as the CLI's `_transitive_checked`, so the two
    # surfaces cannot disagree about whether a run was checked.
    checked, unverifiable_reason = contracts_verdict(payload)
    config = load_config(Path(result.config_path), scan_root=root)
    # A stale reason is worse than none. `run_check` computed its reason
    # before contracts were attempted, so it names contracts=True -- and
    # replaying that at a caller who just passed contracts=True and
    # watched it fail sends them round a loop they have been through.
    # After the zero-rule case, a reason from `run_check` signals that
    # there was a forbid rule to verify, so it gates the no-verdict branch.
    if no_rules:
        # Contracts cannot supply a missing rule in the layer config.
        reason = _no_rules_contracts_reason(unverifiable_reason, payload)
    else:
        # Unlike the no-verdict case this does not depend on there
        # having been a reason already: contracts ran and answered
        # nothing, which is worth saying however well-governed the
        # direct edges are.
        reason = _direct_contracts_reason(result, config, payload, checked, unverifiable_reason)
    checked, reason = with_forbid_not_run((checked, reason), config, payload)
    return result.model_copy(
        update={
            "contracts": payload,
            "transitive_checked": checked,
            "transitive_unverified_reason": reason,
        }
    )


def archy_check(
    path: ProjectPath,
    config_path: ConfigPath = None,
    contracts: Contracts = False,
    contracts_config_path: ContractsConfig = None,
) -> CheckPayload | CheckErrorPayload:
    root = _project_dir(path)
    # An empty string was always read as no path.
    unread = None if contracts else contracts_config_path or None
    refuse_unused({"contracts_config_path": unread is not None}, needs="contracts=true")
    config_file = _resolve_optional(root, config_path, "config_path")
    return run_check(
        root,
        config_path=config_file,
        contracts=contracts,
        contracts_config_path=contracts_config_path,
    )
