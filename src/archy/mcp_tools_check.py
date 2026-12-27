"""MCP tool registrations for score, cycles, check, snapshot, diff, simulate and brief.

archy:owns        register_archy_brief, register_archy_check, register_archy_cycles,
                  register_archy_diff, register_archy_score, register_archy_simulate,
                  register_archy_snapshot
"""

from __future__ import annotations

from pathlib import Path

from archy.cycles import Cycle, CycleScan
from archy.diff import (
    DiffReport,
)
from archy.layers import load_config
from archy.layers_models import NO_RULES_REASON
from archy.mcp_compat import Server
from archy.mcp_payloads import (
    BriefPayload,
    CheckErrorPayload,
    CheckPayload,
    DiffErrorPayload,
    ScorePayload,
    SnapshotPayload,
    TrendRow,
)
from archy.mcp_runs_brief import run_brief
from archy.mcp_runs_check import run_check, run_cycles, run_score, run_score_comparison
from archy.mcp_runs_contracts import contracts_verdict, run_contracts, with_forbid_not_run
from archy.mcp_runs_diff import apply_strict_smells, run_diff, run_simulate, run_snapshot, run_trend
from archy.mcp_tool_descriptions import (
    ARCHY_BRIEF_DESCRIPTION,
    ARCHY_CHECK_DESCRIPTION,
    ARCHY_CYCLES_DESCRIPTION,
    ARCHY_DIFF_DESCRIPTION,
    ARCHY_SCORE_DESCRIPTION,
    ARCHY_SIMULATE_DESCRIPTION,
    ARCHY_SNAPSHOT_DESCRIPTION,
)
from archy.mcp_tools_common import (
    _READ_ONLY_ANNOTATIONS,
    _SNAPSHOT_ANNOTATIONS,
    _inside_project,
    _project_dir,
)
from archy.score_compare import TOLERANCE
from archy.simulate import EdgeSpec, SimulateReport


def _resolve_optional(root: Path, value: str | None, name: str) -> Path | None:
    """A caller's path argument inside the project, or None when not given."""
    return _inside_project(root, value, name) if value else None


def register_archy_score(server: Server) -> None:
    @server.tool(
        name="archy_score",
        title="Score project structure",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_SCORE_DESCRIPTION,
    )
    def archy_score(
        path: str,
        view: str = "current",
        internal_only: bool = True,
        record: bool = False,
        strict: bool = False,
        strict_tolerance: float = TOLERANCE,
        last_n: int = 10,
        compare_to: str | None = None,
    ) -> ScorePayload | list[TrendRow]:
        root = _project_dir(path)
        if view == "history" and compare_to is not None:
            raise ValueError("compare_to needs view='current'; view='history' reads past runs.")
        if view == "history":
            return run_trend(root, last_n=last_n)
        if view != "current":
            raise ValueError(f"view must be 'current' or 'history'; got {view!r}")
        if compare_to is not None:
            gating = {
                "strict": strict,
                # A passed default cannot be told from an omitted one over MCP.
                "strict_tolerance": strict_tolerance != TOLERANCE,
                "record": record,
                "internal_only=False": not internal_only,
            }
            return run_score_comparison(root, compare_to, gating=gating)
        return run_score(
            root,
            internal_only=internal_only,
            record=record,
            strict=strict,
            strict_tolerance=strict_tolerance,
        )


def register_archy_cycles(server: Server) -> None:
    @server.tool(
        name="archy_cycles",
        title="Find import cycles",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_CYCLES_DESCRIPTION,
    )
    def archy_cycles(
        path: str,
        min_size: int = 2,
        internal_only: bool = True,
        exclude_type_checking: bool | None = None,
    ) -> list[Cycle] | CycleScan:
        return run_cycles(
            _project_dir(path),
            min_size=min_size,
            internal_only=internal_only,
            exclude_type_checking=exclude_type_checking,
        )


def _with_contracts(
    result: CheckPayload, root: Path, contracts_file: Path | None, *, scan_root: Path | None
) -> CheckPayload:
    """`result` with the transitive contracts run, and what that run could settle.

    `scan_root` is the directory `run_check` checked the config's `roots:` against:
    the project for an explicit config, None for a discovered one (#1587).
    """
    # `run_check` already judged whether the config it scanned declares any
    # rule, so that answer is taken from its result, not from a second read.
    # Which `forbid` rules exist is not in the payload, so that is read again
    # below, as the derived contracts run does.
    no_rules = result.transitive_unverified_reason == f"{NO_RULES_REASON}."
    payload = run_contracts(
        root, config_filename=contracts_file, archy_config=Path(result.config_path)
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
    # A stale reason is worse than none. `run_check` computed its reason
    # before contracts were attempted, so it names contracts=True -- and
    # replaying that at a caller who just passed contracts=True and
    # watched it fail sends them round a loop they have been through.
    # After the zero-rule case, a reason from `run_check` signals that
    # there was a forbid rule to verify, so it gates the no-verdict branch.
    if no_rules:
        # Contracts cannot supply a missing rule in the layer config.
        reason = f"{NO_RULES_REASON}."
        if unverifiable_reason:
            reason += f" {unverifiable_reason}"
        elif payload.error:
            reason += f" `contracts=True` produced no transitive verdict ({payload.error})."
    elif unverifiable_reason:
        # Unlike the no-verdict case this does not depend on there
        # having been a reason already: contracts ran and answered
        # nothing, which is worth saying however well-governed the
        # direct edges are.
        reason = unverifiable_reason
    elif checked or result.transitive_unverified_reason is None:
        reason = None
    else:
        reason = (
            "the `forbid` rules are still unverified: archy_check(contracts=True) "
            f"produced no transitive verdict ({payload.error})."
        )
    checked, reason = with_forbid_not_run(
        (checked, reason), load_config(Path(result.config_path), scan_root=scan_root), payload
    )
    return result.model_copy(
        update={
            "contracts": payload,
            "transitive_checked": checked,
            "transitive_unverified_reason": reason,
        }
    )


def register_archy_check(server: Server) -> None:
    @server.tool(
        name="archy_check",
        title="Check layer boundaries",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_CHECK_DESCRIPTION,
    )
    def archy_check(
        path: str,
        config_path: str | None = None,
        contracts: bool = False,
        contracts_config_path: str | None = None,
    ) -> CheckPayload | CheckErrorPayload:
        root = _project_dir(path)
        config_file = _resolve_optional(root, config_path, "config_path")
        result = run_check(root, config_path=config_file)
        if contracts and isinstance(result, CheckPayload):
            contracts_file = _resolve_optional(root, contracts_config_path, "contracts_config_path")
            scan_root = None if config_file is None else root
            result = _with_contracts(result, root, contracts_file, scan_root=scan_root)
        return result


def register_archy_snapshot(server: Server) -> None:
    @server.tool(
        name="archy_snapshot",
        title="Snapshot baseline",
        annotations=_SNAPSHOT_ANNOTATIONS,
        description=ARCHY_SNAPSHOT_DESCRIPTION,
    )
    def archy_snapshot(path: str) -> SnapshotPayload:
        return run_snapshot(_project_dir(path))


def register_archy_diff(server: Server) -> None:
    @server.tool(
        name="archy_diff",
        title="Diff against baseline",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_DIFF_DESCRIPTION,
    )
    def archy_diff(
        path: str,
        baseline: str | None = None,
        strict: bool = False,
        since: str | None = None,
        strict_smells: bool = False,
    ) -> DiffReport | DiffErrorPayload:
        root = _project_dir(path)
        if baseline is not None:
            _inside_project(root, baseline, "baseline")
        report = run_diff(root, baseline=baseline, strict=strict, since=since)
        return apply_strict_smells(report, strict=strict) if strict_smells else report


def register_archy_simulate(server: Server) -> None:
    @server.tool(
        name="archy_simulate",
        title="Simulate import-edge change or module move",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_SIMULATE_DESCRIPTION,
    )
    def archy_simulate(
        path: str,
        add: list[EdgeSpec] | None = None,
        remove: list[EdgeSpec] | None = None,
        move: list[EdgeSpec] | None = None,
    ) -> SimulateReport:
        return run_simulate(_project_dir(path), add=add or [], remove=remove or [], move=move)


def register_archy_brief(server: Server) -> None:
    @server.tool(
        name="archy_brief",
        title="One bounded briefing before touching an unfamiliar repository",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_BRIEF_DESCRIPTION,
    )
    def archy_brief(
        path: str,
        top_n: int = 8,
        contracts: bool = False,
        include_tests: bool = False,
    ) -> BriefPayload:
        return run_brief(
            _project_dir(path), top_n=top_n, with_contracts=contracts, include_tests=include_tests
        )
