"""CLI `--format json` and the MCP payload carry the same keys (#1539).

A field added to one surface and not the other has shipped repeatedly (#371,
#566, #796, #893). Each case runs both real surfaces on one project and compares
the key paths of what each sent, nested objects and list rows included.

Two things are exact, so that neither can drift unnoticed:

- `only`: the keys one surface has and the other lacks, each with its reason. A
  new difference fails, and so does an entry that no longer differs.
- `hollow`: keys that came out empty on both sides, whose nested keys were
  therefore never compared. A fixture that stops reaching a branch fails here.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool
from tests.surface_parity_fixtures import BUILDERS, restructure

# Dicts keyed by project data (a layer name), not by field name.
_DATA_KEYED = frozenset({"coverage.layer_sizes"})


# Differences that several commands share.
_RULE_NAMES = {
    "cli:violations[].rule.from": "#1559: the CLI names the layers `from` and `to`",
    "cli:violations[].rule.to": "#1559",
    "mcp:violations[].rule.from_layer": "#1559",
    "mcp:violations[].rule.to_layer": "#1559",
}
_LAYER_SIZES = {
    "cli:coverage.layer_sizes.*": "#1559: a dict keyed by layer on the CLI, pairs on MCP",
}
_GAP_REASON = {
    "cli:namespace_gaps[].reason": "the CLI adds the reason (#586); MCP `NamespaceGap` lacks it",
}
_CONTRACT_TYPE = {
    "cli:contracts.contracts[].type": "the CLI names `contract_type` `type`",
    "mcp:contracts.contracts[].contract_type": "the CLI names `contract_type` `type`",
}


@dataclass(frozen=True)
class Case:
    name: str
    cli: str
    tool: str
    args: dict = field(default_factory=dict)
    project: str = "broken"
    prepare: Callable[[Path], None] | None = None
    # Where the compared object sits inside the tool's payload.
    within: str | None = None
    cli_within: str | None = None
    only: dict[str, str] = field(default_factory=dict)
    hollow: frozenset[str] = frozenset()


def _run_cli(root: Path, command: str) -> object:
    words = [word.replace("{root}", str(root)) for word in command.split()]
    result = CliRunner().invoke(main, words)
    assert result.stdout.startswith(("{", "[")), (result.exit_code, result.output)
    return json.loads(result.stdout)


def _run_tool(root: Path, case: Case) -> object:
    args = {"path": str(root), **case.args}
    payload = cast("dict[str, object]", call_tool(create_server(), case.tool, args)[1])
    # A union or list return type arrives wrapped.
    body = payload["result"] if set(payload) == {"result"} else payload
    return cast("dict[str, object]", body)[case.within] if case.within else body


def surfaces(case: Case, root: Path) -> tuple[object, object]:
    BUILDERS[case.project](root)
    if case.prepare:
        case.prepare(root)
    cli = _run_cli(root, case.cli)
    if case.cli_within:
        cli = cast("dict[str, object]", cli)[case.cli_within]
    return cli, _run_tool(root, case)


def _walk(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    """Every `(key path, value)`; the rows of a list share one `[]` path."""
    if isinstance(value, list):
        for row in value:
            yield from _walk(row, f"{path}[]")
    elif isinstance(value, dict):
        yield from _walk_object(value, path)


def _walk_object(value: dict, path: str) -> Iterator[tuple[str, object]]:
    for key, child in value.items():
        name = "*" if path in _DATA_KEYED else str(key)
        child_path = f"{path}.{name}" if path else name
        yield child_path, child
        yield from _walk(child, child_path)


def key_paths(value: object) -> set[str]:
    return {path for path, _ in _walk(value)}


def hollow_paths(cli: object, mcp: object) -> set[str]:
    """Keys on both sides that never held anything."""
    held = {
        path for side in (cli, mcp) for path, child in _walk(side) if child not in (None, [], {})
    }
    return (key_paths(cli) & key_paths(mcp)) - held


def _topmost(paths: set[str]) -> set[str]:
    """Drop a path whose parent is already in the set."""

    def parents(path: str) -> Iterator[str]:
        while "." in path:
            path = path.rsplit(".", 1)[0]
            yield path
            yield path.removesuffix("[]")

    return {path for path in paths if not any(parent in paths for parent in parents(path))}


def differences(cli: object, mcp: object) -> set[str]:
    a, b = key_paths(cli), key_paths(mcp)
    return {f"cli:{p}" for p in _topmost(a - b)} | {f"mcp:{p}" for p in _topmost(b - a)}


def _record_history(root: Path) -> None:
    for _ in range(2):
        _run_cli(root, "score {root} --record --format json")


def _change_after_baseline(root: Path) -> None:
    assert CliRunner().invoke(main, ["snapshot", str(root)]).exit_code == 0
    restructure(root)


def _change_after_committed_baseline(root: Path) -> None:
    """`--strict` reads only a findings baseline named with `--baseline`."""
    words = ["snapshot", str(root), "--findings-only", "--with-smells"]
    taken = CliRunner().invoke(main, [*words, "--out", str(root / "baseline.json")])
    assert taken.exit_code == 0, taken.output
    restructure(root)


CASES: list[Case] = [
    Case(
        "check",
        "check {root} --format json",
        "archy_check",
        only={
            **_RULE_NAMES,
            **_LAYER_SIZES,
            **_GAP_REASON,
            "mcp:config_path": "#1559",
            "mcp:contracts": "#1559: MCP sends null when not asked; the CLI omits the key",
            "mcp:passed": "#1559",
        },
        hollow=frozenset(
            {
                "required_violations[].rule.within",
                "sdp_violations[].names",
                "transitive_unverified_reason",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        "check_contracts",
        "check {root} --contracts --format json",
        "archy_check",
        {"contracts": True},
        project="parsed",
        only={
            **_RULE_NAMES,
            **_LAYER_SIZES,
            **_GAP_REASON,
            **_CONTRACT_TYPE,
            "mcp:config_path": "#1559",
            "mcp:passed": "#1559",
        },
        hollow=frozenset(
            {
                "contracts.contracts[].unmatched_expressions",
                "contracts.contracts[].warnings",
                "contracts.error",
                "contracts.unverified_reason",
                "required_violations[].rule.within",
                "sdp_violations[].names",
                "transitive_unverified_reason",
                "unparsed_files",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        "contracts",
        "contracts {root} --format json",
        "archy_check",
        {"contracts": True},
        project="parsed",
        within="contracts",
        only={
            "cli:contracts[].type": "the CLI names `contract_type` `type`",
            "mcp:available": "MCP reports a missing import-linter in-band; the CLI exits non-zero",
            "mcp:contracts[].contract_type": "the CLI names `contract_type` `type`",
            "mcp:error": "MCP reports a failed run in-band; the CLI exits non-zero",
        },
        hollow=frozenset(
            {"contracts[].unmatched_expressions", "contracts[].warnings", "unverified_reason"}
        ),
    ),
    Case(
        "brief",
        "brief {root} --format json",
        "archy_brief",
        only={**_LAYER_SIZES},
        hollow=frozenset({"contracts", "conventions.errors", "coverage_error"}),
    ),
    Case(
        "brief_contracts",
        "brief {root} --contracts --format json",
        "archy_brief",
        {"contracts": True},
        project="parsed",
        only={
            **_LAYER_SIZES,
            **_CONTRACT_TYPE,
        },
        hollow=frozenset(
            {
                "contracts.contracts[].unmatched_expressions",
                "contracts.contracts[].warnings",
                "contracts.error",
                "contracts.unverified_reason",
                "conventions.errors",
                "conventions.unparsed_modules",
                "coverage_error",
                "transitive_unverified_reason",
            }
        ),
    ),
    Case(
        "conventions",
        "conventions {root} --min-family 2 --format json",
        "archy_conventions",
        {"min_family": 2},
        hollow=frozenset({"errors"}),
    ),
    Case(
        "module_view",
        "conventions {root} --module pkg.cli --format json",
        "archy_module_view",
        {"module": "pkg.cli"},
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        "duplicates",
        "duplicates {root} --min-nodes 5 --near-miss --format json",
        "archy_duplicates",
        {"min_nodes": 5, "response_format": "full", "near_miss": True},
        hollow=frozenset(
            {
                "duplicates[].similarity",
                "duplicates[].variant_reason",
                "near_miss[].variant_reason",
                "note",
                "variants",
            }
        ),
    ),
    Case(
        "health",
        "health {root} --file pkg/core/engine.py --since HEAD~3 --churn --format json",
        "archy_health",
        {"files": ["pkg/core/engine.py"], "since": "HEAD~3", "churn": True},
        project="history",
        hollow=frozenset({"loosened", "skipped", "unreadable_dirs"}),
    ),
    Case(
        "impact",
        "impact {root} --file pkg/core/engine.py --file pkg.core.engin --format json",
        "archy_impact",
        {"files": ["pkg/core/engine.py", "pkg.core.engin"], "mode": "blast"},
        only={"mcp:co_changed": "`co_change` is MCP-only; null when not asked"},
        hollow=frozenset(
            {"chains[].hops[].implicit", "empty_caveat", "unreadable_dirs", "unresolved_hints"}
        ),
    ),
    Case(
        "affected",
        "affected {root} pkg/core/engine.py pkg.core.engin --json",
        "archy_impact",
        {"files": ["pkg/core/engine.py", "pkg.core.engin"], "mode": "affected"},
        hollow=frozenset(
            {
                "deleted",
                "deleted_reason",
                "depth",
                "empty_caveat",
                "run_all_matches",
                "run_all_unmatched_patterns",
                "test_filter",
                "unreadable_dirs",
                "unresolved_hints",
                "whole_suite_reason",
                "workspace_members",
            }
        ),
    ),
    Case(
        "graph",
        "graph {root} --format json",
        "archy_graph",
        {"internal_only": False, "response_format": "full", "include_names": True},
        only={
            "cli:edges[].call_count": "MCP edges carry `call_lines`, whose length is the count",
            "cli:edges[].deferred": "not on MCP `GraphEdge`",
            "cli:edges[].names": "MCP `include_names` applies to a focused graph only",
            "cli:nodes[].cc_max": "complexity is not on MCP `GraphNode`",
            "cli:nodes[].cc_mean": "complexity is not on MCP `GraphNode`",
            "cli:nodes[].cc_sum": "complexity is not on MCP `GraphNode`",
            "cli:nodes[].function_count": "complexity is not on MCP `GraphNode`",
            "cli:nodes[].opaque_imports": "not on MCP `GraphNode`",
            "mcp:unresolved": "for MCP `focus`; `archy graph` takes no focus",
            "mcp:unresolved_hints": "for MCP `focus`; `archy graph` takes no focus",
        },
    ),
    Case(
        "dsm",
        "dsm {root} --format json",
        "archy_dsm",
        {"response_format": "full"},
        only={"cli:n": "the matrix size, which is also `len(ordering)`; not on the MCP model"},
    ),
    Case(
        "refactor",
        "what-to-refactor-next {root} --format json",
        "archy_what_to_refactor_next",
        project="history",
        hollow=frozenset({"function_file", "functions", "note", "since"}),
    ),
    Case(
        "function_hotspots",
        "hotspots {root} --functions pkg/core/state.py --format json",
        "archy_what_to_refactor_next",
        {"function_file": "pkg/core/state.py"},
        project="history",
        within="functions",
        cli_within="functions",
    ),
    Case(
        "cycles",
        "cycles {root} --format json",
        "archy_cycles",
        only={**_GAP_REASON},
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        "simulate",
        "simulate {root} --add pkg.core.state:pkg.ui.view --add pkg.core.engine:pkg.commands.run"
        " --add pkg.commands.run:pkg.registry --remove pkg.core.state:pkg.core.engine"
        " --remove pkg.ui.view:os --format json",
        "archy_simulate",
        {
            "add": [
                {"from": "pkg.core.state", "to": "pkg.ui.view"},
                {"from": "pkg.core.engine", "to": "pkg.commands.run"},
                {"from": "pkg.commands.run", "to": "pkg.registry"},
            ],
            "remove": [
                {"from": "pkg.core.state", "to": "pkg.core.engine"},
                {"from": "pkg.ui.view", "to": "os"},
            ],
        },
        hollow=frozenset(
            {
                "applied.moves",
                "applied.no_op_adds",
                "applied.no_op_removes",
                "applied.rejected",
                "applied.unresolved_hints",
                "cycles.added[].edges[].call_lines",
                "cycles.added[].edges[].names",
                "required_violations.added",
                "required_violations.resolved[].rule.within",
                "sdp_violations.added[].lines",
                "sdp_violations.added[].names",
                "sdp_violations.resolved[].names",
                "violations.added[].lines",
                "violations.added[].names",
                "violations.resolved",
            }
        ),
    ),
    Case(
        "score",
        "score {root} --format json",
        "archy_score",
        only={
            **_GAP_REASON,
            "mcp:comparison": "MCP sends null without `compare_to`; the CLI omits the key",
            "mcp:gate": "MCP sends null without `strict`; the CLI omits the key",
        },
        hollow=frozenset({"note", "unreadable_dirs"}),
    ),
    Case(
        "score_strict",
        "score {root} --strict --format json",
        "archy_score",
        {"strict": True},
        prepare=_record_history,
        only={
            **_GAP_REASON,
            "mcp:comparison": "MCP sends null without `compare_to`; the CLI omits the key",
        },
        hollow=frozenset({"gate.previous_commit", "note", "unreadable_dirs"}),
    ),
    Case(
        "score_compare",
        "score {root} --compare-to HEAD~3 --format json",
        "archy_score",
        {"compare_to": "HEAD~3"},
        project="history",
        only={**_GAP_REASON, "mcp:gate": "MCP sends null without `strict`; the CLI omits the key"},
        hollow=frozenset(
            {
                "comparison.base_unreadable_dirs",
                "comparison.cycles.added[].edges[].call_lines",
                "comparison.cycles.added[].edges[].names",
                "comparison.not_compared",
                "comparison.required_violations.added[].rule.within",
                "comparison.required_violations.resolved[].rule.within",
                "comparison.sdp_violations.added[].names",
                "comparison.sdp_violations.resolved[].names",
                "comparison.smells.cleared",
                "comparison.smells.newly_unsuppressed",
                "comparison.smells.not_compared",
                "comparison.smells.possibly_moved",
                "comparison.unreadable_dirs",
                "comparison.violations.added[].names",
                "depth_chain.hops[].link.names",
                "note",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        "trend",
        "trend {root} --format json",
        "archy_score",
        {"view": "history"},
        project="history",
        prepare=_record_history,
        only={"mcp:[].inputs": "#1559"},
    ),
    Case(
        "diff",
        "diff {root} --format json",
        "archy_diff",
        prepare=_change_after_baseline,
        hollow=frozenset(
            {
                "base_unparsed_files",
                "cycles.added[].edges[].call_lines",
                "cycles.added[].edges[].names",
                "cycles.resolved[].edges[].call_lines",
                "cycles.resolved[].edges[].kinds",
                "cycles.resolved[].edges[].names",
                "depth_chain.hops[].link.names",
                "required_violations.added[].rule.within",
                "required_violations.resolved[].rule.within",
                "scan_mismatch",
                "sdp_violations.added[].names",
                "sdp_violations.resolved[].names",
                "since_change",
                "smells.cleared",
                "smells.newly_unsuppressed",
                "smells.not_compared",
                "smells.possibly_moved",
                "stale_baseline",
                "strict",
                "unreadable_dirs",
                "violations.added[].names",
                "violations.resolved[].names",
            }
        ),
    ),
    Case(
        "diff_strict",
        "diff {root} --baseline {root}/baseline.json --strict --strict-smells --format json",
        "archy_diff",
        {"baseline": "baseline.json", "strict": True, "strict_smells": True},
        prepare=_change_after_committed_baseline,
        hollow=frozenset(
            {
                "base_unparsed_files",
                "cycles.added[].edges[].call_lines",
                "cycles.added[].edges[].names",
                "cycles.resolved[].edges[].call_lines",
                "cycles.resolved[].edges[].kinds",
                "cycles.resolved[].edges[].lines",
                "cycles.resolved[].edges[].names",
                "depth_chain",
                "required_violations.added[].rule.within",
                "required_violations.resolved[].rule.within",
                "scan_mismatch",
                "score_delta",
                "sdp_violations.added",
                "sdp_violations.resolved",
                "since_change",
                "smells.cleared",
                "smells.newly_unsuppressed",
                "smells.not_compared",
                "smells.possibly_moved",
                "strict.findings[].edges[].names",
                "strict.layers_not_checked",
                "strict.refused",
                "strict.rules_hint",
                "strict.smells_unchecked",
                "unreadable_dirs",
                "violations.added[].names",
                "violations.resolved[].lines",
                "violations.resolved[].names",
            }
        ),
    ),
]


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_cli_json_and_mcp_payload_carry_the_same_keys(case: Case, tmp_path: Path):
    cli, mcp = surfaces(case, tmp_path)
    assert hollow_paths(cli, mcp) == set(case.hollow), "the fixture reaches other branches"
    assert differences(cli, mcp) == set(case.only)
