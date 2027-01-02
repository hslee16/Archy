"""Judging an import graph against the layer rules: violations, reach, SDP, coverage.

archy:owns        check_external_patterns, compute_coverage, contracts_unverified,
                  count_excluded_type_checking, find_reach_violations,
                  find_sdp_violations, find_violations, governed_roots
archy:mirrored-by check_external_patterns -> archy.contracts, archy.layers,
                  contracts_unverified -> archy.forbid_handoff, archy.layers,
                  count_excluded_type_checking -> archy.cli_check,
                  archy.mcp_runs_check, find_reach_violations -> archy.cli_check,
                  archy.diff, archy.layers, archy.mcp_runs_check,
                  find_sdp_violations -> archy.cli_check, archy.diff, archy.layers,
                  archy.mcp_runs_check
"""

from __future__ import annotations

from fractions import Fraction

import networkx as nx

from archy.graph_hints import suggest_modules
from archy.graph_models import LayerConfigError
from archy.instability import instability_ratios
from archy.layer_spec import is_floating_pattern
from archy.layers_match import _qualname_matches_any, match_layer
from archy.layers_models import (
    ENTRYPOINTS_SOURCE,
    EmptyLayerHint,
    ExactPatternHint,
    LayerConfig,
    LayerCoverage,
    ReachViolation,
    RequiredRule,
    SdpViolation,
    Violation,
)
from archy.layers_open import with_open_layers


def governed_roots(config: LayerConfig) -> frozenset[str]:
    """The top-level packages the config's LAYER PATTERNS talk about.

    A pattern is a dotted-name glob whose first segment names the namespace the
    author intended to govern, except a floating one (`**.services.**`), which
    names no namespace. Any floating pattern makes the scope unbounded, so this
    returns the empty set and `compute_coverage` does not scope by root.

    NOT `LayerConfig.roots`, despite the name proximity. That field declares
    extra PEP 420 scan roots so the graph builder can find namespace packages at
    all; this function asks which namespaces the rules claim authority over.
    Neither reads the other.
    """
    patterns = [pattern for layer in config.layers for pattern in layer.patterns]
    if any(is_floating_pattern(pattern) for pattern in patterns):
        return frozenset()
    return frozenset(pattern.split(".")[0] for pattern in patterns)


def compute_coverage(graph: nx.DiGraph, config: LayerConfig) -> LayerCoverage:
    """Measure the reach of `config`'s layers over `graph`.

    Scoped to the root packages the config names, NOT to everything the scan
    happened to reach. `archy check .` on this repository walks `bench/` too,
    and counting those scripts would report 7% coverage for a config that never
    claimed to govern them. The interpretable question is "of the code you said
    you were governing, how much do the rules reach", and modules outside those
    roots are counted separately rather than silently dropped.

    External nodes are not the user's code, so they stay out of the module and
    internal-edge counts. A layer that NAMES an external package
    (`sqlalchemy.**`) is still a layer that exists: the external nodes it
    matches count toward `layer_sizes` (so presence is true), and the edges into
    them are reported apart as `external_edges_governed` (#527).
    """
    config = with_open_layers(config, graph)
    layer_of, external_layer_of, outside = _classify_nodes(graph, config)
    sizes = _layer_sizes(config, layer_of, external_layer_of)

    ruled_layers = _ruled_layers(config)
    matched = [node for node, layer in layer_of.items() if layer is not None]
    in_ruled = [node for node, layer in layer_of.items() if layer in ruled_layers]
    unlayered = sorted(node for node, layer in layer_of.items() if layer is None)

    edges_total, edges_governed = _internal_edge_counts(graph, layer_of)
    external_governed = sum(
        1 for src, dst in graph.edges if layer_of.get(src) is not None and dst in external_layer_of
    )

    return LayerCoverage(
        exact_pattern_hints=_exact_pattern_hints(config, unlayered),
        empty_layer_hints=_empty_layer_hints(config, sizes, layer_of),
        external_edges_governed=external_governed,
        modules_total=len(layer_of),
        modules_matched=len(matched),
        modules_in_ruled_layer=len(in_ruled),
        edges_total=edges_total,
        edges_governed=edges_governed,
        unlayered_modules=tuple(unlayered),
        modules_outside_declared_roots=outside,
        layer_sizes=tuple((layer.name, sizes[layer.name]) for layer in config.layers),
    )


def _ruled_layers(config: LayerConfig) -> set[str]:
    """Every layer a `forbid` rule names, on either side."""
    return {layer for rule in config.forbid for layer in (rule.from_layer, rule.to_layer)}


def _internal_edge_counts(graph: nx.DiGraph, layer_of: dict[str, str | None]) -> tuple[int, int]:
    """How many edges join two in-scope modules, and how many of those join two layered ones."""
    internal = [(src, dst) for src, dst in graph.edges if src in layer_of and dst in layer_of]
    governed = sum(
        1 for src, dst in internal if layer_of[src] is not None and layer_of[dst] is not None
    )
    return len(internal), governed


def _classify_nodes(
    graph: nx.DiGraph, config: LayerConfig
) -> tuple[dict[str, str | None], dict[str, str], int]:
    """Layer of each in-scope internal node, of each layered external node, and the
    count of internal nodes outside the config's declared roots."""
    roots = governed_roots(config)
    layer_of: dict[str, str | None] = {}
    external_layer_of: dict[str, str] = {}
    outside = 0
    for node, data in graph.nodes(data=True):
        if data.get("external"):
            external_layer = match_layer(node, config.layers)
            if external_layer is not None:
                external_layer_of[node] = external_layer
            continue
        if roots and node.split(".")[0] not in roots:
            outside += 1
            continue
        layer_of[node] = match_layer(node, config.layers)
    return layer_of, external_layer_of, outside


def _layer_sizes(
    config: LayerConfig, layer_of: dict[str, str | None], external_layer_of: dict[str, str]
) -> dict[str, int]:
    sizes = {layer.name: 0 for layer in config.layers}
    for layer in (*layer_of.values(), *external_layer_of.values()):
        if layer is not None:
            sizes[layer] = sizes.get(layer, 0) + 1
    return sizes


def contracts_unverified(
    config: LayerConfig, coverage: LayerCoverage, violations: list[Violation]
) -> bool:
    """True when a clean direct-edge pass cannot prove the `forbid` rules hold.

    Shared by every surface that reports a check, because the honesty of a clean
    verdict is not a rendering concern. `archy check` states it in text, its JSON
    carries it as a field, and `archy_check` carries it on the wire; the CLI got
    it first and the MCP surface, the one agents actually call, went on reporting
    `passed=true` with nothing saying only direct edges had been looked at (#343).

    🔴 THE CONDITION IS "THIS RUN CANNOT PROVE THE ABSENCE", NOT "COVERAGE IS
    ZERO". A first attempt fired only on `governs_nothing` and stayed silent on
    archy's own repository -- forbid rules declared, 13% of edges governed, 34
    unlayered modules, and `contracts` finding a genuinely broken rule the
    direct-edge pass missed. Some coverage is not enough coverage; the question
    is whether a path could hide in the part this check does not govern.

    False when there is nothing to say: no `forbid` rule means nothing to verify,
    and a run that already found a concrete violation has given the reader
    somewhere to go without this.
    """
    if not config.forbid or violations:
        return False
    # The hint and edge-gap clauses are implied by `unlayered_modules` (hints are
    # derived from it, and an edge is ungoverned only when an endpoint is
    # unlayered). They stay as documentation of what a run cannot vouch for (#808).
    return (
        coverage.governs_nothing
        or coverage.governs_no_edges
        or bool(coverage.exact_pattern_hints)
        or bool(coverage.unlayered_modules)
        or coverage.edges_governed < coverage.edges_total
    )


def _exact_pattern_hints(config: LayerConfig, unlayered: list[str]) -> tuple[ExactPatternHint, ...]:
    """Find bare-qualname patterns that left descendants unlayered.

    Scoped to `unlayered`, which is already restricted to the config's own
    declared roots, so a package outside them cannot raise a hint.

    A pattern containing any `*` is skipped: the author reached for a glob and
    got what globbing gives. Only the metacharacter-free form silently means
    "this one module".
    """
    hints: list[ExactPatternHint] = []
    for layer in config.layers:
        for pattern in layer.patterns:
            if "*" in pattern:
                continue
            prefix = f"{pattern}."
            descendants = tuple(sorted(m for m in unlayered if m.startswith(prefix)))
            if not descendants:
                continue
            hints.append(
                ExactPatternHint(
                    layer=layer.name,
                    pattern=pattern,
                    unlayered_descendants=descendants,
                    suggestion=f"{pattern}.**",
                )
            )
    return tuple(hints)


def _empty_layer_hints(
    config: LayerConfig, sizes: dict[str, int], layer_of: dict[str, str | None]
) -> tuple[EmptyLayerHint, ...]:
    """Name the near misses for the literal patterns of each empty layer.

    Suggests and never accepts: the layer stays empty and the rules naming it
    stay dead until the config is edited. Candidates are the in-scope internal
    modules, so a hint cannot point at a module the rules would not govern.
    """
    return tuple(
        hint
        for layer in config.layers
        if not sizes[layer.name]
        for hint in _literal_pattern_hints(layer.name, layer.patterns, layer_of)
    )


def _literal_pattern_hints(
    layer: str, patterns: tuple[str, ...], known: dict[str, str | None]
) -> tuple[EmptyLayerHint, ...]:
    """A glob has no single intended spelling to name, so only literal patterns get one."""
    return tuple(
        EmptyLayerHint(layer=layer, pattern=pattern, did_you_mean=tuple(near))
        for pattern in patterns
        if "*" not in pattern and (near := suggest_modules(known, pattern))
    )


def check_external_patterns(graph: nx.DiGraph, config: LayerConfig) -> None:
    """Refuse a pattern that reaches below an external package's top-level name.

    The graph collapses every external import to its top-level package, so
    `from sqlalchemy.orm import Session` is an edge to the node `sqlalchemy` and
    there is never a node `sqlalchemy.orm`. A pattern such as `sqlalchemy.orm.**`
    can therefore never match, and `check` exited 0 on a real import it was
    written to catch (#527). Decided against the graph, not at YAML load: only
    a scanned tree says which first segments are external packages and which are
    the project's own.

    Raises:
        LayerConfigError: naming the pattern and the form that works.
    """
    external = {n for n, d in graph.nodes(data=True) if d.get("external")}
    if not external:
        return
    for where, pattern in _named_patterns(config):
        if is_floating_pattern(pattern):
            continue
        root = pattern.split(".", 1)[0]
        if root in external and pattern not in (root, f"{root}.**"):
            raise LayerConfigError(
                f"{where} pattern {pattern!r} names a submodule of the external package "
                f"{root!r}, but the graph keeps only the top-level name, so it can never "
                f"match. Use {root + '.**'!r}."
            )


def _named_patterns(config: LayerConfig) -> list[tuple[str, str]]:
    """Every pattern the config writes, with where it was written."""
    named: list[tuple[str, str]] = []
    for layer in config.layers:
        named.extend((f"layer {layer.name!r}", pattern) for pattern in layer.patterns)
    for rule in config.required:
        for field, pattern in (
            ("source", rule.source),
            ("must_reach", rule.must_reach),
            ("within", rule.within),
        ):
            if pattern and pattern != ENTRYPOINTS_SOURCE:
                named.append((f"required rule {field}", pattern))
    return named


def _all_external(graph: nx.DiGraph, nodes: list[str]) -> bool:
    return all(graph.nodes[node].get("external") for node in nodes)


def _check_external_forbid_sources(graph: nx.DiGraph, config: LayerConfig) -> None:
    """Refuse a forbid source no project module can ever take.

    The graph reads imports made by the scanned tree, so an external package has
    incoming edges only. A root absent from the tree is not judged here: it may
    be a typo, and coverage already names the empty layer.
    """
    patterns = {layer.name: layer.patterns for layer in config.layers}
    for name in dict.fromkeys(rule.from_layer for rule in config.forbid):
        matched = [node for node in graph if _qualname_matches_any(node, patterns[name])]
        if matched and _all_external(graph, matched):
            raise LayerConfigError(
                f"layer {name!r} is the source of a forbid rule but names only "
                f"external packages ({min(matched)!r}); the graph reads imports made "
                "by the project's own modules, so an external package cannot be a source."
            )


def find_violations(graph: nx.DiGraph, config: LayerConfig) -> list[Violation]:
    """The direct imports `forbid` rules refuse, less any the config leaves out."""
    left_out = config.forbid_exclude_type_checking_imports
    return [v for v in _forbidden_edges(graph, config) if not (left_out and v.type_checking_only)]


def count_excluded_type_checking(graph: nx.DiGraph, config: LayerConfig) -> int:
    """How many type-only violations `find_violations` left out, for the report."""
    if not config.forbid_exclude_type_checking_imports:
        return 0
    return sum(v.type_checking_only for v in _forbidden_edges(graph, config))


def _forbidden_edges(graph: nx.DiGraph, config: LayerConfig) -> list[Violation]:
    config = with_open_layers(config, graph)
    check_external_patterns(graph, config)
    _check_external_forbid_sources(graph, config)
    forbid_index = {(rule.from_layer, rule.to_layer): rule for rule in config.forbid}
    # One lookup per module, not two per edge (#2335).
    layer_of = {name: match_layer(name, config.layers) for name in graph.nodes}
    violations: list[Violation] = []
    for source, target, data in graph.edges(data=True):
        src_layer = layer_of[source]
        tgt_layer = layer_of[target]
        if src_layer is None or tgt_layer is None:
            continue
        rule = forbid_index.get((src_layer, tgt_layer))
        if rule is None:
            continue
        violations.append(
            Violation(
                rule=rule,
                source=source,
                target=target,
                lines=tuple(data.get("lines", ())),
                path=graph.graph.get("relative_paths", {}).get(source, ""),
                names=data.get("names"),
                type_checking_only=bool(data.get("type_checking_only", False)),
            )
        )
    violations.sort(key=lambda v: (v.rule.from_layer, v.rule.to_layer, v.source, v.target))
    return violations


def find_reach_violations(graph: nx.DiGraph, config: LayerConfig) -> list[ReachViolation]:
    """Every `required:` rule that a module fails to satisfy.

    Reach is transitive and computed over `reach.with_package_init_edges` of the
    runtime (not `TYPE_CHECKING`-only) edges, so a package that imports the
    target once in its `__init__.py` satisfies the rule for all of its
    submodules. A module trivially satisfies a rule it matches on both sides
    (it reaches itself).

    An import under `if TYPE_CHECKING:` never runs, so it satisfies no rule,
    whatever `exclude_type_checking_imports` says about cycles (#1585).

    Rules that cannot fire are reported here too, as violations with
    `module=None`. Skipping them would reproduce the failure that motivated
    layer coverage: a typo'd pattern matching nothing looks exactly like a
    codebase that satisfies the rule everywhere.

    Cost per rule is linear in the graph: one search backwards from the targets
    answers every source at once, plus a second over one graph copy when the
    rule is violated.
    """
    if not config.required:
        return []
    check_external_patterns(graph, config)

    # `archy.reach`, NOT `archy.graph`, which is where this helper first lived.
    # graph pulls in parser/complexity/risk behind it, so importing it here put
    # policy 4 hops from a leaf and cost 2 on max import depth. Both spellings
    # pass `archy check` (policy -> graph is permitted) and both type-check; the
    # depth axis is what caught it, and archy's own `LayerConfig.max_modules`
    # comment already recorded the intent that policy not depend on graph.
    # A function-local import would NOT have helped: archy records function-local
    # imports as graph edges (tests/test_graph_build.py pins that), so the edge and the
    # depth cost are identical either way.
    from archy.reach import with_package_init_edges

    augmented = with_package_init_edges(_runtime_edges(graph))
    internal = [n for n, d in graph.nodes(data=True) if not d.get("external")]

    violations: list[ReachViolation] = []
    for rule in config.required:
        violations.extend(_reach_violations_for_rule(rule, graph, augmented, internal))
    violations.sort(
        key=lambda v: (v.rule.source, v.rule.within or "", v.rule.must_reach, v.module or "")
    )
    return violations


def _runtime_edges(graph: nx.DiGraph) -> nx.DiGraph:
    return nx.subgraph_view(
        graph, filter_edge=lambda u, v: not graph[u][v].get("type_checking_only", False)
    )


def _reaching(graph: nx.DiGraph, targets: set[str]) -> set[str]:
    """`targets` and every node with a path to one of them."""
    reaching = set(targets)
    pending = list(targets)
    while pending:
        for importer in graph.predecessors(pending.pop()):
            if importer not in reaching:
                reaching.add(importer)
                pending.append(importer)
    return reaching


def _type_checking_note(module: str, reaching_when_type_checking: set[str]) -> str:
    """Said when the rule would hold if imports that never run counted."""
    if module not in reaching_when_type_checking:
        return ""
    return " It reaches it only through imports under `if TYPE_CHECKING:`, which never run."


def _reach_violations_for_rule(
    rule: RequiredRule,
    graph: nx.DiGraph,
    augmented: nx.DiGraph,
    internal: list[str],
) -> list[ReachViolation]:
    # Targets may be external: "every entrypoint must reach `sqlalchemy`" is
    # a legitimate thing to require, and external nodes are real nodes here.
    targets = {n for n in graph.nodes if _qualname_matches_any(n, (rule.must_reach,))}
    sources, why, refusal = _reach_sources(rule, graph, internal)
    problem = refusal or _unfireable_reason(rule, sources, targets)
    if problem is not None:
        return [ReachViolation(rule=rule, module=None, detail=problem)]
    reaching = _reaching(augmented, targets)
    failing = [m for m in sources if m not in reaching]
    if not failing:
        return []
    from archy.reach import with_package_init_edges

    reaching_at_all = _reaching(with_package_init_edges(graph), targets)
    return [
        ReachViolation(
            rule=rule,
            module=module,
            detail=(
                f"{module} does not transitively reach {rule.must_reach!r} "
                "(package __init__ imports included)."
                + (f" It is an entrypoint: {why[module]}." if module in why else "")
                + _type_checking_note(module, reaching_at_all)
            ),
        )
        for module in failing
    ]


def _reach_sources(
    rule: RequiredRule, graph: nx.DiGraph, internal: list[str]
) -> tuple[list[str], dict[str, str], str | None]:
    """The modules `rule` binds, why each is an entrypoint, and a refusal if any."""
    if rule.source != ENTRYPOINTS_SOURCE:
        return sorted(n for n in internal if _qualname_matches_any(n, (rule.source,))), {}, None
    errors = graph.graph.get("entrypoint_errors", ())
    if errors:
        # The derived set is incomplete, so a pass would be a pass over
        # a subset nobody chose. Refuse the verdict rather than give it.
        return [], {}, f"entrypoints could not be fully derived: {'; '.join(errors)}"
    derived = graph.graph.get("entrypoints", {})
    why = {
        n: reason
        for n, reason in derived.items()
        if rule.within is None or _qualname_matches_any(n, (rule.within,))
    }
    return sorted(n for n in internal if n in why), why, None


def _unfireable_reason(rule: RequiredRule, sources: list[str], targets: set[str]) -> str | None:
    """Why `rule` cannot fire against this tree, or None when it can."""
    if not targets:
        return (
            f"nothing matches the `must_reach` pattern {rule.must_reach!r} in the "
            "scanned tree: either the pattern is wrong, or -- for an external "
            "package -- no module imports it any more, which is itself the "
            "failure the rule is about."
        )
    if sources:
        return None
    if rule.source == ENTRYPOINTS_SOURCE:
        scope = "" if rule.within is None else f" within {rule.within!r}"
        return (
            f"rule cannot fire: no entrypoint was derived{scope}. An entrypoint is a "
            'module with a top-level `if __name__ == "__main__":` guard, a '
            "`__main__.py`, or a script target in a pyproject.toml between the "
            "scanned modules and the repository root."
        )
    return (
        f"rule cannot fire: `source` pattern {rule.source!r} matches no internal "
        'module (patterns are dotted-name globs -- "pkg.**" matches a package and '
        'its descendants, "pkg" only that exact module).'
    )


def find_sdp_violations(graph: nx.DiGraph, *, tolerance: float = 0.0) -> list[SdpViolation]:
    """Edges where the target is strictly less stable than the source.

    "Less stable" means higher Martin's I. The Stable Dependencies
    Principle says modules should depend in the direction of stability,
    so an edge from `Is = 0.2` to `It = 0.8` (target depends on more
    things, more likely to change) is a violation. Only internal-to-
    internal edges are considered; external dependencies have no I.

    The comparison is exact: `tolerance` is read as the decimal it prints as,
    so a difference equal to it passes (in floats, 0.7 + 0.1 < 0.8).
    """
    instability = instability_ratios(graph)
    slack = Fraction(str(tolerance))
    violations: list[SdpViolation] = []
    for source, target, data in graph.edges(data=True):
        if source not in instability or target not in instability:
            continue
        i_src = instability[source]
        i_tgt = instability[target]
        if i_tgt > i_src + slack:
            violations.append(
                SdpViolation(
                    source=source,
                    target=target,
                    source_instability=float(i_src),
                    target_instability=float(i_tgt),
                    lines=tuple(data.get("lines", ())),
                    path=graph.graph.get("relative_paths", {}).get(source, ""),
                    names=data.get("names"),
                )
            )
    violations.sort(key=lambda v: (v.source, v.target))
    return violations
