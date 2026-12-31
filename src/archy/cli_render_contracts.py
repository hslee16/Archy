"""Text lines for one contract in the `contracts` and `check --contracts` output."""

from __future__ import annotations

from typing import cast

from archy.cli_render_common import _format_lines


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
        if c.reason:
            lines.append(f"    reason: {c.reason}")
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
        lines = [
            *_layer_dependency_lines(metadata.get("invalid_dependencies")),
            *_undeclared_module_lines(metadata.get("undeclared_modules")),
        ]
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


def _undeclared_module_lines(modules: object) -> list[str]:
    """An exhaustive layers contract also breaks on a module no layer lists."""
    return [f"    {module} is not listed as a layer" for module in _items(modules)]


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
