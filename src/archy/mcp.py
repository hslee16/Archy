"""MCP server exposing archy's analysis as tools an AI agent can call.

Built on the official Python `mcp` SDK's ergonomic server class, imported via
`archy.mcp_compat` so both SDK majors work (`FastMCP` on 1.x, `MCPServer` on
2.x; see #391). The registered tools cover archy's analysis surface
(`archy_score`, `archy_cycles`, `archy_check`, `archy_health`,
`archy_impact`, `archy_snapshot`, `archy_diff`, `archy_graph`,
`archy_what_to_refactor_next`,
`archy_dsm`, `archy_simulate`, `archy_duplicates`, `archy_conventions`,
`archy_module_view`, `archy_brief`) so an agent
can treat archy as a structural sensor in its own feedback loop, the way
docs/AGENT_LOOP.md describes. Several tools carry a mode/lens/param switch that
absorbs what used to be a separate tool: `archy_impact(mode='affected')`
(was `archy_affected`), `archy_graph(focus=...)` (was `archy_graph_focus`)
and `archy_graph(response_format='summary')` (was `archy_graph_summary`),
`archy_what_to_refactor_next(lens=...)` (was `archy_hotspots` /
`archy_high_risk_modules`), `archy_score(record=True)` (was
`archy_record_baseline`), `archy_score(view='history')` (was
`archy_trend`), and `archy_check(contracts=True)` (was `archy_contracts`).
See docs/LEARNINGS.md for the v0.36/v0.41 consolidations. The removed
`archy_status` freshness check now lives in the CLI as
`archy index status` (#267).

Each tool's function sits in an `archy.mcp_runs_*` module, usually beside the
work it does. `_TOOLS` below is the one table that names and describes them, and
`_register_tools` registers from it.

The server runs over stdio (the MCP convention for local tools); start
it from the CLI via `archy mcp`.

Tool returns are pydantic models; the SDK serializes them to JSON for
the MCP client. The model shapes are the public wire contract for any
agent calling these tools.

## Structured output (2025-06-18 spec)

The SDK derives an `outputSchema` (JSON Schema) from each tool's return
annotation and attaches it to the `tools/list` entry, so every archy tool
declares its result shape up front. That derivation is validation mode,
which omits `@computed_field`. `create_server` rewrites each schema in
serialization mode after registration so the advertised shape matches
`model_dump()`. Each `tools/call` then returns BOTH a
machine-readable `structuredContent` (the JSON object, validated against
that schema) AND a `TextContent` block carrying the same JSON serialized,
which clients may prefer for token-efficient agent UX. No per-tool opt-in
is needed.

Two wrapping rules worth knowing:

- A tool whose return is a bare sequence (`list[Cycle]` for `archy_cycles`,
  `list[TrendRow]` for `archy_score(view='history')`) is wrapped under a
  top-level `result` key, because `structuredContent` MUST be a JSON object,
  not an array.
- A tool whose return is a union (`DiffReport | DiffErrorPayload`,
  `GraphPayload | GraphTooLargePayload`, `DSM | DSMDiff | DSMErrorPayload`)
  is likewise wrapped under `result`, with the union expressed as the
  schema's `anyOf`; every branch (including the `*ErrorPayload` ones) is a
  conforming member, so an in-band error result still validates.

One benign edge: an *empty* sequence return yields `structuredContent`
`{"result": []}` and either no `TextContent` block (mcp before 2.4) or one
reading `[]` (2.4.0). The structured form is unambiguous, so this is not a
correctness gap. tests/test_mcp_*.py lock the whole contract.

## Error model

archy maps failures onto MCP's two error mechanisms (2025-06-18 server spec)
with one convention, so an agent has a single recovery contract:

1. **Protocol error (JSON-RPC, SDK-handled):** unknown tool, or a missing
   / mistyped required argument. The framework rejects the call; archy does
   nothing.
2. **Usage error -> `isError:true` (raise):** an invalid argument *value* (e.g.
   `response_format='xml'`, `last_n=0`, `min_risk>1`, `strict_tolerance` outside
   `[0, 1]`), a project `path` that is
   not an existing directory (`_project_dir`, same rule as the CLI's
   `click.Path(exists=True, file_okay=False)`), a *malformed* `archy.yaml`
   (`LayerConfigError` from `load_config`), or a project over the scan ceiling
   (`ScanTooLargeError`). The caller must fix the call or the environment; a
   raised exception becomes an `isError:true` tool result the model sees.
3. **Recoverable / advisory -> in-band result (`isError:false`):** an expected
   precondition that isn't met but the agent can recover from, or a valid but
   degraded result. These are *normal* results the agent branches on, not
   errors. Two shapes, by "is there a usable result?":
   - **Union variant** when there is no success result to return: no baseline
     (`DiffErrorPayload`), output too large (`GraphTooLargePayload` /
     `DSMTooLargePayload`), no `archy.yaml` found (`CheckErrorPayload`), no DSM
     snapshot (`DSMErrorPayload`). Each carries an `error` (or
     `error`+`*_count`) field and is a conforming `anyOf` member of the tool's
     `outputSchema`.
   - **Advisory field** on an otherwise-valid payload: contracts extra not
     installed (`ContractsPayload.available=False`), project not under git
     (`WhatToRefactorPayload.git_available` / its lens-aware `note`), or an
     honest-null empty result with a `note`.

The de-facto marker an agent can key on: a tier-3 "no usable result" variant is
a payload with an `error` field and no success data. tests/test_mcp_*.py assert
tier-2 conditions surface as `isError` and tier-3 conditions return in-band.

archy:owns        create_server
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps

from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, TypeAdapter

from archy import __version__
from archy.gitlog import argument_message
from archy.graph_models import LayerConfigError, ScanTooLargeError
from archy.mcp_compat import Server, ToolError, make_server
from archy.mcp_payloads import (
    CheckErrorPayload,
    CheckPayload,
    DiffErrorPayload,
    DSMErrorPayload,
    DSMTooLargePayload,
    GraphPayload,
    GraphSummaryPayload,
    GraphTooLargePayload,
)
from archy.mcp_printable import printable, serializable
from archy.mcp_prompts import _register_prompts
from archy.mcp_runs_brief import archy_brief, archy_conventions, archy_module_view
from archy.mcp_runs_check import archy_check, archy_cycles, archy_score
from archy.mcp_runs_diff import archy_diff, archy_simulate, archy_snapshot
from archy.mcp_runs_git import archy_duplicates, archy_what_to_refactor_next
from archy.mcp_runs_graph import archy_dsm, archy_graph, archy_impact
from archy.mcp_runs_health import archy_health
from archy.mcp_tool_descriptions import (
    ARCHY_BRIEF_DESCRIPTION,
    ARCHY_CHECK_DESCRIPTION,
    ARCHY_CONVENTIONS_DESCRIPTION,
    ARCHY_CYCLES_DESCRIPTION,
    ARCHY_DIFF_DESCRIPTION,
    ARCHY_DSM_DESCRIPTION,
    ARCHY_DUPLICATES_DESCRIPTION,
    ARCHY_GRAPH_DESCRIPTION,
    ARCHY_HEALTH_DESCRIPTION,
    ARCHY_IMPACT_DESCRIPTION,
    ARCHY_MODULE_VIEW_DESCRIPTION,
    ARCHY_SCORE_DESCRIPTION,
    ARCHY_SIMULATE_DESCRIPTION,
    ARCHY_SNAPSHOT_DESCRIPTION,
    ARCHY_WHAT_TO_REFACTOR_NEXT_DESCRIPTION,
)
from archy.state_paths import is_unusable_path, unusable_path_message

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
"""archy's tools are structural analysis: they compute over a project, are
closed-domain (no network/external world), and are idempotent for a fixed source
tree. Declaring this explicitly lets trusted clients auto-approve archy's calls
instead of prompting on every read (MCP tool-annotations, 2025-03-26 spec).
`archy_score` writes `.archy/history.jsonl` only when `record=True`, and keeps
this annotation so the common read-only call does not prompt; see
`_SNAPSHOT_ANNOTATIONS` for the tool that always writes."""


_SNAPSHOT_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=False,
)
"""`archy_snapshot` always overwrites `.archy/baseline.json`. It used to claim
read-only on the grounds that the file is only a cache, which stopped being
true once a baseline could gate (`diff --strict`, #521): an auto-approved
re-snapshot is exactly how a new cycle gets grandfathered. The strict gate
refuses that file for the same reason; this annotation stops a client from
running the overwrite without asking."""


def _forbid_unknown_tool_arguments(server: Server) -> None:
    """Reject unknown tool kwargs and advertise ``additionalProperties: false`` (#662).

    FastMCP's generated argument models ignore extras, so a misspelled parameter
    was answered as if it had never been sent. Rebuild each tool's arg model with
    ``extra='forbid'`` and rewrite the advertised ``inputSchema``. The server checks
    the keys before validation so both SDK majors give the same refusal.
    """

    for tool in server._tool_manager.list_tools():
        meta = tool.fn_metadata
        old_model = meta.arg_model
        # A plain subclass, not `create_model(__base__=..., __config__=...)`:
        # pydantic refuses that pair before 2.11.4, and `mcp` admits 2.11.0,
        # so the server died at startup on four releases the metadata allows
        # (#1879).
        strict_model = type(
            old_model.__name__,
            (old_model,),
            {
                # `type()` would otherwise record the metaclass's module, `abc`.
                "__module__": __name__,
                "model_config": ConfigDict(arbitrary_types_allowed=True, extra="forbid"),
            },
        )
        meta.arg_model = strict_model

        schema = strict_model.model_json_schema(by_alias=True)
        schema["additionalProperties"] = False
        tool.parameters.clear()
        tool.parameters.update(schema)


def _advertise_serialization_output_schemas(server: Server) -> None:
    """The SDK builds that schema with no `mode`, which is validation mode and
    omits `@computed_field`. The payload a client receives is `model_dump()`,
    which includes those fields.
    """
    for tool in server._tool_manager.list_tools():
        metadata = tool.fn_metadata
        model = metadata.output_model
        if model is None or metadata.output_schema is None:
            continue
        metadata.output_schema = TypeAdapter(model).json_schema(mode="serialization")
        # cached_property. A prior read would keep the validation-mode schema.
        tool.__dict__.pop("output_schema", None)


def create_server() -> Server:
    # `make_server`, not `Server(...)`: the constructor is the one API surface
    # the two SDK majors disagree about, and getting it wrong makes the
    # handshake advertise the SDK's version or nothing at all (#462).
    server: Server = make_server("archy", __version__)
    _register_tools(server)
    _register_prompts(server)
    _advertise_serialization_output_schemas(server)
    _forbid_unknown_tool_arguments(server)
    return server


def _with_expected_refusal_as_tool_error(fn):
    """Re-raise expected refusals as ToolError so mcp 2.x keeps the reason (#636).

    mcp 2.x drops the message of any exception a tool raises, surfacing only
    ``Error executing tool <name>``. Raising ``ToolError`` directly keeps the
    text on both majors. Unexpected exceptions stay generic.

    `LayerConfigError` and `ScanTooLargeError` are expected refusals too, and the
    two an agent is most likely to hit on a real repository (a malformed
    `archy.yaml`, a tree over `max_modules`). They subclass bare `Exception`, not
    `ValueError`, so they are named here rather than caught by accident; making
    them `ValueError`s would also change every `except ValueError` elsewhere (#793).

    An `OSError` about the path is one too (`is_unusable_path`: a name too long,
    no permission, a read-only disk). It is a fact about the arguments, and the
    CLI refuses it in the same words (#1873). Any other `OSError` is left to
    escape, as a bug would.
    """

    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return serializable(fn(*args, **kwargs))
        except (ValueError, LookupError, LayerConfigError, ScanTooLargeError) as exc:
            # A shared validator names a CLI flag; this caller passed an argument (#1565).
            raise ToolError(printable(argument_message(exc))) from exc
        except OSError as exc:
            if not is_unusable_path(exc):
                raise
            raise ToolError(printable(unusable_path_message(exc))) from exc

    return wrapped


# One thread, so tools still run one at a time. They are not safe side by side:
# `contracts` changes the process's working directory, which a relative path in
# another call is read against.
_TOOL_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="archy-tool")


def _off_the_event_loop(fn: Callable[..., object]) -> Callable[..., Awaitable[object]]:
    """Run a tool on `_TOOL_THREAD`, so the server keeps reading while it works (#1955).

    mcp 1.x calls a sync tool on its event loop: nothing else, a ping or a
    cancellation included, was read until it returned. A cancelled call that has
    not started is dropped; a running one still finishes, and sends nothing.
    """

    @wraps(fn)
    async def awaited(*args: object, **kwargs: object) -> object:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_TOOL_THREAD, partial(fn, *args, **kwargs))

    return awaited


class _Tool(BaseModel):
    model_config = ConfigDict(frozen=True)

    function: Callable[..., object]
    name: str
    title: str
    annotations: ToolAnnotations
    description: str


# The order here is the order `tools/list` advertises.
_TOOLS = (
    _Tool(
        function=archy_score,
        name="archy_score",
        title="Score project structure",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_SCORE_DESCRIPTION,
    ),
    _Tool(
        function=archy_cycles,
        name="archy_cycles",
        title="Find import cycles",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_CYCLES_DESCRIPTION,
    ),
    _Tool(
        function=archy_check,
        name="archy_check",
        title="Check layer boundaries",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_CHECK_DESCRIPTION,
    ),
    _Tool(
        function=archy_impact,
        name="archy_impact",
        title="Compute change blast radius",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_IMPACT_DESCRIPTION,
    ),
    _Tool(
        function=archy_snapshot,
        name="archy_snapshot",
        title="Snapshot baseline",
        annotations=_SNAPSHOT_ANNOTATIONS,
        description=ARCHY_SNAPSHOT_DESCRIPTION,
    ),
    _Tool(
        function=archy_diff,
        name="archy_diff",
        title="Diff against baseline",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_DIFF_DESCRIPTION,
    ),
    _Tool(
        function=archy_simulate,
        name="archy_simulate",
        title="Simulate import-edge change or module move",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_SIMULATE_DESCRIPTION,
    ),
    _Tool(
        function=archy_graph,
        name="archy_graph",
        title="Inspect dependency graph",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_GRAPH_DESCRIPTION,
    ),
    _Tool(
        function=archy_what_to_refactor_next,
        name="archy_what_to_refactor_next",
        title="Rank refactor priorities",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_WHAT_TO_REFACTOR_NEXT_DESCRIPTION,
    ),
    _Tool(
        function=archy_dsm,
        name="archy_dsm",
        title="Design Structure Matrix",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_DSM_DESCRIPTION,
    ),
    _Tool(
        function=archy_duplicates,
        name="archy_duplicates",
        title="Duplicate-function clusters",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_DUPLICATES_DESCRIPTION,
    ),
    _Tool(
        function=archy_conventions,
        name="archy_conventions",
        title="Report the project's house style",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_CONVENTIONS_DESCRIPTION,
    ),
    _Tool(
        function=archy_module_view,
        name="archy_module_view",
        title="Everything known about ONE module, complete and unranked",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_MODULE_VIEW_DESCRIPTION,
    ),
    _Tool(
        function=archy_brief,
        name="archy_brief",
        title="One bounded briefing before touching an unfamiliar repository",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_BRIEF_DESCRIPTION,
    ),
    _Tool(
        function=archy_health,
        name="archy_health",
        title="Per-function smells",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_HEALTH_DESCRIPTION,
    ),
)


def _register_tools(server: Server) -> None:
    for row in _TOOLS:
        register = server.tool(
            name=row.name,
            title=row.title,
            annotations=row.annotations,
            description=row.description,
        )
        register(_off_the_event_loop(_with_expected_refusal_as_tool_error(row.function)))

    # removed v0.41 (#267): archy_status demoted off the agent surface. Index
    # freshness is diagnostic plumbing, not a mid-task decision (every tool
    # syncs on demand, so a result is never stale); the capability now lives in
    # the CLI as `archy index status`.


# The payload types stay importable from here: callers and tests read the wire
# contract through `archy.mcp`.
__all__ = [
    "CheckErrorPayload",
    "CheckPayload",
    "DSMErrorPayload",
    "DSMTooLargePayload",
    "DiffErrorPayload",
    "GraphPayload",
    "GraphSummaryPayload",
    "GraphTooLargePayload",
    "_advertise_serialization_output_schemas",
    "create_server",
]
