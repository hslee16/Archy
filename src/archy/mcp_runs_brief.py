"""The work behind the brief and conventions tools.

archy:owns        run_brief, run_conventions, run_module_view
archy:mirrored-by run_brief -> archy.mcp_runs, archy.mcp_tools_check,
                  run_conventions -> archy.mcp_runs, archy.mcp_tools_conventions,
                  run_module_view -> archy.mcp_runs, archy.mcp_tools_conventions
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
    REGISTRY_LITERAL_NAMES_SHOWN,
    ConventionsReport,
    ModuleView,
)
from archy.graph import (
    DEFAULT_MAX_MODULES,
)
from archy.layers import (
    LayerConfig,
    LayerConfigError,
    LayerCoverage,
    compute_coverage,
    contracts_unverified,
    discover_config,
    load_config,
)
from archy.mcp_payloads import (
    BriefConventions,
    BriefPayload,
    ContractsPayload,
)
from archy.mcp_runs_contracts import contracts_verdict, run_contracts
from archy.mcp_runs_core import (
    _build_graph,
)
from archy.scan_config import (
    graph_kwargs,
    resolve_max_modules,
    scan_kwargs,
)


def run_conventions(path: Path, *, min_family: int, include_tests: bool) -> ConventionsReport:
    if min_family < 2:
        raise ValueError(f"min_family must be >= 2; got {min_family}")
    return compute_conventions(
        path,
        **graph_kwargs(path),
        max_modules=resolve_max_modules(path),
        min_family=min_family,
        include_tests=include_tests,
    )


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
    checked, reason = _brief_verdict(config, coverage, contracts)

    return BriefPayload(
        conventions=_bound_conventions(report, top_n),
        coverage=coverage,
        coverage_error=coverage_error,
        contracts=contracts,
        transitive_checked=checked,
        transitive_unverified_reason=reason,
    )


def _brief_verdict(
    config: LayerConfig | None,
    coverage: LayerCoverage | None,
    contracts: ContractsPayload | None,
) -> tuple[bool, str | None]:
    """`(transitive_checked, transitive_unverified_reason)` for the briefing."""
    checked, unverifiable_reason = (
        contracts_verdict(contracts) if contracts is not None else (False, None)
    )
    governed = None if config is None or coverage is None else (config, coverage)
    if governed is not None and not checked:
        return checked, unverifiable_reason or _unverified_forbid_reason(*governed, contracts)
    # Zero contracts needs no layer config to explain itself (#775).
    zero_contracts = contracts is not None and bool(contracts.unverified_reason)
    return checked, unverifiable_reason if zero_contracts else None


def _brief_coverage(
    path: Path,
) -> tuple[LayerConfig | None, LayerCoverage | None, str | None]:
    config_path = discover_config(path)
    if config_path is None:
        return None, None, None
    try:
        config = load_config(config_path)
        return config, compute_coverage(_build_graph(path, **scan_kwargs(config)), config), None
    except LayerConfigError as exc:
        # Preserve the rest of the briefing, with the reason coverage is absent.
        return None, None, str(exc)


def _unverified_forbid_reason(
    config: LayerConfig, coverage: LayerCoverage, contracts: ContractsPayload | None
) -> str | None:
    if not contracts_unverified(config, coverage, []):
        return None
    stem = config.forbid_declared()
    if contracts is not None:
        return (
            f"{stem} and still unverified: archy_brief(contracts=True) "
            f"produced no transitive verdict ({contracts.error})."
        )
    return (
        f"{stem}, but this brief runs no direct-edge check and the layers "
        "govern too little of the graph to verify them; "
        "archy_brief(contracts=True) evaluates them transitively via import-linter."
    )


def _bound_conventions(report: ConventionsReport, top_n: int) -> BriefConventions:
    """Truncate the ranked sections to `top_n`, recording the untruncated totals."""
    fields = {name: getattr(report, name) for name in ConventionsReport.model_fields}
    fields.update(
        naming=report.naming[:top_n],
        surfaces=report.surfaces[:top_n],
        bases=report.bases[:top_n],
        registries=tuple(
            r.model_copy(update={"literal_names": r.literal_names[:REGISTRY_LITERAL_NAMES_SHOWN]})
            for r in report.registries[:top_n]
        ),
    )
    return BriefConventions(
        **fields,
        top_n=top_n,
        totals={
            "naming": len(report.naming),
            "surfaces": len(report.surfaces),
            "gates": len(report.gates),
            "errors": len(report.errors),
            "bases": len(report.bases),
            "registries": len(report.registries),
            "export_gaps": len(report.export_gaps),
            "doc_gaps": len(report.doc_gaps),
        },
    )
