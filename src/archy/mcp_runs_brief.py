"""The brief and conventions tool functions and the work behind them.

archy:owns        archy_brief, archy_conventions, archy_module_view, run_brief,
                  run_conventions, run_module_view
"""

from __future__ import annotations

from pathlib import (
    Path,
)

from archy.conventions import (
    compute_conventions,
    compute_module_view,
)
from archy.conventions_models import (
    ModuleView,
    RankedConventions,
    ranked,
)
from archy.forbid_handoff import Handoff, no_verdict
from archy.graph_models import DEFAULT_MAX_MODULES, LayerConfigError
from archy.layers_check import compute_coverage
from archy.layers_config import discover_config, load_config
from archy.layers_models import LayerConfig, LayerCoverage
from archy.mcp_params import Contracts, IncludeTests, MinFamily, Module, ProjectPath, TopN
from archy.mcp_payloads import (
    BriefPayload,
    ContractsPayload,
)
from archy.mcp_runs_contracts import contracts_verdict, run_contracts, with_forbid_not_run
from archy.mcp_runs_core import (
    _build_graph,
)
from archy.mcp_tools_common import _project_dir
from archy.scan_config import (
    graph_kwargs,
    resolve_max_modules,
    scan_kwargs,
)


def run_conventions(
    path: Path, *, min_family: int, include_tests: bool, top_n: int = 12
) -> RankedConventions:
    if min_family < 2:
        raise ValueError(f"min_family must be >= 2; got {min_family}")
    if top_n < 1:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    report = compute_conventions(
        path,
        **graph_kwargs(path),
        max_modules=resolve_max_modules(path),
        min_family=min_family,
        include_tests=include_tests,
    )
    # Every literal name: only the summaries cap them (#614).
    return ranked(report, top_n=top_n, names=None)


def run_module_view(path: Path, module: str, *, include_tests: bool) -> ModuleView:
    """A lookup, not a ranking: every list complete, so absence is an answer.

    Kept a separate tool rather than a `module` parameter on `archy_conventions`
    because a union return type makes FastMCP wrap EVERY payload under a
    `result` key, silently changing the wire format of a released tool for
    consumers that never asked for this feature.
    """
    return compute_module_view(
        path,
        module,
        **graph_kwargs(path),
        max_modules=resolve_max_modules(path),
        include_tests=include_tests,
        # This caller passed an argument, not a flag (#1804).
        tests_option="include_tests=True",
    )


def run_brief(path: Path, *, top_n: int, with_contracts: bool, include_tests: bool) -> BriefPayload:
    """Compose conventions, coverage and (optionally) contracts, as `archy brief` does."""
    if top_n < 1:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    try:
        kwargs = graph_kwargs(path)
        max_modules = resolve_max_modules(path)
    except LayerConfigError:
        # A malformed archy.yaml must not replace the whole briefing with that
        # one error (#929): the conventions census does not need the layer
        # config, so it runs on the default scan arguments, and
        # `_brief_coverage` below reports the same error as the reason
        # coverage is absent. Until this catch existed, that handler was
        # unreachable for exactly the failure it was written for.
        kwargs = {}
        max_modules = DEFAULT_MAX_MODULES
    report = compute_conventions(
        path, **kwargs, max_modules=max_modules, include_tests=include_tests
    )

    config, coverage, coverage_error = _brief_coverage(path)

    contracts = (
        run_contracts(path, config_filename=None, archy_config=discover_config(path))
        if with_contracts
        else None
    )
    checked, reason = with_forbid_not_run(
        _brief_verdict(config, coverage, contracts), config, contracts
    )

    return BriefPayload(
        unparsed_files=tuple(miss.path for miss in report.unparsed_modules),
        unreadable_dirs=report.unreadable_dirs,
        conventions=ranked(report, top_n=top_n),
        coverage=coverage,
        coverage_error=coverage_error,
        contracts=contracts,
        transitive_checked=checked,
        transitive_unverified_reason=reason,
    )


def _brief_contracts_error_reason(
    config: LayerConfig | None, contracts: ContractsPayload | None
) -> str | None:
    """Why the contracts run produced no verdict, when it carries an error."""
    if contracts is None or contracts.error is None:
        return None
    flag = Handoff(subject="brief", flag="archy_brief(contracts=True)").flag
    verdict = no_verdict(flag, contracts.error)
    no_rules = None if config is None else config.no_rules_reason()
    return f"{no_rules}. {verdict}" if no_rules is not None else verdict


def _brief_unverified_reason(
    config: LayerConfig | None,
    coverage: LayerCoverage | None,
    contracts: ContractsPayload | None,
) -> str | None:
    """Why a briefing without a contracts verdict stays unverified."""
    if config is not None and coverage is not None:
        reason = _unverified_forbid_reason(config, coverage, contracts)
        if reason is not None:
            return reason
    return _brief_contracts_error_reason(config, contracts)


def _brief_verdict(
    config: LayerConfig | None,
    coverage: LayerCoverage | None,
    contracts: ContractsPayload | None,
) -> tuple[bool, str | None]:
    """`(transitive_checked, transitive_unverified_reason)` for the briefing."""
    checked, unverifiable_reason = (
        contracts_verdict(contracts) if contracts is not None else (False, None)
    )
    if unverifiable_reason:
        return checked, unverifiable_reason
    if checked:
        return checked, None
    return checked, _brief_unverified_reason(config, coverage, contracts)


def _brief_coverage(
    path: Path,
) -> tuple[LayerConfig | None, LayerCoverage | None, str | None]:
    try:
        config_path = discover_config(path)
        if config_path is None:
            return None, None, None
        config = load_config(config_path, scan_root=path)
        return config, compute_coverage(_build_graph(path, **scan_kwargs(config)), config), None
    except LayerConfigError as exc:
        # Preserve the rest of the briefing, with the reason coverage is absent.
        return None, None, str(exc)


def _unverified_forbid_reason(
    config: LayerConfig, coverage: LayerCoverage, contracts: ContractsPayload | None
) -> str | None:
    handoff = Handoff(subject="brief", flag="archy_brief(contracts=True)")
    unverified = handoff.unverified(config, coverage, [])
    if unverified is None:
        return None
    if contracts is not None:
        return unverified.without_verdict(contracts.error)
    return unverified.sentence


def archy_brief(
    path: ProjectPath,
    top_n: TopN = 8,
    contracts: Contracts = False,
    include_tests: IncludeTests = False,
) -> BriefPayload:
    brief = run_brief(
        _project_dir(path), top_n=top_n, with_contracts=contracts, include_tests=include_tests
    )
    return brief.model_copy(update={"conventions": brief.conventions.bounded()})


def archy_conventions(
    path: ProjectPath,
    min_family: MinFamily = 2,
    include_tests: IncludeTests = False,
    top_n: TopN = 12,
) -> RankedConventions:
    return run_conventions(
        _project_dir(path), min_family=min_family, include_tests=include_tests, top_n=top_n
    ).bounded()


def archy_module_view(
    path: ProjectPath, module: Module, include_tests: IncludeTests = False
) -> ModuleView:
    return run_module_view(_project_dir(path), module, include_tests=include_tests)
