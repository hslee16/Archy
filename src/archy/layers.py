"""Layer-rule governance over an import graph.

A YAML config declares named layers (groups of modules matched by dotted-name
globs) and forbidden inter-layer edges. `find_violations` walks the import
graph and returns every edge that crosses a forbidden boundary.
"""

from __future__ import annotations

from archy.graph_models import LayerConfigError
from archy.layer_spec import LayerSpec, is_floating_pattern
from archy.layers_check import (
    check_external_patterns,
    compute_coverage,
    contracts_unverified,
    find_reach_violations,
    find_sdp_violations,
    find_violations,
    governed_roots,
)
from archy.layers_config import discover_config, load_config
from archy.layers_match import _compile_pattern, match_layer
from archy.layers_models import (
    ENTRYPOINTS_SOURCE,
    ExactPatternHint,
    ForbidRule,
    LayerConfig,
    LayerCoverage,
    ReachViolation,
    RequiredRule,
    SdpViolation,
    Violation,
)

__all__ = [
    "ENTRYPOINTS_SOURCE",
    "ExactPatternHint",
    "ForbidRule",
    "LayerConfig",
    "LayerConfigError",
    "LayerCoverage",
    "LayerSpec",
    "ReachViolation",
    "RequiredRule",
    "SdpViolation",
    "Violation",
    "_compile_pattern",
    "check_external_patterns",
    "compute_coverage",
    "contracts_unverified",
    "discover_config",
    "find_reach_violations",
    "find_sdp_violations",
    "find_violations",
    "governed_roots",
    "is_floating_pattern",
    "load_config",
    "match_layer",
]
