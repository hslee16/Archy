"""Wire contract of the MCP tools: the response models each tool returns.

Split out of `archy.mcp` (#395) because they change for a different reason than
the tool bodies do: a field here is a change to what agents receive. The
protocol suite (`tests/test_mcp_protocol.py`) pins their serialised schemas.

archy:owns        BriefLayer, BriefPayload, CheckErrorPayload, CheckPayload,
                  ContractsPayload, DSMErrorPayload, DSMTooLargePayload,
                  DiffErrorPayload, DuplicateGroupSummary, DuplicatesPayload,
                  ForbiddenEdge, GraphEdge, GraphNode, GraphPayload, GraphSummaryEntry,
                  GraphSummaryPayload, GraphTooLargePayload, HealthPayload,
                  InvariantBrief, LoadBearingModule, RefactorPriorityEntry,
                  RequiredReach, ScoreComponents, ScoreGate, ScorePayload,
                  SnapshotPayload, TrendPage, TrendRow, TrendRowInputs, TrendRowScore,
                  WhatToRefactorPayload
archy:mirrored-by CheckErrorPayload -> archy.mcp, archy.mcp_runs_check,
                  CheckPayload -> archy.mcp, archy.mcp_runs_check,
                  ContractsPayload -> archy.mcp_runs_brief, archy.mcp_runs_check,
                  archy.mcp_runs_contracts, DSMErrorPayload -> archy.mcp,
                  archy.mcp_runs_graph, DSMTooLargePayload -> archy.mcp,
                  archy.mcp_runs_graph, DiffErrorPayload -> archy.mcp,
                  archy.mcp_runs_diff, GraphPayload -> archy.mcp, archy.mcp_runs_graph,
                  GraphSummaryPayload -> archy.mcp, archy.mcp_runs_graph,
                  GraphTooLargePayload -> archy.mcp, archy.mcp_runs_graph,
                  TrendPage -> archy.mcp_runs_check, archy.mcp_runs_history
"""

from __future__ import annotations

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    computed_field,
    model_serializer,
)

from archy.contracts_models import ContractCheck
from archy.conventions_models import RankedConventions
from archy.cycles import Cycle
from archy.depth_chain import DepthChain
from archy.duplicates import DuplicateGroup
from archy.graph_models import UnresolvedHint
from archy.health import HealthReport
from archy.hotspots import FunctionHotspot
from archy.layers_models import LayerCoverage, ReachViolation, SdpViolation, Violation
from archy.parse_models import OpaqueImport
from archy.scan_caveats import NamespaceGap
from archy.score import VACUOUS_SCORE_NOTE, Score, ScoreInputs
from archy.score_compare_models import ScoreComparison

# Which way each number is better, said where a client reads the schema (#1965).
_OVERALL = "0 to 1, higher is better."
_EDIT_RISK = "0 to 1, higher is riskier to edit."
_INSTABILITY = (
    "0 (only depended on, or no imports either way) to 1 (only depends on others); not a grade."
)
_PROPAGATION = "0 to 1, share of the project a change here can reach; lower is better."
_PRIORITY = "Higher means refactor sooner."


class ScoreComponents(BaseModel):
    model_config = ConfigDict(frozen=True)

    modularity: float
    acyclicity: float
    depth: float
    equality: float
    complexity: float


class ScoreGate(BaseModel):
    model_config = ConfigDict(frozen=True)

    previous: float | None
    previous_commit: str | None = None
    previous_timestamp: str | None = None
    current: float
    delta: float | None
    tolerance: float
    passed: bool
    reason: str


class ScorePayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall: float = Field(description=_OVERALL)
    components: ScoreComponents
    inputs: ScoreInputs
    gate: ScoreGate | None = None
    # Why `record` wrote a row with no commit although git has one (#1629).
    record_warning: str | None = None
    # Why `record` did not append this run. None when nothing was asked or the row was written.
    record_skipped: str | None = None
    # None unless asked for, so an absent comparison never reads as an empty one.
    comparison: ScoreComparison | None = None
    # The longest import chain behind `depth` (#1721); None at depth 0.
    depth_chain: DepthChain | None = None
    # Namespace directories the scan imports but `roots:` does not name (#586); a
    # score over a graph that was never joined is not a clean one.
    namespace_gaps: tuple[NamespaceGap, ...] = ()
    # `exclude:` entries that name no directory, so they left nothing out (#1577).
    unmatched_excludes: tuple[str, ...] = ()
    # Directories the scan could not list (#1032); a pass does not cover them.
    unreadable_dirs: tuple[str, ...] = ()
    # Files that did not parse cleanly (#1187); edges from them may be missing.
    unparsed_files: tuple[str, ...] = ()

    # computed_field, not @property: FastMCP sends model_dump(), which drops a
    # plain property, so a consumer would never see the reason (#523).
    @computed_field  # type: ignore[prop-decorator]
    @property
    def modules_scanned(self) -> int:
        return self.inputs.module_count

    @computed_field  # type: ignore[prop-decorator]
    @property
    def note(self) -> str | None:
        return VACUOUS_SCORE_NOTE if self.inputs.module_count == 0 else None


class ContractsPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    available: bool
    error: str | None = None
    all_kept: bool | None = None
    # `all_kept` is true of a contract that matched no module. `verified` is
    # the field an agent should read: it is False when any contract could not
    # have failed, which `all_kept` cannot express (#435).
    verified: bool | None = None
    unverifiable: int | None = None
    # Set when the config defines no contract, so `verified` is False with a
    # reason rather than True over nothing (#775).
    unverified_reason: str | None = None
    kept: int | None = None
    broken: int | None = None
    module_count: int | None = None
    import_count: int | None = None
    contracts: tuple[ContractCheck, ...] = ()
    # Directories inside a root package the contracts engine does not read (no
    # `__init__.py`); a pass says nothing about the modules in them (#528).
    unscanned_dirs: tuple[str, ...] = ()
    # The file the contracts came from, and whether they were translated from its
    # `forbid:` rules rather than read from an import-linter config (#1282).
    source: str | None = None
    derived_from_archy_yaml: bool = False


class CheckPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    config_path: str
    violations: tuple[Violation, ...]
    # Type-only violations left out under
    # `forbid_exclude_type_checking_imports`, so `violations` does not list them.
    type_checking_violations_excluded: int = 0
    sdp_violations: tuple[SdpViolation, ...] = ()
    # False means no SDP check ran, so an empty `sdp_violations` says nothing.
    sdp_enabled: bool = False
    sdp_mode: str = "error"
    # Unsatisfied `required:` rules: a module that must transitively reach
    # another and does not. Each carries its own `detail`, because the agent
    # receiving this cannot see the config and "passed=false" with an empty
    # `violations` list is indistinguishable from a bug in archy.
    required_violations: tuple[ReachViolation, ...] = ()
    passed: bool
    # How much of the declared roots the rules actually reach. Present on a PASS
    # too, deliberately: `passed=True` is exactly when an agent needs to know
    # whether the config could have said anything (#362). Without it, a config
    # governing 14% of edges is indistinguishable from a clean codebase.
    coverage: LayerCoverage | None = None
    # Why the gate failed, on the wire. `passed=false` with an empty
    # `violations` list is not actionable on its own, and an agent correcting
    # its own output needs the reason, not just the verdict.
    presence_fails: bool = False
    min_layers_present: int | None = None
    # Namespace directories imports point at that no root names (#586); passed=true
    # next to one is a verdict over a graph that was never joined.
    namespace_gaps: tuple[NamespaceGap, ...] = ()
    # `exclude:` entries that name no directory, so they left nothing out (#1577).
    unmatched_excludes: tuple[str, ...] = ()
    # Directories the scan could not list (#1032); a pass does not cover them.
    unreadable_dirs: tuple[str, ...] = ()
    # Files that did not parse cleanly (#1187); edges from them may be missing.
    unparsed_files: tuple[str, ...] = ()
    # Nested only when archy_check(contracts=True) additionally runs
    # import-linter (#268): the transitive contract results that used to be the
    # separate archy_contracts tool. None when contracts were not requested.
    contracts: ContractsPayload | None = None
    # 🔴 WHAT THIS RUN ACTUALLY LOOKED AT, because `passed=true` alone does not
    # say (#343). `archy check` sees DIRECT edges; a `store -> common -> api`
    # chain passes it and fails `contracts`. An agent receiving passed=true
    # could not distinguish "checked transitively and clean" from "never
    # looked", on exactly the case archy claims as its differentiator. The CLI
    # got the qualified verdict in v0.45/v0.46 and this surface did not, which
    # is the three-surfaces defect AGENTS.md warns about, on the surface agents
    # actually call.
    transitive_checked: bool = False
    # Why passed=true does not prove the `forbid` rules hold, phrased for a
    # caller of this tool rather than a reader of the CLI. None when the
    # question does not arise: a concrete violation already found, coverage
    # complete enough to prove the absence, or only other rule types declared.
    # A config with no rule at all carries that reason even with full coverage.
    transitive_unverified_reason: str | None = None


class CheckErrorPayload(BaseModel):
    """Tier-3 in-band advisory for archy_check: no `archy.yaml` was found.

    A recoverable precondition (the agent can create a config or pass
    config_path), not a usage error -- so it returns in-band (`isError:false`)
    like DiffErrorPayload / DSMErrorPayload rather than raising. A *malformed*
    config is different: that raises (tier-2 `isError:true`) because the config
    is broken and the agent cannot recover by retrying. See the "Error model"
    section of the `archy.mcp` module docstring.
    """

    model_config = ConfigDict(frozen=True)

    error: str


class BriefPayload(BaseModel):
    """What to know before touching an unfamiliar repository, in one call.

    Top-level field names match `archy brief --format json`, so the two surfaces
    cannot drift apart on the handoff (#427). Nested shapes follow the MCP models,
    as they already do between `archy check` and `archy_check`.
    """

    model_config = ConfigDict(frozen=True)

    conventions: RankedConventions
    # None when there is no usable archy.yaml: brief tolerates a missing or
    # malformed config and still reports, where `archy_check` cannot.
    coverage: LayerCoverage | None = None
    # A discovered config failed coverage validation; absent/valid configs have no error.
    coverage_error: str | None = None
    # Nested only when archy_brief(contracts=True) ran import-linter.
    contracts: ContractsPayload | None = None
    # What this run actually looked at; `passed`-style silence would hide that
    # brief never runs the direct pass (#343).
    transitive_checked: bool = False
    transitive_unverified_reason: str | None = None
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class BriefLayer(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    patterns: tuple[str, ...]
    # Every third-party package: `patterns` is empty for it.
    external: bool = False


class ForbiddenEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    from_layer: str
    to_layer: str
    reason: str = ""


class RequiredReach(BaseModel):
    """A declared `required:` rule, as stated in archy.yaml.

    `reason` is carried because the rule is a runtime fact the graph cannot
    explain: "commands.** must reach the model registry" is enforceable, but
    only the author can say it is about SQLAlchemy mapper configuration. An
    agent told the rule without the reason will satisfy it by the cheapest edge
    it can find, which may not be the one the constraint was about.
    """

    model_config = ConfigDict(frozen=True)

    source: str
    must_reach: str
    reason: str = ""
    # Set only when `source` is "@entrypoints": the pattern the derived
    # entrypoints are narrowed to.
    within: str | None = None


class LoadBearingModule(BaseModel):
    model_config = ConfigDict(frozen=True)

    module: str
    edit_risk: float = Field(description=_EDIT_RISK)


class InvariantBrief(BaseModel):
    """Constraints to hand a stateless agent up front, before its first edit.

    A recombination of data the snapshot already computes, surfaced at
    session start so the agent is *told the rules in advance* (prevention)
    instead of only after a check fails (correction): the declared layers
    and the forbidden edges between them, whether the graph is currently
    acyclic, the baseline score per axis, and the top load-bearing modules
    (highest `edit_risk`) to treat as high-blast-radius. No new analysis.
    """

    model_config = ConfigDict(frozen=True)

    layers: tuple[BriefLayer, ...]
    forbidden_edges: tuple[ForbiddenEdge, ...]
    # Declared required-reach rules. Prevention is the whole point of this
    # object, and this is the one constraint class an agent cannot infer by
    # reading the code: a missing import looks like nothing at all.
    required_reach: tuple[RequiredReach, ...] = ()
    acyclic: bool
    overall: float = Field(description=_OVERALL)
    components: ScoreComponents
    load_bearing: tuple[LoadBearingModule, ...]


class SnapshotPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    score: Score
    cycles: tuple[Cycle, ...]
    violations: tuple[Violation, ...]
    sdp_violations: tuple[SdpViolation, ...] = ()
    # False means no SDP check ran, so an empty `sdp_violations` says nothing.
    sdp_enabled: bool = False
    required_violations: tuple[ReachViolation, ...] = ()
    baseline_path: str
    invariant_brief: InvariantBrief
    # Files that did not parse cleanly, so their edges may be missing (#1329).
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def modules_scanned(self) -> int:
        return self.score.inputs.module_count

    @computed_field  # type: ignore[prop-decorator]
    @property
    def note(self) -> str | None:
        return VACUOUS_SCORE_NOTE if self.modules_scanned == 0 else None


class DiffErrorPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    error: str


class TrendRowScore(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall: float = Field(description=_OVERALL)
    modularity: float
    acyclicity: float
    depth: float
    equality: float
    # Optional: rows written by archy < 0.20 don't have a complexity axis.
    complexity: float | None = None


class TrendRowInputs(BaseModel):
    model_config = ConfigDict(frozen=True)

    module_count: int
    edge_count: int
    cycle_count: int
    tangle_ratio: float
    max_depth: int
    community_count: int


class TrendRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: str
    commit: str | None
    branch: str | None
    committed_at: str | None = None
    internal_only: bool | None = None
    archy_version: str | None = None
    score: TrendRowScore
    inputs: TrendRowInputs


class TrendPage(BaseModel):
    """`archy_score(view="history")`: the newest rows, and how many are recorded."""

    model_config = ConfigDict(frozen=True)

    rows: tuple[TrendRow, ...]
    total: int


class GraphNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    external: bool
    path: str | None = None
    is_package: bool | None = None
    opaque_imports: tuple[OpaqueImport, ...] = ()
    instability: float | None = Field(None, description=_INSTABILITY)
    propagation_cost: float | None = Field(None, description=_PROPAGATION)
    edit_risk: float | None = Field(None, description=_EDIT_RISK)
    # Cyclomatic complexity of the module's functions; None on an external node.
    function_count: int | None = None
    cc_sum: int | None = None
    cc_max: int | None = None
    cc_mean: float | None = None


class GraphEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    is_relative: bool
    lines: tuple[int, ...]
    # What the edge is made of (#1205): `import`, `call` or both, the lines of its
    # call sites, and whether every import behind it sits under TYPE_CHECKING.
    # A call-only edge has no `lines`, so these are the only place its line is.
    kinds: tuple[str, ...] = ()
    call_lines: tuple[int, ...] = ()
    type_checking_only: bool = False
    # Every import behind the edge is inside a function or a PEP 810 `lazy
    # import`, so it does not run while modules load; how many calls it carries.
    deferred: bool = False
    call_count: int = 0
    # The names the link takes from `target`, None when unknown (#1720). Sent only
    # with `include_names`: by default both views were over the size budget with
    # them. Without it the key is left out, since a null would claim they are
    # unknown.
    names: tuple[str, ...] | None = None

    @model_serializer(mode="wrap")
    def _leave_out_unset_names(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        if "names" not in self.model_fields_set:
            del data["names"]
        return data


class GraphPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    root: str | None
    parse_errors: tuple[str, ...]
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    unresolved: tuple[str, ...] = ()
    unresolved_hints: tuple[UnresolvedHint, ...] = ()


class GraphTooLargePayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    error: str
    node_count: int
    max_nodes: int
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class GraphSummaryEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    module: str
    value: float
    instability: float | None = Field(None, description=_INSTABILITY)
    propagation_cost: float | None = Field(None, description=_PROPAGATION)
    edit_risk: float | None = Field(None, description=_EDIT_RISK)


class GraphSummaryPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    module_count: int
    internal_edge_count: int
    external_edge_count: int
    parse_errors: tuple[str, ...]
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    top_fan_in: tuple[GraphSummaryEntry, ...]
    top_fan_out: tuple[GraphSummaryEntry, ...]
    top_pagerank: tuple[GraphSummaryEntry, ...]
    top_edit_risk: tuple[GraphSummaryEntry, ...]
    external_deps: tuple[GraphSummaryEntry, ...]


class RefactorPriorityEntry(BaseModel):
    """One priority; `cc_sum`, `churn` and `hotspot_score` are None for the structural-only lens."""

    model_config = ConfigDict(frozen=True)

    module: str
    path: str | None
    lenses: tuple[str, ...]
    priority: float = Field(description=_PRIORITY)
    cc_sum: int | None
    churn: int | None
    hotspot_score: int | None
    edit_risk: float = Field(description=_EDIT_RISK)
    propagation_cost: float = Field(description=_PROPAGATION)
    instability: float = Field(description=_INSTABILITY)
    fan_in: int
    rationale: str


class WhatToRefactorPayload(BaseModel):
    """Fused refactor-priority ranking (CC x churn hotspots + edit-risk).

    `total` is the full candidate count; `shown` is the returned slice. An
    empty `priorities` with a `note` is a meaningful answer: nothing is both
    complex and churned and nothing is central+fragile above `min_risk`, so
    there is genuinely nothing to prioritize. `git_available` is False when
    the project is not under git (or has no commits yet) - the behavioral
    lens is then skipped and the ranking is structural-only. It is None for
    lens='structural': git history was not consulted, and each entry's
    `cc_sum`, `churn` and `hotspot_score` are None rather than measured
    zeros.

    With `function_file` set (#902) the ranking is of that file's functions:
    `functions` holds them, `priorities` is empty, `total` and `shown` count
    functions, and `note` states the basis (cyclomatic x blame commits). `since`,
    `lens` and `min_risk` do not apply to it."""

    model_config = ConfigDict(frozen=True)

    since: str | None
    min_risk: float
    git_available: bool | None
    total: int
    shown: int
    priorities: tuple[RefactorPriorityEntry, ...]
    # None for the per-function mode, which does not scan the project.
    modules_scanned: int | None = None
    note: str | None = None
    # True when the clone is shallow, so churn is truncated (#756). Plain field, not a
    # property: FastMCP sends model_dump(), which drops properties.
    shallow_history: bool = False
    function_file: str | None = None
    functions: tuple[FunctionHotspot, ...] = ()
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class DSMErrorPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    error: str


class DSMTooLargePayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    error: str
    cell_count: int
    max_cells: int
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class DuplicateGroupSummary(BaseModel):
    """Concise (response_format='summary') form of a duplicate cluster: the
    ranking fields plus one sample member, without the full member list."""

    model_config = ConfigDict(frozen=True)

    shape_hash: str
    size: int
    member_count: int
    redundancy: int
    category: str
    variant_reason: str | None
    exact: bool
    similarity: float | None
    sample: str


class DuplicatesPayload(BaseModel):
    """Two-tier duplicate-cluster result (issue #133/#242), plus an optional
    Type-3 tier (#246).

    `duplicates` is the primary "likely duplicate" tier (investigate these);
    `variants` is the demoted "likely-intentional" tier (same-class siblings,
    boilerplate, and test/vendored/independent copies - see `variant_reason`).
    `near_miss` is the opt-in (`co_change` unrelated; `near_miss=True`) Type-3
    tier: gapped clones found by token overlap, each with a `similarity`, LOWER
    confidence. A near-miss group also lists the exact copies of what it matched,
    so its members can appear in the other two tiers. `total` / `variant_total` /
    `near_total` count each tier; `shown` is how many of the primary tier are
    returned (capped by `top_n`).
    `near_truncated` means the near-miss pass stopped early: clusters may be
    missing, partial or split, so `near_total` is not a count, a `similarity` may
    read high, and `note` says so.
    An empty
    `duplicates` with a `note` is a real answer. Advisory only, never a score
    axis; refactorability is a semantic call (see the tool description).
    """

    model_config = ConfigDict(frozen=True)

    min_nodes: int
    modules_scanned: int
    total: int
    exact_total: int
    variant_total: int
    near_total: int
    shown: int
    duplicated_functions: int
    duplicates: tuple[DuplicateGroupSummary | DuplicateGroup, ...]
    variants: tuple[DuplicateGroupSummary | DuplicateGroup, ...]
    near_miss: tuple[DuplicateGroupSummary | DuplicateGroup, ...]
    # The near-miss pass stopped at its budget: the near-miss tier is incomplete.
    near_truncated: bool = False
    note: str | None
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class HealthPayload(HealthReport):
    """Per-function smells (#871): the `archy health` report, as the tool returns it.

    `findings` lists every function or file over a threshold, each with the smell, the
    measured `value`, the `threshold` and a `reason`. `files`
    holds each scanned file's code lines and finding count; `findings_per_kloc` is
    the LoC-weighted project number. `skipped` names files that could not be read
    or parsed, which are left out of every total and never counted as clean.
    `notes` says what the Complex Method figure is and what the report leaves
    out (test files), and names
    any `# archy: disable=<smell>` comment that suppresses nothing. `suppressed`
    lists the findings such a comment turned off, in full, and `suppressed_total`
    counts them; neither is in any other total. With `churn`, each file carries
    its `commits` and `findings_per_commit` is the churn-weighted number; both
    are null without it. Advisory only, never a score axis.
    """
