"""What each MCP tool parameter advertises in its schema (#1965).

The constraints go into the schema only (`json_schema_extra`), so a bad value
still reaches the `run_*` check and gets its wording, not a pydantic dump. The
bounds and closed sets come from `argument_bounds`, which those checks read too.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, JsonValue

from archy.argument_bounds import (
    AFFECTED_DEPTH,
    DIRECTIONS,
    FOCUS_DEPTH,
    GROUPINGS,
    IMPACT_MODES,
    LAST_N,
    LENSES,
    MAX_NODES,
    MEMBERS,
    MIN_FAMILY,
    MIN_NODES,
    MIN_RISK,
    MIN_SIZE,
    RESPONSE_FORMATS,
    STRICT_TOLERANCE,
    TOP_N,
    VIEWS,
    WEIGHTS,
    ArgBound,
)


def _told(description: str) -> object:
    return Field(description=description)


def _one_of(values: tuple[str, ...], description: str) -> object:
    return Field(description=description, json_schema_extra={"enum": list(values)})


def _at_least(bound: ArgBound, description: str) -> object:
    return Field(description=description, json_schema_extra={"minimum": bound.low})


def _within(bound: ArgBound, description: str) -> object:
    limits: dict[str, JsonValue] = {"minimum": bound.low, "maximum": bound.high}
    return Field(description=description, json_schema_extra=limits)


ProjectPath = Annotated[
    str,
    _told(
        "Root directory of the project to analyze. Prefer an absolute path; a "
        "relative one is resolved against the server's working directory."
    ),
]
ResponseFormat = Annotated[str, _one_of(RESPONSE_FORMATS, "A compact overview, or everything.")]

# archy_score, archy_check, archy_cycles
View = Annotated[str, _one_of(VIEWS, "Score the tree now, or list past runs.")]
ScoreInternalOnly = Annotated[bool, _told("Score only the project's own modules.")]
Record = Annotated[bool, _told("Append this score to .archy/history.jsonl.")]
StrictScore = Annotated[bool, _told("Gate against the most recent recorded score.")]
Tolerance = Annotated[
    float, _within(STRICT_TOLERANCE, "How far below the last score `strict` still passes.")
]
LastN = Annotated[int, _at_least(LAST_N, "Rows of history to return, most recent kept.")]
CompareTo = Annotated[str | None, _told("A git ref to report the score change against.")]
ConfigPath = Annotated[str | None, _told("An archy.yaml; found from `path` when left out.")]
Contracts = Annotated[bool, _told("Also run the transitive import-linter contracts.")]
ContractsConfig = Annotated[
    str | None, _told("An import-linter config to use with `contracts=true`.")
]
MinSize = Annotated[int, _at_least(MIN_SIZE, "Smallest cycle to report, in modules.")]
CycleFormat = Annotated[
    str, _one_of(RESPONSE_FORMATS, "Each cycle's first modules and edges, or all of them.")
]
CyclesInternalOnly = Annotated[bool, _told("Look only at the project's own modules.")]
ExcludeTypeChecking = Annotated[
    bool | None, _told("Leave out edges under `if TYPE_CHECKING:`; unset follows archy.yaml.")
]

# archy_diff, archy_simulate
Baseline = Annotated[str | None, _told("A saved snapshot file, relative to `path`.")]
StrictDiff = Annotated[
    bool, _told("Fail on new findings against a committed `baseline`, or against `since`.")
]
DiffSince = Annotated[str | None, _told("A git ref to compare against, instead of a file.")]
StrictSmells = Annotated[bool, _told("With `strict`, also fail on new function smells.")]

# archy_what_to_refactor_next, archy_duplicates
Lens = Annotated[str, _one_of(LENSES, "Which risk to rank by.")]
TopN = Annotated[int, _at_least(TOP_N, "Most ranked entries to return.")]
RefactorSince = Annotated[str | None, _told("A date or a git ref; count churn only after it.")]
MinRisk = Annotated[float, _within(MIN_RISK, "Edit-risk floor for the structural lens.")]
FunctionFile = Annotated[str | None, _told("Rank the functions of this one file instead.")]
MinNodes = Annotated[int, _at_least(MIN_NODES, "Smallest function to compare, in AST nodes.")]
Members = Annotated[int, _at_least(MEMBERS, "Fewest copies that make a cluster.")]
CloneCoChange = Annotated[bool, _told("Rank clusters using git co-change.")]
NearMiss = Annotated[bool, _told("Also find copies with statements added or removed.")]

# archy_impact, archy_graph, archy_dsm
Files = Annotated[list[str] | None, _told("Changed modules: dotted names or file paths.")]
Mode = Annotated[str, _one_of(IMPACT_MODES, "Everything affected, or the tests to run.")]
MaxChains = Annotated[int, Field(description="Most import chains to show; negative for all.")]
MaxImpacted = Annotated[int, Field(description="Most impacted modules to list; negative for all.")]
AffectedDepth = Annotated[int | None, _at_least(AFFECTED_DEPTH, "Most import hops to follow.")]
TestFilter = Annotated[str | None, _told("A recursive glob naming the test files.")]
ImpactCoChange = Annotated[bool, _told("Also list modules that change together in git.")]
ImpactSince = Annotated[str | None, _told("A git ref; takes the changed files from git.")]
Focus = Annotated[list[str] | None, _told("Modules to centre the graph on.")]
Depth = Annotated[int, _at_least(FOCUS_DEPTH, "Hops from `focus` to include.")]
Direction = Annotated[str, _one_of(DIRECTIONS, "Follow importers, imports, or both.")]
GraphInternalOnly = Annotated[bool, _told("Leave external packages out.")]
MaxNodes = Annotated[int, _at_least(MAX_NODES, "Largest full graph to return.")]
IncludeNames = Annotated[bool, _told("Say which names each edge imports.")]
Grouping = Annotated[str, _one_of(GROUPINGS, "How the matrix rows are grouped.")]
CellWeight = Annotated[str, _one_of(WEIGHTS, "What a cell counts.")]
DsmFocus = Annotated[
    str | list[str] | None, _told("A module to narrow the matrix to, alone or as a one-item list.")
]
BaselineAlias = Annotated[str | None, _told("Another name for `baseline`.")]
BaselinePathAlias = Annotated[str | None, _told("Another name for `baseline_path`.")]
DepthAlias = Annotated[int | None, _at_least(FOCUS_DEPTH, "Another name for `focus_depth`.")]
FocusDepthAlias = Annotated[int | None, _at_least(FOCUS_DEPTH, "Another name for `depth`.")]
AffectedDepthAlias = Annotated[int | None, _at_least(AFFECTED_DEPTH, "Another name for `depth`.")]
FocusDepth = Annotated[int, _at_least(FOCUS_DEPTH, "Hops from `focus` to include.")]
Package = Annotated[str | None, _told("A qualname prefix to narrow the matrix to.")]
DsmBaseline = Annotated[str | None, _told("A saved DSM to compare with, relative to `path`.")]

# archy_health, archy_brief, archy_conventions, archy_module_view
HealthFiles = Annotated[list[str] | None, _told("Files to check; left out, all of them.")]
IncludeTests = Annotated[bool, _told("Include test files.")]
HealthSince = Annotated[str | None, _told("A git ref; check only the files that differ.")]
Churn = Annotated[bool, _told("Add each file's commit count.")]
HealthTopN = Annotated[
    int | None,
    _at_least(
        TOP_N, "Worst findings and files to return; left out, 20, or all with files or since."
    ),
]
MinFamily = Annotated[int, _at_least(MIN_FAMILY, "Smallest naming family to report.")]
Module = Annotated[str, _told("The module: a dotted name or a file path.")]
