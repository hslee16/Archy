"""The contracts run and its verdict, shared by the check and brief tools.

archy:owns        contracts_verdict, run_contracts
archy:mirrored-by contracts_verdict -> archy.mcp_runs, archy.mcp_runs_brief,
                  archy.mcp_tools_check, run_contracts -> archy.mcp_runs,
                  archy.mcp_runs_brief, archy.mcp_tools_check
"""

from __future__ import annotations

from pathlib import Path

from archy.mcp_payloads import ContractsPayload


def run_contracts(
    path: Path, *, config_filename: Path | None, archy_config: Path | None = None
) -> ContractsPayload:
    from archy.contracts import (
        ContractsConfigError,
        ContractsNotAvailable,
        run_contracts,
    )

    try:
        result = run_contracts(path, config_filename=config_filename, archy_config=archy_config)
    except ContractsNotAvailable as exc:
        return ContractsPayload(available=False, error=str(exc))
    except ContractsConfigError as exc:
        return ContractsPayload(available=True, error=str(exc))

    return ContractsPayload(
        available=True,
        all_kept=result.all_kept,
        verified=result.verified,
        unverifiable=result.unverifiable,
        unverified_reason=result.unverified_reason,
        kept=result.kept,
        broken=result.broken,
        module_count=result.module_count,
        import_count=result.import_count,
        contracts=result.contracts,
        unscanned_dirs=result.unscanned_dirs,
    )


def contracts_verdict(contracts: ContractsPayload) -> tuple[bool, str | None]:
    """`(checked, unverifiable_reason)` for a contracts run, shared by every caller.

    Only a verdict counts as "checked": a missing import-linter leaves the rules
    as unverified as not asking (#343), and so does a contract that could not
    have failed (#457), and so does a config that defines no contract (#775).
    The reason is set exactly when some contract could not have failed or none
    was defined, whatever the direct edges govern. Shared by `archy_check` and
    `archy_brief` so the two cannot disagree about either (same rule as the
    CLI's `_transitive_checked`).
    """
    unverifiable = contracts.unverifiable or 0
    checked = (
        contracts.available
        and contracts.error is None
        and unverifiable == 0
        and contracts.unverified_reason is None
    )
    if contracts.unverified_reason is not None:
        # Zero contracts (#775): the run evaluated nothing, so it is no verdict.
        return checked, f"{contracts.unverified_reason}."
    reason = (
        f"{unverifiable} contract(s) could not have failed: their module patterns "
        "matched nothing, so the rule holds whatever the code does. Fix the "
        "patterns or drop the rule; the `contracts` field names the expressions "
        "that matched no module."
        if unverifiable
        else None
    )
    return checked, reason
