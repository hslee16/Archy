"""Renderers for `check`, `contracts` and `brief`: violations, coverage, contracts, the brief.

archy:owns        ContractsOutcome
archy:mirrored-by ContractsOutcome -> archy.cli_check, archy.cli_conventions,
                  _contracts_outcome_to_dict -> archy.cli_check, archy.cli_conventions,
                  _coverage_to_json -> archy.cli_check, archy.cli_conventions
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from pydantic import BaseModel, ConfigDict

from archy.cli_render_common import (
    _distribution,
    _format_lines,
    _gate_row,
    _indent_block,
    _json_names,
    _location,
    _name_is_the_rule,
    _rule_of,
)
from archy.contracts import (
    ContractsResult,
)
from archy.conventions_models import ConventionsReport
from archy.layers import (
    LayerConfig,
    LayerCoverage,
    ReachViolation,
    RequiredRule,
    SdpViolation,
    Violation,
    contracts_unverified,
)
from archy.parse_models import format_names


def _violations_to_json(violations: list[Violation]) -> list[dict]:
    return [
        {
            "rule": {"from": v.rule.from_layer, "to": v.rule.to_layer},
            "source": v.source,
            "target": v.target,
            "lines": list(v.lines),
            "path": v.path,
            "names": _json_names(v.names),
        }
        for v in violations
    ]


def _reach_violations_to_json(violations: list[ReachViolation]) -> list[dict]:
    return [
        {
            "rule": {
                "source": v.rule.source,
                "must_reach": v.rule.must_reach,
                "reason": v.rule.reason,
                "within": v.rule.within,
            },
            "module": v.module,
            "detail": v.detail,
        }
        for v in violations
    ]


def _reach_violations_to_text(
    violations: list[ReachViolation], rules: tuple[RequiredRule, ...]
) -> str:
    """Render `required:` results. Called only when the config declares rules.

    The clean line names the rule count on purpose: "no required-reach
    violations" without it reads the same whether one rule passed or twenty did.
    """
    if not violations:
        return f"# No required-reach violations ({len(rules)} rule(s) checked, transitively)."
    lines = [f"# {len(violations)} required-reach violation(s)"]
    current: tuple[str, str] | None = None
    for v in violations:
        pair = (v.rule.describe_source(), v.rule.must_reach)
        if pair != current:
            header = f"\n{v.rule.describe_source()} must reach {v.rule.must_reach}:"
            if v.rule.reason:
                header += f"\n  reason: {v.rule.reason}"
            lines.append(header)
            current = pair
        lines.append(f"  {v.detail}")
    return "\n".join(lines)


def _clean_verdict(config_path: Path, coverage: LayerCoverage, config: LayerConfig) -> str:
    """The headline for a run with no violations, saying what kept it from finding any."""
    if reason := config.no_rules_reason():
        return f"# No layer violations, but {reason} (config: {config_path})."
    if coverage.governs_nothing:
        return (
            f"# No layer violations, but no module in the tree falls under any root "
            f"this config names, so no rule here can fire (config: {config_path})."
        )
    if coverage.governs_no_edges:
        return (
            f"# No layer violations, but this config governs "
            f"{coverage.edges_governed} of {coverage.edges_total} internal edges "
            f"(0%), so no forbid rule can fire (config: {config_path})."
        )
    return f"# No layer violations (config: {config_path})."


def _violations_to_text(
    violations: list[Violation], config_path: Path, coverage: LayerCoverage, config: LayerConfig
) -> str:
    """The headline verdict, qualified when no rule exists or coverage is degenerate.

    A clean pass under a config that governs no edges is true and useless: it
    says nothing was found without saying nothing was looked at. The numbers
    were already printed one line below, where a reader who has just read
    "No layer violations" has already stopped reading. Promoting the fact into
    the verdict itself is the whole point (#362).

    The substring "No layer violations" is preserved verbatim: `bench/walkthrough.py`
    and the CLI tests assert on it, and the qualification is a clause, not a
    replacement. The exit code is untouched -- see `check`.
    """
    if not violations:
        return _clean_verdict(config_path, coverage, config)
    lines = [f"# {len(violations)} layer violation(s) (config: {config_path})"]
    current_rule: tuple[str, str] | None = None
    for v in violations:
        rule_pair = (v.rule.from_layer, v.rule.to_layer)
        if rule_pair != current_rule:
            lines.append(f"\n{_rule_of(v)} (forbidden):")
            current_rule = rule_pair
        lines.append(
            f"  {_location(v.path, v.lines)}{v.source} -> {v.target}  {_format_lines(v.lines)}"
            f"{format_names(v.names)}"
        )
    return "\n".join(lines)


def _coverage_to_json(coverage: LayerCoverage) -> dict:
    return {
        "modules_total": coverage.modules_total,
        "modules_matched": coverage.modules_matched,
        "modules_in_ruled_layer": coverage.modules_in_ruled_layer,
        "module_ratio": round(coverage.module_ratio, 4),
        "edges_total": coverage.edges_total,
        "edges_governed": coverage.edges_governed,
        "edge_ratio": round(coverage.edge_ratio, 4),
        "external_edges_governed": coverage.external_edges_governed,
        "unlayered_modules": list(coverage.unlayered_modules),
        "modules_outside_declared_roots": coverage.modules_outside_declared_roots,
        # Presence, in the payload as well as the text output. Without these a
        # JSON consumer sees exit 1 with an empty `violations` list and nothing
        # explaining why, which is indistinguishable from a bug in archy.
        "layer_sizes": dict(coverage.layer_sizes),
        "layers_present": coverage.layers_present,
        "empty_layers": list(coverage.empty_layers),
        # The degenerate-coverage verdict and its most common cause, on the
        # wire as well as in the text output. A JSON consumer seeing an empty
        # `violations` list otherwise has to re-derive "could this config have
        # said anything?" from the raw counts.
        "governs_no_edges": coverage.governs_no_edges,
        "governs_nothing": coverage.governs_nothing,
        "exact_pattern_hints": [
            {
                "layer": hint.layer,
                "pattern": hint.pattern,
                "unlayered_descendants": list(hint.unlayered_descendants),
                "suggestion": hint.suggestion,
            }
            for hint in coverage.exact_pattern_hints
        ],
        "empty_layer_hints": [
            {
                "layer": hint.layer,
                "pattern": hint.pattern,
                "did_you_mean": list(hint.did_you_mean),
            }
            for hint in coverage.empty_layer_hints
        ],
    }


def _presence_to_text(coverage: LayerCoverage, minimum: int | None) -> str:
    """Report empty declared layers, and whether they breach a presence floor.

    Printed even without a floor configured: a layer matching nothing is worth
    saying out loud regardless, because every rule naming it is dead.
    """
    empty = coverage.empty_layers
    if not empty and minimum is None:
        return ""
    total = len(coverage.layer_sizes)
    lines = []
    if empty:
        lines.append(
            f"#   layers present: {coverage.layers_present} of {total} declared; "
            f"empty: {', '.join(empty)}"
        )
        lines.extend(
            f"#   layer {hint.layer!r} matches no module: {hint.pattern!r}; "
            f"did you mean {', '.join(hint.did_you_mean)}?"
            for hint in coverage.empty_layer_hints
        )
    if minimum is not None and coverage.layers_present < minimum:
        lines.append(
            f"#   FAIL: {coverage.layers_present} layer(s) present, min_layers_present is {minimum}"
        )
    return "\n".join(lines)


def _coverage_to_text(coverage: LayerCoverage) -> str:
    """One line, always printed, including on a clean pass.

    Printed on a PASS specifically: a clean result is exactly when a reader is
    entitled to know whether the rules could have said anything at all (#362).
    """
    if coverage.governs_nothing:
        return (
            "#   layer coverage: NO modules under the declared root packages, so no rule "
            "here can ever fire"
        )
    line = (
        f"#   layer coverage: {coverage.modules_matched} of {coverage.modules_total} modules "
        f"({coverage.module_ratio:.0%}), {coverage.edges_governed} of {coverage.edges_total} "
        f"internal edges ({coverage.edge_ratio:.0%})"
    )
    if coverage.external_edges_governed:
        line += (
            f"; {coverage.external_edges_governed} internal-to-external edge(s) governed "
            "(counted apart from the internal ratio)"
        )
    unlayered = len(coverage.unlayered_modules)
    if unlayered:
        line += f"; {unlayered} module(s) match no layer (`archy check --show-unlayered`)"
    if coverage.modules_outside_declared_roots:
        line += (
            f"\n#   {coverage.modules_outside_declared_roots} scanned module(s) sit outside "
            "every declared root package and are not counted above"
        )
    return line


def _brief_to_text(
    report, coverage, config, contracts, *, top_n: int, coverage_error: str | None = None
) -> str:
    """One screen an agent can be handed BEFORE it starts, not a report to browse.

    🔴 SIZED FOR INJECTION, WHICH IS AN ECONOMIC CLAIM, NOT AN AESTHETIC ONE.
    On the hardware this was measured on, reading runs at ~796 tok/s and writing
    at ~12 -- 66x apart. A few thousand tokens of briefing costs seconds of
    prefill; one block of the model working the same fact out for itself costs
    ~32 seconds of decode. A brief only has to prevent one block in a handful of
    runs to pay for itself, which is why this is a command rather than advice to
    run six others.

    Ordered by what a reader needs FIRST, not by what is cheapest to compute:
    what kind of thing am I adding, what do I call it, what has to change with
    it, does it gate, and what can this configuration not see. The last is the
    one an agent skips and then re-derives at length.
    """
    lines = [
        *_brief_headline(report),
        "",
        *_brief_kind_lines(report, top_n),
        "",
        *_brief_cochange_lines(report, top_n),
        "",
        *_brief_gate_lines(report, top_n),
        "",
        *_brief_blind_spot_lines(
            coverage, config, contracts=contracts, coverage_error=coverage_error
        ),
    ]
    if contracts is not None:
        lines.append("")
        lines.append(_contracts_outcome_to_text(contracts))
    return "\n".join(lines)


def _brief_headline(report: ConventionsReport) -> list[str]:
    lines = [f"# archy brief: {report.root}"]
    p = report.partition
    if p:
        aside = ", ".join(
            x
            for x in (
                f"{p.tests} test" if p.tests else "",
                f"{p.nonsource} non-source" if p.nonsource else "",
                f"{p.shadowed} duplicating a parent" if p.shadowed else "",
            )
            if x
        )
        lines.append(
            f"#   {report.modules_scanned} module(s)"
            + (f", {report.docs_scanned} doc file(s)" if report.docs_scanned else "")
            + (f"; set aside: {aside}" if aside else "")
        )
    return lines


def _brief_kind_lines(report: ConventionsReport, top_n: int) -> list[str]:
    lines = ["## what kind of thing am I adding, and where does it go"]
    kinds = [b for b in report.bases if b.count >= 3][:top_n]
    if not kinds:
        lines.append("  (no base class in this project has enough subclasses to be a convention)")
    for b in kinds:
        note = (
            "" if _name_is_the_rule(b) else f"  <- name is NOT the rule ({b.suffix_agreement:.0%})"
        )
        lines.append(f"  {b.base:<26} {b.count:>3} @ {b.home_module}{note}")
        for c in b.shared_constants[:2]:
            dist = _distribution(c)
            lines.append(f"  {'':<26}     {c.name} = {dist}  ({c.setters} of {b.count} set it)")
    return lines


def _brief_cochange_lines(report: ConventionsReport, top_n: int) -> list[str]:
    lines = ["## what must change WITH it"]
    # 🔴 Cross-module first and never truncated below the fold: a co-update set is
    # the one thing here that is actionable rather than descriptive, and a
    # half-wired feature is this project's most-replicated defect.
    co = [x for x in report.surfaces if x.kind == "consumer"][:top_n]
    if not co:
        lines.append("  (no symbol is consumed by 2-5 internal modules)")
    for x in co:
        lines.append(f"  {x.stem:<26} {x.module} -> {', '.join(x.surfaces)}")
    for g in report.export_gaps[:top_n]:
        lines.append(
            f"  🔴 {g.export_module}: {g.family} "
            f"{g.exported}/{g.defined}, missing {', '.join(g.missing)}"
        )
    for g in report.doc_gaps[:top_n]:
        lines.append(
            f"  🔴 {g.doc_root}/: {g.family} "
            f"{g.documented}/{g.defined}, missing {', '.join(g.missing)}"
        )
    return lines


def _brief_gate_lines(report: ConventionsReport, top_n: int) -> list[str]:
    codes = ", ".join(str(c) for c in report.gate_codes) or "none literal"
    header = (
        f"## does a new finding gate ({len(report.gates)} "
        f"finding-failure exit(s); code(s): {codes})"
    )
    rows = [_gate_row(g) for g in report.gates[:top_n]]
    return [header, *(rows or ["  (nothing here fails a build on a finding)"])]


def _brief_blind_spot_lines(
    coverage, config, *, contracts=None, coverage_error: str | None = None
) -> list[str]:
    lines = ["## what this configuration cannot see"]
    if coverage_error is not None:
        lines.append(f"  archy.yaml found but invalid: {coverage_error}")
        return lines
    if coverage is None:
        lines.append("  (no archy.yaml discovered, so no layer rule governs anything)")
        return lines
    lines += _indent_block(_coverage_to_text(coverage))
    presence = _presence_to_text(
        coverage, config.min_layers_present if config is not None else None
    )
    if presence:
        lines += _indent_block(presence)
    hints = _pattern_hints_to_text(coverage)
    if hints:
        lines += _indent_block(hints)
    if config is not None and contracts is None:
        handoff = _contracts_handoff_to_text(config, coverage, [])
        if handoff:
            lines += _indent_block(handoff)
    return lines


class ContractsOutcome(BaseModel):
    """The `--contracts` addendum, including the case where it produced no verdict.

    Carries `available` and `error` so a run that could not reach a verdict still
    says why on every surface. Returning `None` instead left `check --format
    json` with no `contracts` key at all and `brief --format json` with a bare
    `null`, which is indistinguishable from a bug in archy; the reason went only
    to stderr, which neither structured stream carries. The MCP surface has
    reported `available`/`error` from the start, so this is also what keeps the
    two telling the same story.
    """

    model_config = ConfigDict(frozen=True)

    available: bool = True
    error: str | None = None
    result: ContractsResult | None = None


def _unverified_forbid_rules(
    config: LayerConfig, coverage: LayerCoverage, violations: list[Violation]
) -> str | None:
    """`"3 forbid rules declared"`, or None when nothing is left unverified.

    The guard and the opening phrase are what the text handoff and the JSON
    reason have to agree on; their tails differ because one is a `#` block for a
    reader and the other a sentence for a parser. Keeping only the tails apart
    is what stops the two disagreeing about whether there is anything to say.
    """
    if not contracts_unverified(config, coverage, violations):
        return None
    return config.forbid_declared()


def _contracts_handoff_to_text(
    config: LayerConfig, coverage: LayerCoverage, violations: list[Violation]
) -> str:
    """Name the flag that settles a `forbid` rule this run could not verify.

    🔴 THIS EXISTS BECAUSE OF A MEASUREMENT, NOT A HUNCH. Over a five-hour agent
    run on this repository, `archy check` was invoked TWENTY times and
    `archy contracts` ZERO times -- while the model named `contracts` thirty-one
    times in its own reasoning and the task statement named it too. Awareness was
    never the deficit. The model navigates by re-running the command it is
    changing, so the only handoff that lands is one printed by that command.

    Deliberately points at `--contracts` on `check` rather than at the separate
    `contracts` command: a flag on the invocation already being typed is the
    smallest discovery step available, and the same run then answers the
    question instead of ending with a suggestion.

    Silent unless it would be useful: a `forbid` rule must exist (nothing to
    verify otherwise), the direct pass must have found nothing (a reader with a
    concrete violation already has somewhere to go), and coverage must be
    incomplete enough that a path could hide in the ungoverned part. On a fully
    layered repository with every edge governed it stays quiet.
    """
    stem = _unverified_forbid_rules(config, coverage, violations)
    if stem is None:
        return ""
    return (
        f"#   {stem}, but this check governs too little of the graph to "
        "verify them.\n"
        "#   `archy check --contracts` evaluates them transitively via import-linter, which "
        "sees paths a direct-edge check cannot."
    )


def _pattern_hints_to_text(coverage: LayerCoverage) -> str:
    """Name the cause of degenerate coverage, not just the number.

    Empty when nothing was detected, so the caller can skip the echo entirely.
    """
    lines = []
    for hint in coverage.exact_pattern_hints:
        count = len(hint.unlayered_descendants)
        shown = ", ".join(hint.unlayered_descendants[:3])
        if count > 3:
            shown += f", ... (+{count - 3} more)"
        noun = "module is" if count == 1 else "modules are"
        lines.append(
            f"#   layer {hint.layer!r} matches {hint.pattern} exactly; "
            f"{count} descendant {noun} unlayered ({shown}). "
            f'Did you mean "{hint.suggestion}"?'
        )
    return "\n".join(lines)


def _sdp_violations_to_json(violations: list[SdpViolation]) -> list[dict]:
    return [
        {
            "source": v.source,
            "target": v.target,
            "source_instability": v.source_instability,
            "target_instability": v.target_instability,
            "lines": list(v.lines),
            "path": v.path,
            "names": _json_names(v.names),
        }
        for v in violations
    ]


def _sdp_violations_to_text(violations: list[SdpViolation], tolerance: float) -> str:
    if not violations:
        return f"# No SDP violations (tolerance: {tolerance})."
    lines = [f"# {len(violations)} SDP violation(s) (tolerance: {tolerance})"]
    for v in violations:
        gap = v.target_instability - v.source_instability
        lines.append(
            f"  {_location(v.path, v.lines)}{v.source} (I={v.source_instability:.2f}) -> "
            f"{v.target} (I={v.target_instability:.2f}, gap={gap:+.2f})  "
            f"{_format_lines(v.lines)}{format_names(v.names)}"
        )
    return "\n".join(lines)


def _contracts_to_dict(result: ContractsResult) -> dict:
    return {
        "kept": result.kept,
        "broken": result.broken,
        "module_count": result.module_count,
        "import_count": result.import_count,
        "all_kept": result.all_kept,
        # `all_kept` is true of a contract that matched no module, so a machine
        # reader needs `verified` to tell "evaluated and held" from "could not
        # have failed" (#435).
        "verified": result.verified,
        "unverifiable": result.unverifiable,
        # Set when no contract was defined, so `verified: false` has a reason (#775).
        "unverified_reason": result.unverified_reason,
        # Directories the engine does not read; a pass says nothing about them.
        "unscanned_dirs": list(result.unscanned_dirs),
        "contracts": [
            {
                "name": c.name,
                "type": c.contract_type,
                "kept": c.kept,
                "matched_nothing": c.matched_nothing,
                "unmatched_expressions": list(c.unmatched_expressions),
                # The adapter sorts top-level sets, but protected/acyclic metadata
                # still nests dataclasses and sets. Use MCP's JSON conversion (#1383).
                "metadata": c.model_dump(mode="json", include={"metadata"})["metadata"],
                "warnings": list(c.warnings),
            }
            for c in result.contracts
        ],
    }


def _contracts_outcome_to_dict(outcome: ContractsOutcome) -> dict:
    payload: dict = {"available": outcome.available, "error": outcome.error}
    if outcome.result is not None:
        payload.update(_contracts_to_dict(outcome.result))
    return payload


def _contracts_outcome_to_text(outcome: ContractsOutcome) -> str:
    if outcome.result is None:
        return f"# contracts: no verdict ({outcome.error})"
    return _contracts_to_text(outcome.result)


def _contracts_to_text(result: ContractsResult) -> str:
    summary = (
        f"# contracts: {result.kept} kept, {result.broken} broken "
        f"({result.module_count} modules, {result.import_count} imports)"
    )
    if result.unverifiable:
        summary += f", {result.unverifiable} unverifiable"
    lines = [summary]
    if result.unverified_reason:
        lines.append(f"# not verified: {result.unverified_reason}")
    if result.unscanned_dirs:
        n = len(result.unscanned_dirs)
        noun, pronoun = ("directory", "it") if n == 1 else ("directories", "them")
        lines.append(
            f"# {n} {noun} not visible to the contracts engine (no __init__.py), so a pass "
            f"says nothing about the modules in {pronoun}: " + ", ".join(result.unscanned_dirs)
        )
    for c in result.contracts:
        lines.extend(_contract_lines(c))
    return "\n".join(lines)


def _contract_lines(c) -> list[str]:
    # A contract that could not have failed gets its own marker. Rendering
    # it as `OK` is the whole of #435: it reads as protection that is not
    # there, and the exit code agrees with the marker.
    marker = "??" if c.matched_nothing else ("OK" if c.kept else "X ")
    lines = [f"{marker} {c.name}  [{c.contract_type}]"]
    if c.matched_nothing:
        lines.append(
            "    ! could not have failed: no module matched, so this "
            "contract holds whatever the code does"
        )
    for expression in c.unmatched_expressions:
        lines.append(f"    ! matched no module: {expression}")
    for w in c.warnings:
        lines.append(f"    ! {w}")
    if not c.kept:
        lines.extend(_invalid_chain_lines(c))
    return lines


def _invalid_chain_lines(c) -> list[str]:
    # `metadata` is `dict[str, object]` (import-linter's per-contract-
    # type shape). Forbidden and independence contracts carry
    # `invalid_chains`, layers carries `invalid_dependencies`, protected and
    # private_modules carry `illegal_imports`, acyclic_siblings carries
    # `summaries`; a shape that is none of these
    # degrades to one note rather than a traceback (#1221).
    metadata = c.metadata
    chains = metadata.get("invalid_chains")
    if isinstance(chains, list):
        lines = _chain_group_lines(chains)
    elif "illegal_imports" in metadata:
        lines = _illegal_import_lines(metadata["illegal_imports"])
    elif "summaries" in metadata:
        lines = _sibling_cycle_lines(metadata["summaries"])
    else:
        lines = _layer_dependency_lines(metadata.get("invalid_dependencies"))
    if not lines:
        lines.append("    ! broken, but the contract's metadata names no offending import")
    return lines


def _route_steps(route: object) -> list[dict[str, object]]:
    """The import steps of one route, whatever contract type produced it.

    Forbidden contracts give a route as a bare list of steps; independence and
    layers wrap it as `{"chain": [steps], "extra_firsts": ..., "extra_lasts": ...}`.
    """
    if isinstance(route, dict):
        route = cast(dict[str, object], route).get("chain")
    if not isinstance(route, list):
        return []
    return [cast(dict[str, object], step) for step in route if isinstance(step, dict)]


def _route_line(steps: list[dict[str, object]]) -> str:
    nodes = [str(steps[0].get("importer", "?"))]
    nodes.extend(str(step.get("imported", "?")) for step in steps)
    return " -> ".join(nodes)


def _via_lines(routes: object) -> list[str]:
    # Multi-step paths are worth showing; single-step paths are already in
    # the line above them.
    if not isinstance(routes, list):
        return []
    all_steps = (_route_steps(r) for r in routes)
    return [f"      via {_route_line(steps)}" for steps in all_steps if len(steps) > 1]


def _chain_group_lines(chains: list) -> list[str]:
    lines: list[str] = []
    for entry in chains:
        if not isinstance(entry, dict):
            continue
        chain = cast(dict[str, object], entry)
        upstream = chain.get("upstream_module", "?")
        downstream = chain.get("downstream_module", "?")
        lines.append(f"    {downstream} -> {upstream}")
        lines.extend(_via_lines(chain.get("chains")))
    return lines


def _field(entry: object, name: str) -> object:
    """A metadata field. In-process, import-linter's protected and
    acyclic_siblings entries are dataclasses; other entries are dicts."""
    if isinstance(entry, dict):
        return cast(dict[str, object], entry).get(name)
    return getattr(entry, name, None)


def _items(value: object) -> list | tuple:
    """`value` as a sequence, in a stable order; empty for anything else."""
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    return value if isinstance(value, (list, tuple)) else ()


def _illegal_import_lines(entries: object) -> list[str]:
    """private_modules lists the imports; protected groups them by protected
    package, under `illegal_links`."""
    lines: list[str] = []
    for entry in _items(entries):
        links = _field(entry, "illegal_links")
        for link in _items(links) if links is not None else (entry,):
            importer, imported = _field(link, "importer"), _field(link, "imported")
            if importer is None or imported is None:
                continue
            lines.append(f"    {importer} -> {imported}{_line_suffix(link)}")
    return lines


def _line_suffix(link: object) -> str:
    """` (lines: 3, 7)`, or nothing when the graph does not know the lines."""
    known = tuple(n for n in _items(_field(link, "line_numbers")) if isinstance(n, int))
    return f" {_format_lines(known)}" if known else ""


def _sibling_cycle_lines(summaries: object) -> list[str]:
    """acyclic_siblings names, per package, the dependencies to remove to break
    the cycles among its children."""
    lines: list[str] = []
    for summary in _items(summaries):
        package = _field(summary, "package")
        for dependency in _items(_field(summary, "dependencies")):
            count = _field(dependency, "num_imports")
            noun = "import" if count == 1 else "imports"
            lines.append(
                f"    cycle in {package}: remove {_field(dependency, 'downstream')} -> "
                f"{_field(dependency, 'upstream')} ({count} {noun})"
            )
    return lines


def _layer_dependency_lines(dependencies: object) -> list[str]:
    lines: list[str] = []
    if not isinstance(dependencies, list):
        return lines
    for entry in dependencies:
        if not isinstance(entry, dict):
            continue
        dependency = cast(dict[str, object], entry)
        importer, imported = dependency.get("importer", "?"), dependency.get("imported", "?")
        lines.append(f"    {importer} -> {imported}")
        lines.extend(_via_lines(dependency.get("routes")))
    return lines
