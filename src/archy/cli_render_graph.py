"""Renderers for `impact`, `affected` and `graph`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import networkx as nx

from archy.affected import DELETED_OR_RENAMED_REASON, Affected
from archy.cli_render_common import _did_you_mean_suffix, _format_lines, _hint_map
from archy.graph_models import UnresolvedHint
from archy.impact import CausalHop, Impact, OpaqueSite
from archy.parse_models import format_names


def _affected_to_dict(result: Affected) -> dict:
    return {
        "changed": list(result.changed),
        "unresolved": list(result.unresolved),
        "unresolved_hints": _hints_to_dicts(result.unresolved_hints),
        "nothing_resolved": result.nothing_resolved,
        "partly_resolved": result.partly_resolved,
        "deleted": list(result.deleted),
        "deleted_reason": result.deleted_reason,
        "impacted_modules": list(result.impacted_modules),
        "impacted_tests": list(result.impacted_tests),
        "depth": result.depth,
        "tests_beyond_depth": result.tests_beyond_depth,
        "modules_beyond_depth": result.modules_beyond_depth,
        "test_filter": result.test_filter,
        "whole_suite_reason": result.whole_suite_reason,
        "run_all": result.run_all,
        "run_all_matches": [m.model_dump() for m in result.run_all_matches],
        "run_all_unmatched_patterns": list(result.run_all_unmatched_patterns),
        "opaque_sites": [site.model_dump() for site in result.opaque_sites],
        "opaque_sites_omitted": result.opaque_sites_omitted,
        "opaque_sites_outside": [site.model_dump() for site in result.opaque_sites_outside],
        "opaque_sites_outside_omitted": result.opaque_sites_outside_omitted,
        "opaque_sites_caveat": result.opaque_sites_caveat,
        "unreadable_dirs": list(result.unreadable_dirs),
        "unparsed_files": list(result.unparsed_files),
        "workspace_members": list(result.workspace_members),
        "empty_caveat": result.empty_caveat,
    }


def _deleted_lines(deleted: Sequence[str]) -> list[str]:
    if not deleted:
        return []
    head, _, tail = DELETED_OR_RENAMED_REASON.partition("; ")
    return [
        f"# {len(deleted)} {head} .py file(s); {tail}:",
        *(f"  ? {path}" for path in deleted),
    ]


def _unresolved_and_changed_lines(
    unresolved: Sequence[str],
    changed: Sequence[str],
    did_you_mean: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """The `did not resolve` block and the `Changed:` list shared by `impact` and `affected`."""
    suggestions = did_you_mean or {}
    lines: list[str] = []
    if unresolved:
        lines.append(
            f"# {len(unresolved)} file(s) did not resolve to a module "
            "(non-Python, excluded, or outside any package):"
        )
        lines.extend(f"  ? {f}{_did_you_mean_suffix(f, suggestions)}" for f in unresolved)
    if changed:
        lines.append("")
        lines.append("Changed:")
        lines.extend(f"  - {q}" for q in changed)
    return lines


def _section(header: str, items: Sequence[str]) -> list[str]:
    """A blank line, `header`, then one `  - item` per entry; nothing when there are none."""
    if not items:
        return []
    return ["", header, *(f"  - {item}" for item in items)]


def _caveat_lines(caveat: str | None) -> list[str]:
    return ["", f"# {caveat}"] if caveat else []


def _resolution_lines(result: Affected | Impact) -> list[str]:
    """What did not resolve (with did-you-mean) and what changed, for either result."""
    return _unresolved_and_changed_lines(
        result.unresolved, result.changed, _hint_map(result.unresolved_hints)
    )


def _hints_to_dicts(hints: Sequence[UnresolvedHint]) -> list[dict]:
    return [{"ref": h.ref, "did_you_mean": list(h.did_you_mean)} for h in hints]


def _whole_suite_lines(reason: str | None) -> list[str]:
    return [f"# {reason}"] if reason else []


def _run_all_lines(result: Affected) -> list[str]:
    """Which files selected the whole suite, and which patterns look dead (#1178)."""
    lines: list[str] = []
    if result.run_all:
        lines.append("# run_all: changed file(s) matching affected.run_all_when_changed:")
        lines.extend(f"  * {m.file} (pattern {m.pattern})" for m in result.run_all_matches)
    if result.run_all_unmatched_patterns:
        lines.append(
            "# affected.run_all_when_changed pattern(s) matching no file "
            "(check the spelling; a directory is written dir/**):"
        )
        lines.extend(f"  ? {pattern}" for pattern in result.run_all_unmatched_patterns)
    return lines


def _unresolved_note_lines(result: Affected) -> list[str]:
    """For `--quiet`: stdout is what xargs reads, so what was not looked up goes to stderr."""
    return _unresolved_and_changed_lines(result.unresolved, (), _hint_map(result.unresolved_hints))


def _workspace_note_lines(members: Sequence[str]) -> list[str]:
    return [f"# workspace members reached: {', '.join(members)}"] if members else []


def _opaque_lines(sites: Sequence[OpaqueSite], omitted: int) -> list[str]:
    if not sites:
        return []
    return [
        "",
        f"# these modules make {len(sites) + omitted} runtime import(s) archy cannot read:",
        *(f"  ? {_site_text(site)}" for site in sites),
        *([f"  # {omitted} more not shown"] if omitted else []),
    ]


def _outside_opaque_lines(result: Affected | Impact) -> list[str]:
    sites = result.opaque_sites_outside
    omitted = result.opaque_sites_outside_omitted
    if not sites:
        return []
    return [
        "",
        f"# {len(sites) + omitted} opaque runtime import(s) outside the static selection:",
        *(f"  ? {_site_text(site)}" for site in sites),
        *([f"  # {omitted} more not shown"] if omitted else []),
        *_caveat_lines(result.opaque_sites_caveat),
    ]


def _site_text(site: OpaqueSite) -> str:
    where = f" in {site.function}" if site.function else ""
    hint = f" (written prefix {site.prefix!r})" if site.prefix else ""
    return f"{site.path}:{site.line}{where}{hint}"


def _beyond_depth_lines(result: Affected) -> list[str]:
    """What a depth cap left out; said even when it is nothing (#1197)."""
    if result.depth is None or not result.changed:
        return []
    tests, modules = result.tests_beyond_depth, result.modules_beyond_depth
    advice = "; omit --depth to select them" if tests or modules else ""
    return [f"# beyond depth={result.depth}: {tests} test(s), {modules} module(s){advice}"]


def _quiet_note_lines(result: Affected) -> list[str]:
    """Everything `affected --quiet` says on stderr."""
    return [
        *_beyond_depth_lines(result),
        *_whole_suite_lines(result.whole_suite_reason),
        *_run_all_lines(result),
        *_caveat_lines(result.empty_caveat if result.run_all else None),
        *_deleted_lines(result.deleted),
        *_unresolved_note_lines(result),
        *_workspace_note_lines(result.workspace_members),
        *_opaque_lines(result.opaque_sites, result.opaque_sites_omitted),
        *_outside_opaque_lines(result),
    ]


def _affected_to_text(result: Affected) -> str:
    if result.nothing_resolved:
        # "0 test(s) affected" reads as "no tests needed"; no file was looked up.
        headline = (
            f"# nothing analysed: none of {len(result.unresolved)} file(s) resolved to a module, "
            "so no tests were selected"
        )
    else:
        cap = "" if result.depth is None else f"depth={result.depth}, "
        suite = "run_all, whole suite: " if result.run_all else ""
        headline = (
            f"# {cap}{suite}"
            f"{len(result.impacted_tests)} test(s), "
            f"{len(result.impacted_modules)} module(s) "
            f"affected by {len(result.changed)} changed module(s)"
        )
    lines = [headline, *_beyond_depth_lines(result)]
    if result.test_filter:
        lines.append(f"# test filter: {result.test_filter}")
    lines.extend(_whole_suite_lines(result.whole_suite_reason))
    lines.extend(_run_all_lines(result))
    lines.extend(_deleted_lines(result.deleted))
    lines.extend(_resolution_lines(result))
    lines.extend(_section("Tests to run:", result.impacted_tests))
    lines.extend(_section("Other modules touched:", result.impacted_modules))
    lines.extend(_section("Workspace members reached:", result.workspace_members))
    lines.extend(_opaque_lines(result.opaque_sites, result.opaque_sites_omitted))
    lines.extend(_outside_opaque_lines(result))
    lines.extend(_caveat_lines(result.empty_caveat))
    return "\n".join(lines)


def _impact_to_dict(result: Impact) -> dict:
    return {
        "changed": list(result.changed),
        "unresolved": list(result.unresolved),
        "unresolved_hints": _hints_to_dicts(result.unresolved_hints),
        "nothing_resolved": result.nothing_resolved,
        "impacted": list(result.impacted),
        "propagation_cost": result.propagation_cost,
        "chains": [
            {
                "impacted": c.impacted,
                "changed": c.changed,
                "via": list(c.via),
                "hops": [h.model_dump(mode="json") for h in c.hops],
            }
            for c in result.chains
        ],
        "chains_omitted": result.chains_omitted,
        "impacted_omitted": result.impacted_omitted,
        "opaque_sites": [site.model_dump() for site in result.opaque_sites],
        "opaque_sites_omitted": result.opaque_sites_omitted,
        "opaque_sites_outside": [site.model_dump() for site in result.opaque_sites_outside],
        "opaque_sites_outside_omitted": result.opaque_sites_outside_omitted,
        "opaque_sites_caveat": result.opaque_sites_caveat,
        "unreadable_dirs": list(result.unreadable_dirs),
        "unparsed_files": list(result.unparsed_files),
        "empty_caveat": result.empty_caveat,
    }


def _hop_to_text(hop: CausalHop) -> str:
    if hop.implicit:
        return f"      {hop.source} -> {hop.target} (implicit: {hop.implicit})"
    return f"      {hop.source} imports {hop.target}  {_format_lines(hop.lines)}"


def _impact_to_text(result: Impact) -> str:
    if result.nothing_resolved:
        # "0 module(s) depend on 0 changed module(s)" reads as a clean answer; no
        # file was looked up, so there is no answer.
        headline = (
            f"# nothing analysed: none of {len(result.unresolved)} file(s) resolved to a module, "
            "so no blast radius was computed"
        )
    else:
        headline = (
            f"# {len(result.impacted)} module(s) depend on {len(result.changed)} changed module(s)"
        )
    lines = [headline]
    if not result.nothing_resolved:
        lines.append(f"# propagation_cost: {result.propagation_cost:.3f}")
    lines.extend(_resolution_lines(result))
    lines.extend(_section("Impacted (transitive dependents):", result.impacted))
    lines.extend(_opaque_lines(result.opaque_sites, result.opaque_sites_omitted))
    lines.extend(_outside_opaque_lines(result))
    lines.extend(_caveat_lines(result.empty_caveat))
    if result.chains:
        lines.append("")
        lines.append("Why (shortest import path to a changed module):")
        for c in result.chains:
            lines.append(f"  - {' -> '.join(c.via)}")
            lines.extend(_hop_to_text(h) for h in c.hops)
        if result.chains_omitted:
            lines.append(
                f"  # {result.chains_omitted} more impacted module(s) not shown "
                "(raise --max-chains)."
            )
    return "\n".join(lines)


def _edge_counts(g: nx.DiGraph) -> str:
    """`N import edge(s)`, plus `M call-only edge(s)` when a call alone makes some (#1205)."""
    call_only = sum(1 for _u, _v, kinds in g.edges(data="kinds") if kinds == ("call",))
    imports = g.number_of_edges() - call_only
    return f"{imports} import edge(s)" + (f", {call_only} call-only edge(s)" if call_only else "")


def _graph_to_text(g: nx.DiGraph) -> str:
    internal = sorted(n for n, d in g.nodes(data=True) if not d.get("external"))
    lines = [f"# {len(internal)} internal module(s), {_edge_counts(g)}"]
    for n in internal:
        lines.append(n)
        for t in sorted(g.successors(n)):
            marker = "ext" if g.nodes[t].get("external") else "int"
            lines.append(f"  -> [{marker}] {t}{format_names(g.edges[n, t].get('names'))}")
    return "\n".join(lines)
