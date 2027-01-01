"""The layer `external: true` declares: every third-party package the tree imports.

A list of packages is complete only on the day it is written (#1943). The names
are read from the graph, so a dependency added later is in the layer.

archy:owns        check_open_layers, newly_allowed, parse_open_layer, with_open_layers
archy:mirrored-by with_open_layers -> archy.contracts, archy.layers_check,
                  archy.strict_coverage
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

import networkx as nx

from archy.graph_models import LayerConfigError
from archy.layer_spec import LayerSpec, is_floating_pattern
from archy.layers_match import match_layer
from archy.layers_models import ForbidRule, LayerConfig

# What a rules fingerprint records as the patterns of an open layer.
RECORDED_OPEN = ("external: true",)

# Names an import can carry that are no package anyone installs: the running
# script, and the stub-only module type checkers provide.
_NEVER_THIRD_PARTY = frozenset({"__main__", "__mp_main__", "_typeshed"})


def _third_party(graph: nx.DiGraph) -> tuple[str, ...]:
    ignored = sys.stdlib_module_names | _NEVER_THIRD_PARTY
    return tuple(
        sorted(
            node
            for node, external in graph.nodes(data="external")
            if external and node not in ignored
        )
    )


def newly_allowed(
    recorded: Iterable[tuple[str, tuple[str, ...]]],
    recorded_forbid: Iterable[tuple[str, str]],
    config: LayerConfig,
    graph: nx.DiGraph,
) -> tuple[str, ...]:
    """Patterns added since `recorded` that take a package out of the open layer.

    Nothing was kept out of it unless `recorded` already had it under a rule.
    """
    layers = tuple(recorded)
    if not _kept_something_out(layers, recorded_forbid):
        return ()
    known = {(name, pattern) for name, patterns in layers for pattern in patterns}
    third_party = _third_party(graph)
    own = {node.split(".")[0] for node, external in graph.nodes(data="external") if not external}
    taken = (
        (layer.name, pattern, _allowed_by(layer, pattern, third_party, own))
        for layer in _allowing_layers(config)
        for pattern in layer.patterns
        if (layer.name, pattern) not in known
    )
    return tuple(
        sorted(
            f"layer {name} pattern {pattern} now allows {', '.join(found)}"
            for name, pattern, found in taken
            if found
        )
    )


def _kept_something_out(
    layers: tuple[tuple[str, tuple[str, ...]], ...], forbid: Iterable[tuple[str, str]]
) -> bool:
    """Whether the recorded rules had a `forbid` against an open layer."""
    recorded_open = {name for name, patterns in layers if patterns == RECORDED_OPEN}
    return any(target in recorded_open for _, target in forbid)


def _allowed_by(
    layer: LayerSpec, pattern: str, third_party: tuple[str, ...], own: set[str]
) -> list[str]:
    """The third-party names `pattern` takes, imported already or not.

    One that names no package of the project can only be about a name from
    outside it, so it counts before anything imports that name.
    """
    if is_floating_pattern(pattern):
        return []
    if found := _matched(layer, pattern, third_party):
        return found
    root = pattern.split(".")[0]
    return [] if root in own or root in sys.stdlib_module_names else [root]


def _open_names(layers: Iterable[LayerSpec]) -> set[str]:
    return {layer.name for layer in layers if layer.external}


def _closed(layers: Iterable[LayerSpec]) -> tuple[LayerSpec, ...]:
    return tuple(layer for layer in layers if not layer.external)


def _open_sources(config: LayerConfig) -> set[str]:
    """The layers a rule keeps out of the open one."""
    open_names = _open_names(config.layers)
    return {rule.from_layer for rule in config.forbid if rule.to_layer in open_names}


def _allowing_layers(config: LayerConfig) -> tuple[LayerSpec, ...]:
    """The layers a source of the open layer's rules may still import."""
    sources = _open_sources(config)
    forbidden = {(rule.from_layer, rule.to_layer) for rule in config.forbid}
    return tuple(
        layer
        for layer in _closed(config.layers)
        if any((source, layer.name) not in forbidden for source in sources)
    )


def _matched(layer: LayerSpec, pattern: str, names: tuple[str, ...]) -> list[str]:
    alone = (layer.model_copy(update={"patterns": (pattern,)}),)
    return [name for name in names if match_layer(name, alone) is not None]


def with_open_layers(config: LayerConfig, graph: nx.DiGraph) -> LayerConfig:
    """`config` with each `external` layer's patterns filled in from `graph`.

    The standard library is left out, and so is a name another layer claims, so
    a package can be allowed by naming it in a layer of its own. A `**.`
    pattern is about the project's modules and claims no package.
    """
    if not any(layer.external for layer in config.layers):
        return config
    named = tuple(_without_floating(layer) for layer in _closed(config.layers))
    found = tuple(n for n in _third_party(graph) if match_layer(n, named) is None)
    layers = tuple(
        layer.model_copy(update={"patterns": found})
        if layer.external
        else layer.model_copy(update={"not_names": frozenset(found)})
        for layer in config.layers
    )
    return config.model_copy(update={"layers": layers})


def _without_floating(layer: LayerSpec) -> LayerSpec:
    kept = tuple(p for p in layer.patterns if not is_floating_pattern(p))
    return layer.model_copy(update={"patterns": kept})


def parse_open_layer(name: str, body: dict[str, object], path: Path) -> LayerSpec:
    if body["external"] is not True or "modules" in body:
        raise LayerConfigError(
            f"layer {name!r} takes `external: true` or `modules`, not both or "
            f"another value, in {path}"
        )
    return LayerSpec(name=name, patterns=(), external=True)


def check_open_layers(layers: list[LayerSpec], forbid: list[ForbidRule], path: Path) -> None:
    """One open layer at most, and never the side that imports."""
    open_names = _open_names(layers)
    if len(open_names) > 1:
        raise LayerConfigError(
            f"only one layer may be `external: true`, got {', '.join(sorted(open_names))} in {path}"
        )
    for rule in forbid:
        if rule.from_layer in open_names:
            raise LayerConfigError(
                f"layer {rule.from_layer!r} is `external: true`, so it cannot be the source "
                f"of a forbid rule: the graph reads only the project's own imports ({path})"
            )
