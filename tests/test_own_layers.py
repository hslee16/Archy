"""Every module of archy is in one of its own layers (#1874).

`archy.yaml` lists archy's modules by name, so a new file is in no layer, and no
`forbid` rule reads its imports, until someone adds it. `archy check .` only remarks
on that in a comment and exits 0: twenty modules, two CLI renderers among them, sat
outside every rule that way. This test is what fails when the next one is added.
"""

from __future__ import annotations

from pathlib import Path

from archy.graph import build_graph
from archy.layers_check import compute_coverage, find_violations
from archy.layers_config import load_config
from archy.scan_config import graph_kwargs

REPO = Path(__file__).resolve().parent.parent


def test_every_module_is_in_a_layer():
    config = load_config(REPO / "archy.yaml")

    coverage = compute_coverage(build_graph(REPO, **graph_kwargs(REPO)), config)

    # The control: the scan read the package, so an empty list is not an empty scan.
    assert coverage.modules_total > 150
    # `archy` itself stays out on purpose; the reason is in archy.yaml's header.
    assert coverage.unlayered_modules == ("archy",), (
        "add each new module to a layer in archy.yaml (or, for one left out on "
        "purpose, to the expected tuple here): "
        f"{sorted(set(coverage.unlayered_modules) - {'archy'})}"
    )


def test_the_installer_is_out_of_the_servers_reach():
    """The header of archy.yaml says only the CLI imports `install`; a rule says so too."""
    config = load_config(REPO / "archy.yaml")
    graph = build_graph(REPO, **graph_kwargs(REPO))
    assert find_violations(graph, config) == []

    graph.add_edge("archy.mcp_runs_core", "archy.install.base")

    (violation,) = find_violations(graph, config)
    assert (violation.rule.from_layer, violation.rule.to_layer) == ("mcp", "install")


def test_a_rule_reads_a_renderer_that_was_unlayered():
    """A CLI renderer importing the MCP payloads is a violation `check` now sees.

    `cli_render_depth` was in no layer, so the edge below was read by no rule.
    """
    config = load_config(REPO / "archy.yaml")
    graph = build_graph(REPO, **graph_kwargs(REPO))
    assert find_violations(graph, config) == []

    graph.add_edge("archy.cli_render_depth", "archy.mcp_payloads")

    (violation,) = find_violations(graph, config)
    assert (violation.rule.from_layer, violation.rule.to_layer) == ("cli", "mcp")
