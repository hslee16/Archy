"""The work behind each MCP tool, independent of the MCP framework.

This module is a facade. The ``run_*`` functions live in ``archy.mcp_runs_brief``,
``archy.mcp_runs_check``, ``archy.mcp_runs_contracts``, ``archy.mcp_runs_diff``,
``archy.mcp_runs_git``, ``archy.mcp_runs_graph``, ``archy.mcp_runs_health`` and
``archy.mcp_runs_history``, and the
warm-index plumbing (``_manager_for`` and friends) in
``archy.mcp_runs_core``; importing from here keeps working. Every ``run_*`` function takes plain
arguments and returns a payload from ``archy.mcp_payloads``; ``archy.mcp`` only registers them
as tools and maps expected refusals onto ``ToolError``.
"""

from __future__ import annotations

from archy.dsm import DEFAULT_MAX_DSM_CELLS
from archy.mcp_runs_brief import run_brief, run_conventions, run_module_view
from archy.mcp_runs_check import run_check, run_cycles, run_score, run_score_comparison
from archy.mcp_runs_contracts import contracts_verdict, run_contracts
from archy.mcp_runs_core import (
    _MANAGERS,
    _load_graph,
    _manager_cache_key,
    _manager_for,
    resolve_against,
    validate_impact_mode,
)
from archy.mcp_runs_diff import (
    apply_strict_smells,
    run_diff,
    run_simulate,
    run_snapshot,
)
from archy.mcp_runs_git import (
    _duplicates_note,
    run_duplicates,
    run_function_hotspots,
    run_what_to_refactor_next,
)
from archy.mcp_runs_graph import (
    _pagerank,
    require_since_alone,
    run_affected,
    run_affected_since,
    run_dsm,
    run_graph,
    run_graph_dump,
    run_graph_focus,
    run_graph_summary,
    run_impact,
)
from archy.mcp_runs_health import run_health
from archy.mcp_runs_history import run_trend

__all__ = [
    "DEFAULT_MAX_DSM_CELLS",
    "_MANAGERS",
    "_duplicates_note",
    "_load_graph",
    "_manager_cache_key",
    "_manager_for",
    "_pagerank",
    "apply_strict_smells",
    "contracts_verdict",
    "require_since_alone",
    "resolve_against",
    "run_affected",
    "run_affected_since",
    "run_brief",
    "run_check",
    "run_contracts",
    "run_conventions",
    "run_cycles",
    "run_diff",
    "run_dsm",
    "run_duplicates",
    "run_function_hotspots",
    "run_graph",
    "run_graph_dump",
    "run_graph_focus",
    "run_graph_summary",
    "run_health",
    "run_impact",
    "run_module_view",
    "run_score",
    "run_score_comparison",
    "run_simulate",
    "run_snapshot",
    "run_trend",
    "run_what_to_refactor_next",
    "validate_impact_mode",
]
