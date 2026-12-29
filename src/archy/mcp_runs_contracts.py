"""The contracts run and its verdict, shared by the check and brief tools.

archy:owns        contracts_verdict, run_contracts, with_forbid_not_run
archy:mirrored-by contracts_verdict -> archy.mcp_runs, archy.mcp_runs_brief,
                  archy.mcp_runs_check, run_contracts -> archy.mcp_runs,
                  archy.mcp_runs_brief, archy.mcp_runs_check,
                  with_forbid_not_run -> archy.mcp_runs_brief, archy.mcp_runs_check
"""

from __future__ import annotations

from pathlib import Path

import networkx as nx
from pydantic import InstanceOf

from archy.layers_models import LayerConfig
from archy.mcp_payloads import ContractsPayload


def run_contracts(
    path: Path,
    *,
    config_filename: Path | None,
    archy_config: Path | None = None,
    graph: InstanceOf[nx.DiGraph] | None = None,
) -> ContractsPayload:
    from archy.contracts import (
        ContractsConfigError,
        ContractsNotAvailable,
        ContractsSourceError,
        run_contracts,
    )

    try:
        result = run_contracts(
            path, config_filename=config_filename, archy_config=archy_config, graph=graph
        )
    except ContractsNotAvailable as exc:
        return ContractsPayload(available=False, error=str(exc))
    except ContractsSourceError as exc:
        raise ValueError(str(exc)) from exc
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
        source=result.source,
        derived_from_archy_yaml=result.derived_from_archy_yaml,
    )


def with_forbid_not_run(
    verdict: tuple[bool, str | None],
    config: LayerConfig | None,
    contracts: ContractsPayload | None,
) -> tuple[bool, str | None]:
    """`verdict`, unchecked when the config's `forbid` rules were not what ran (#1282).

    Shared by `archy_check` and `archy_brief`, and the CLI does the same.
    """
    checked, reason = verdict
    # A run that errored carries no source, so it gets no reason here.
    if config is None or contracts is None:
        return checked, reason
    skipped = config.forbid_not_run_reason(
        contracts_source=contracts.source, derived=contracts.derived_from_archy_yaml
    )
    if skipped is None:
        return checked, reason
    return False, f"{reason} {skipped}" if reason else skipped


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
