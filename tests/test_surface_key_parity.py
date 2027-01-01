"""CLI `--format json` and the MCP payload carry the same keys (#1539).

A field added to one surface and not the other has shipped repeatedly (#371,
#566, #796, #893). Each case runs both real surfaces on one project and compares
the key paths of what each sent, nested objects and list rows included.

Two things are exact, so that neither can drift unnoticed:

- `only`: the keys one surface has and the other lacks, each with its reason. A
  new difference fails, and so does an entry that no longer differs.
- `hollow`: keys that came out empty on both sides, whose nested keys were
  therefore never compared. A fixture that stops reaching a branch fails here.
  A hollow scalar (`smells.not_compared`, a `reason` string) has no nested keys
  to miss: its presence on both sides is all there is to compare.

Keys are merged across the rows of a list, so a key missing from only some rows
is not caught.

Every command that offers JSON and every MCP tool has a case or is excluded with
a reason. A case covers one way of calling its command, not every flag.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import click
import pytest
from click.testing import CliRunner
from pydantic import BaseModel, ConfigDict, Field

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import _list_tools, call_tool
from tests.surface_parity_fixtures import BUILDERS, restructure

# Dicts keyed by project data (a layer name), not by field name.
_DATA_KEYED = frozenset({"coverage.layer_sizes"})


# Reasons more than one entry gives.
_LAYER_NAMES = "kept beside `from_layer`/`to_layer` for readers of the old names (SKILL.md)"
_TYPE_NAME = "the CLI names `contract_type` `type`"
_FOCUS_ONLY = "for MCP `focus`; `archy graph` takes no focus"

# Differences that several commands share.
_RULE_NAMES = {
    "cli:violations[].rule.from": _LAYER_NAMES,
    "cli:violations[].rule.to": _LAYER_NAMES,
}
_LAYER_SIZES = {
    "cli:coverage.layer_sizes.*": "a dict keyed by layer on the CLI, pairs on MCP (SKILL.md)",
}
_CONTRACT_TYPE = {
    "cli:contracts.contracts[].type": _TYPE_NAME,
    "mcp:contracts.contracts[].contract_type": _TYPE_NAME,
}


class Case(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    cli: str
    tool: str
    args: dict = Field(default_factory=dict)
    project: str = "broken"
    prepare: Callable[[Path], None] | None = None
    # Where the compared object sits inside the tool's payload.
    within: str | None = None
    cli_within: str | None = None
    only: dict[str, str] = Field(default_factory=dict)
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
        name="check",
        cli="check {root} --format json",
        tool="archy_check",
        only={
            **_RULE_NAMES,
            **_LAYER_SIZES,
            "mcp:contracts": "MCP sends null when not asked; the CLI omits the key (SKILL.md)",
        },
        hollow=frozenset(
            {
                "required_violations[].rule.within",
                "sdp_violations[].names",
                "transitive_unverified_reason",
                "unmatched_excludes",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        name="check_contracts",
        cli="check {root} --contracts --format json",
        tool="archy_check",
        args={"contracts": True},
        project="parsed",
        only={
            **_RULE_NAMES,
            **_LAYER_SIZES,
            **_CONTRACT_TYPE,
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
                "unmatched_excludes",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        name="contracts",
        cli="contracts {root} --format json",
        tool="archy_check",
        args={"contracts": True},
        project="parsed",
        within="contracts",
        only={
            "cli:contracts[].type": _TYPE_NAME,
            "mcp:available": "MCP reports a missing import-linter in-band; the CLI exits non-zero",
            "mcp:contracts[].contract_type": _TYPE_NAME,
            "mcp:error": "MCP reports a failed run in-band; the CLI exits non-zero",
        },
        hollow=frozenset(
            {"contracts[].unmatched_expressions", "contracts[].warnings", "unverified_reason"}
        ),
    ),
    Case(
        name="brief",
        cli="brief {root} --format json",
        tool="archy_brief",
        only={**_LAYER_SIZES},
        hollow=frozenset(
            {
                "unreadable_dirs",
                "conventions.unreadable_dirs",
                "contracts",
                "conventions.errors",
                "coverage_error",
            }
        ),
    ),
    Case(
        name="brief_contracts",
        cli="brief {root} --contracts --format json",
        tool="archy_brief",
        args={"contracts": True},
        project="parsed",
        only={
            **_LAYER_SIZES,
            **_CONTRACT_TYPE,
        },
        hollow=frozenset(
            {
                "unreadable_dirs",
                "conventions.unreadable_dirs",
                "contracts.contracts[].unmatched_expressions",
                "contracts.contracts[].warnings",
                "contracts.error",
                "contracts.unverified_reason",
                "conventions.errors",
                "conventions.unparsed_modules",
                "unparsed_files",
                "conventions.unparsed_files",
                "coverage_error",
                "transitive_unverified_reason",
            }
        ),
    ),
    Case(
        name="conventions",
        cli="conventions {root} --min-family 2 --format json",
        tool="archy_conventions",
        args={"min_family": 2},
        hollow=frozenset({"unreadable_dirs", "errors"}),
    ),
    Case(
        name="module_view",
        cli="conventions {root} --module pkg.cli --format json",
        tool="archy_module_view",
        args={"module": "pkg.cli"},
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        name="duplicates",
        cli="duplicates {root} --min-nodes 5 --near-miss --format json",
        tool="archy_duplicates",
        args={"min_nodes": 5, "response_format": "full", "near_miss": True},
        hollow=frozenset(
            {
                "unreadable_dirs",
                "duplicates[].similarity",
                "duplicates[].variant_reason",
                "near_miss[].variant_reason",
                "note",
                "variants",
            }
        ),
    ),
    Case(
        name="health",
        cli="health {root} --file pkg/core/engine.py --since HEAD~3 --churn --format json",
        tool="archy_health",
        args={"files": ["pkg/core/engine.py"], "since": "HEAD~3", "churn": True},
        project="history",
        hollow=frozenset({"loosened", "skipped", "unparsed_files", "unreadable_dirs"}),
    ),
    Case(
        name="impact",
        cli="impact {root} --file pkg/core/engine.py --file pkg/core/engin.py --format json",
        tool="archy_impact",
        args={"files": ["pkg/core/engine.py", "pkg/core/engin.py"], "mode": "blast"},
        only={"mcp:co_changed": "`co_change` is MCP-only; null when not asked"},
        hollow=frozenset({"chains[].hops[].implicit", "empty_caveat", "unreadable_dirs"}),
    ),
    Case(
        name="affected",
        cli="affected {root} pkg/core/engine.py pkg/core/engin.py --json",
        tool="archy_impact",
        args={"files": ["pkg/core/engine.py", "pkg/core/engin.py"], "mode": "affected"},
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
                "whole_suite_reason",
                "workspace_members",
            }
        ),
    ),
    Case(
        name="graph",
        cli="graph {root} --format json",
        tool="archy_graph",
        args={"internal_only": False, "response_format": "full", "include_names": True},
        only={
            "mcp:unresolved": _FOCUS_ONLY,
            "mcp:unresolved_hints": _FOCUS_ONLY,
        },
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        name="dsm",
        cli="dsm {root} --format json",
        tool="archy_dsm",
        args={"response_format": "full"},
        only={"cli:n": "the matrix size, which is also `len(ordering)`; not on the MCP model"},
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        name="refactor",
        cli="what-to-refactor-next {root} --format json",
        tool="archy_what_to_refactor_next",
        project="history",
        hollow=frozenset({"unreadable_dirs", "function_file", "functions", "note", "since"}),
    ),
    Case(
        name="function_hotspots",
        cli="hotspots {root} --functions pkg/core/state.py --format json",
        tool="archy_what_to_refactor_next",
        args={"function_file": "pkg/core/state.py"},
        project="history",
        within="functions",
        cli_within="functions",
    ),
    Case(
        name="cycles",
        cli="cycles {root} --format json",
        tool="archy_cycles",
        hollow=frozenset({"unreadable_dirs"}),
    ),
    Case(
        name="simulate",
        cli="simulate {root} --add pkg.core.state:pkg.ui.view"
        " --add pkg.core.engine:pkg.commands.run"
        " --add pkg.commands.run:pkg.registry --remove pkg.core.state:pkg.core.engine"
        " --remove pkg.ui.view:os --add pkg.core.engin:pkg.ui.view --format json",
        tool="archy_simulate",
        args={
            "add": [
                {"from": "pkg.core.state", "to": "pkg.ui.view"},
                {"from": "pkg.core.engine", "to": "pkg.commands.run"},
                {"from": "pkg.commands.run", "to": "pkg.registry"},
                {"from": "pkg.core.engin", "to": "pkg.ui.view"},
            ],
            "remove": [
                {"from": "pkg.core.state", "to": "pkg.core.engine"},
                {"from": "pkg.ui.view", "to": "os"},
            ],
        },
        hollow=frozenset(
            {
                "unreadable_dirs",
                "applied.moves",
                "applied.no_op_adds",
                "applied.no_op_removes",
                "applied.rejected",
                "cycles.grown",
                "cycles.became_import_time",
                "cycles.became_deferred",
                "cycles.removed_modules",
                "violations.removed_modules",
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
        name="score",
        cli="score {root} --format json",
        tool="archy_score",
        only={
            "mcp:comparison": "MCP sends null without `compare_to`; the CLI omits the key",
            "mcp:gate": "MCP sends null without `strict`; the CLI omits the key",
        },
        hollow=frozenset(
            {"record_skipped", "record_warning", "note", "unmatched_excludes", "unreadable_dirs"}
        ),
    ),
    Case(
        name="score_strict",
        cli="score {root} --strict --format json",
        tool="archy_score",
        args={"strict": True},
        prepare=_record_history,
        only={
            "mcp:comparison": "MCP sends null without `compare_to`; the CLI omits the key",
        },
        hollow=frozenset(
            {
                "record_skipped",
                "record_warning",
                "gate.previous_commit",
                "note",
                "unmatched_excludes",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        name="score_compare",
        cli="score {root} --compare-to HEAD~3 --format json",
        tool="archy_score",
        args={"compare_to": "HEAD~3"},
        project="history",
        only={"mcp:gate": "MCP sends null without `strict`; the CLI omits the key"},
        hollow=frozenset(
            {
                "record_skipped",
                "record_warning",
                "comparison.base_unreadable_dirs",
                "comparison.cycles.grown",
                "comparison.cycles.became_import_time",
                "comparison.cycles.became_deferred",
                "comparison.violations.removed_modules",
                "comparison.cycles.added[].edges[].call_lines",
                "comparison.cycles.added[].edges[].names",
                "comparison.not_compared",
                "comparison.required_violations.added[].rule.within",
                "comparison.required_violations.resolved[].rule.within",
                "comparison.sdp_violations.added[].names",
                "comparison.sdp_violations.resolved[].names",
                "comparison.smells.not_compared",
                "comparison.smells.worsened",
                "comparison.unreadable_dirs",
                "comparison.violations.added[].names",
                "depth_chain.hops[].link.names",
                "note",
                "unmatched_excludes",
                "unreadable_dirs",
            }
        ),
    ),
    Case(
        name="trend",
        cli="trend {root} --format json",
        tool="archy_score",
        args={"view": "history"},
        project="history",
        prepare=_record_history,
        # MCP answers `{rows, total}` (#1959); the CLI prints the rows alone.
        within="rows",
    ),
    Case(
        name="diff",
        cli="diff {root} --format json",
        tool="archy_diff",
        prepare=_change_after_baseline,
        hollow=frozenset(
            {
                "base_unparsed_files",
                "cycles.grown",
                "cycles.became_import_time",
                "cycles.became_deferred",
                "violations.removed_modules",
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
                "smells.not_compared",
                "smells.worsened",
                "stale_baseline",
                "strict",
                "unreadable_dirs",
                "violations.added[].names",
                "violations.resolved[].names",
            }
        ),
    ),
    Case(
        name="diff_strict",
        cli="diff {root} --baseline {root}/baseline.json --strict --strict-smells --format json",
        tool="archy_diff",
        args={"baseline": "baseline.json", "strict": True, "strict_smells": True},
        prepare=_change_after_committed_baseline,
        hollow=frozenset(
            {
                "base_unparsed_files",
                "baseline_sdp_enabled",  # a findings-only baseline does not say
                "cycles.grown",
                "cycles.became_import_time",
                "cycles.became_deferred",
                "violations.removed_modules",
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
                "smells.not_compared",
                "smells.worsened",
                "strict.grown_cycles",  # no carried cycle took in a module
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


# Commands and tools with nothing to compare against.
_NO_COUNTERPART = {
    "command coupling": "no MCP tool returns the co-change table",
    "tool archy_snapshot": "`archy snapshot` writes a file and has no JSON output",
}


def _offers_json(command: click.Command) -> bool:
    return any(
        "--json" in param.opts
        or ("--format" in param.opts and "json" in getattr(param.type, "choices", ()))
        for param in command.params
    )


def _json_commands(group: click.Group, prefix: str = "") -> Iterator[str]:
    for name, command in group.commands.items():
        if isinstance(command, click.Group):
            yield from _json_commands(command, f"{prefix}{name} ")
        elif _offers_json(command):
            yield f"{prefix}{name}"


def test_every_json_command_and_mcp_tool_has_a_case_or_a_reason():
    surfaced = {f"command {name}" for name in _json_commands(main)}
    surfaced |= {f"tool {tool.name}" for tool in _list_tools(create_server())}
    used = {f"command {case.cli.split()[0]}" for case in CASES}
    used |= {f"tool {case.tool}" for case in CASES}
    assert surfaced - used == set(_NO_COUNTERPART)
