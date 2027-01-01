"""Which layer rules a `diff --strict` run could evaluate (#1186).

`archy.strict_scope` words the result; this computes it from the graph.

archy:owns        scope_fields
"""

from __future__ import annotations

from archy.layers_check import compute_coverage
from archy.layers_match import match_layer
from archy.layers_models import LayerConfig
from archy.layers_open import with_open_layers


def scope_fields(full_graph, config: LayerConfig | None) -> dict[str, object]:
    """The `StrictVerdict` fields describing which rules ran. Empty with no config.

    `full_graph` keeps external nodes, so the numbers are `archy check`'s.
    """
    if config is None:
        return {}
    layers = with_open_layers(config, full_graph).layers
    populated = {match_layer(node, layers) for node in full_graph.nodes}
    return {
        "coverage": compute_coverage(full_graph, config),
        "forbid_rules": len(config.forbid),
        "forbid_rules_checkable": sum(
            rule.from_layer in populated and rule.to_layer in populated for rule in config.forbid
        ),
        "required_rules": len(config.required),
    }
