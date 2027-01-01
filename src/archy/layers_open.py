"""The layer `external: true` declares: every third-party package the tree imports.

A list of packages is complete only on the day it is written (#1943). The names
are read from the graph, so a dependency added later is in the layer.

archy:owns        check_open_layers, parse_open_layer, with_open_layers
archy:mirrored-by with_open_layers -> archy.contracts, archy.layers_check,
                  archy.strict_coverage
"""

from __future__ import annotations

import sys
from pathlib import Path

import networkx as nx

from archy.graph_models import LayerConfigError
from archy.layer_spec import LayerSpec
from archy.layers_match import match_layer
from archy.layers_models import ForbidRule, LayerConfig


def with_open_layers(config: LayerConfig, graph: nx.DiGraph) -> LayerConfig:
    """`config` with each `external` layer's patterns filled in from `graph`.

    The standard library is left out, and so is a name another layer claims, so
    a package can be allowed by naming it in a layer of its own.
    """
    if not any(layer.external for layer in config.layers):
        return config
    named = tuple(layer for layer in config.layers if not layer.external)
    found = tuple(
        sorted(
            node
            for node, external in graph.nodes(data="external")
            if external and node not in sys.stdlib_module_names and match_layer(node, named) is None
        )
    )
    layers = tuple(
        layer.model_copy(update={"patterns": found}) if layer.external else layer
        for layer in config.layers
    )
    return config.model_copy(update={"layers": layers})


def parse_open_layer(name: str, body: dict[str, object], path: Path) -> LayerSpec:
    if body["external"] is not True or "modules" in body:
        raise LayerConfigError(
            f"layer {name!r} takes `external: true` or `modules`, not both or "
            f"another value, in {path}"
        )
    return LayerSpec(name=name, patterns=(), external=True)


def check_open_layers(layers: list[LayerSpec], forbid: list[ForbidRule], path: Path) -> None:
    """One open layer at most, and never the side that imports."""
    open_names = [layer.name for layer in layers if layer.external]
    if len(open_names) > 1:
        raise LayerConfigError(
            f"only one layer may be `external: true`, got {', '.join(open_names)} in {path}"
        )
    for rule in forbid:
        if rule.from_layer in open_names:
            raise LayerConfigError(
                f"layer {rule.from_layer!r} is `external: true`, so it cannot be the source "
                f"of a forbid rule: the graph reads only the project's own imports ({path})"
            )
