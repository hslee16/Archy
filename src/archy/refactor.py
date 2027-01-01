"""Fused refactor-priority ranking: hotspots x edit-risk in one list.

archy already ships two refactor-priority signals, exposed as the two lenses of
one tool:

* ``lens="behavioral"`` is *behavioral* - cyclomatic complexity x git churn
  (Tornhill / CodeScene's "Code Red"). It answers "where is the
  refactoring leverage?" and needs git history.
* ``lens="structural"`` is *structural* - the ``edit_risk`` composite
  (geometric mean of propagation cost, normalized fan-in, and instability).
  It answers "is this edit dangerous?" and needs no git.

An agent asked "what should I clean up first?" would otherwise have to call
both and merge them by hand. ``compute_refactor_priorities`` does that fusion:
it gathers candidates from both lenses, ranks them by a fused priority,
and attaches a one-line rationale naming which lenses fired and why.

This is pure aggregation over the two existing primitives - no new
analysis. It deliberately does **not** invent a cross-project absolute
"refactor score": the ``priority`` field is a within-project normalized
blend, useful only for ordering this project's candidates: the hotspot score
over the project's largest, plus the edit risk over the larger of the
project's largest and ``RISK_SCALE_FLOOR``, summed. Each row also carries the
raw component signals so the caller can see the absolute numbers.

Because the two normalized lens scores are *summed*, a module flagged by
both lenses earns a contribution from each, so all else equal it outranks
a comparable single-lens module. It is **not** a strict tier, though: a
dominant single-lens signal can still rank first - a file that churns
constantly and is highly complex but sits at the leaves of the import
graph (``edit_risk`` near zero) is genuinely the highest-leverage refactor
target and should beat a small module that merely happens to score on both
lenses. The sum captures "worth refactoring *and* dangerous to touch"
without burying a giant hotspot under trivial both-lens modules.

The honest-null case is load-bearing. The candidate set is empty when
*nothing* qualifies: no file is both complex and frequently changed
(behavioral lens), and no module clears the ``min_risk`` floor on the
structural lens. That is a real answer for the two lenses' coverage - a
small, young, or structurally clean project has nothing for these signals
to prioritize - so the function returns an empty list rather than
manufacturing a phantom #1 by rank-normalizing a set of near-zero values.
"Empty" is scoped to what the two lenses can see, not a claim that the
code is perfect: the structural lens inherits ``edit_risk``'s deliberate
blind spot for stable load-bearing sinks (instability 0 -> composite 0),
which the behavioral lens only catches once such a module starts churning.

The ``min_risk`` floor is what makes the structural side capable of being
empty; ``edit_risk`` is an absolute [0, 1] composite, so an absolute floor
is meaningful where a pure percentile would always leave a top entry. The
default of ``0.15`` is a conservative heuristic, not a cross-project
constant with absolute meaning: it trims the long tail of barely-registering
modules on a typical project, but dense graphs push many modules above it
(``top_n`` then caps the list) while very clean or small graphs may leave
it empty. Tune it per call when a project's risk distribution warrants it.

archy:owns        RefactorPriority, compute_refactor_priorities
archy:mirrored-by compute_refactor_priorities -> archy.cli_git, archy.mcp_runs_git
"""

from __future__ import annotations

from typing import NamedTuple

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.hotspots import Hotspot, compute_hotspots
from archy.instability import compute_instability, without_self_imports
from archy.reach import compute_propagation_cost
from archy.risk import compute_edit_risk

#: Default structural floor: a module must clear this ``edit_risk`` to be
#: surfaced on the structural lens. See the module docstring for the
#: rationale; overridable per call.
DEFAULT_MIN_RISK = 0.15
# A risk that is exactly 0.4 can compute as 0.39999999999999997.
_RISK_SLACK = 1e-9

#: Behavioral floor: a module carries the ``hotspot`` lens only when its
#: CC x churn score is at least this share of the project's maximum. Chosen
#: from the distribution on archy and eight bench projects (#880): the median
#: row sits under 3% of the maximum, and 5% labels 4-22 modules per project.
HOTSPOT_LABEL_FLOOR = 0.05
# The least an edit risk is divided by in the ordering blend (see `_gather_signals`).
RISK_SCALE_FLOOR = 0.5


class RefactorPriority(BaseModel):
    """One ranked refactor candidate, fused across both lenses.

    ``lenses`` names which signal(s) flagged the module: ``"hotspot"``
    (behavioral CC x churn), ``"edit_risk"`` (structural central+fragile),
    both, or neither for a row below both floors. ``priority`` is the
    within-project ordering blend (sum of the two lens scores each
    scaled by the project maximum, edit risk by no less than
    ``RISK_SCALE_FLOOR``, so it ranges
    from 0 to 2, and a module that tops both lenses reaches 2 only when the
    largest edit risk is at least the floor); it is not comparable
    across projects, and a module strong on a single lens can outscore one
    that is weak on both lenses. The component fields carry the raw absolute
    signals.
    """

    model_config = ConfigDict(frozen=True)

    module: str
    path: str | None
    lenses: tuple[str, ...]
    priority: float
    # Raw behavioral signal (CC x churn), retained below the labeling floor.
    # Zero when there is no hotspot row or git history is unavailable.
    cc_sum: int
    churn: int
    hotspot_score: int
    # Structural lens (edit-risk composite and its three terms).
    edit_risk: float
    propagation_cost: float
    instability: float
    fan_in: int
    rationale: str


def _rationale(
    lenses: tuple[str, ...],
    *,
    cc_sum: int,
    churn: int | None,
    edit_risk: float,
) -> str:
    """One-line judge-role explanation of why a module ranks where it does.

    `churn` is None when the churn lens did not run, so no row claims it found the file quiet.
    """
    if "hotspot" in lenses and "edit_risk" in lenses:
        return (
            f"Both a complexity x churn hotspot (cc_sum={cc_sum}, churn={churn}) "
            f"and a high edit-risk module (risk={edit_risk:.2f}: central and "
            "fragile). Refactoring here cuts the most active and the most "
            "dangerous surface at once - prioritize it."
        )
    if "hotspot" in lenses:
        return (
            f"A complexity x churn hotspot (cc_sum={cc_sum}, churn={churn}) but "
            f"low structural edit-risk (risk={edit_risk:.2f}). Refactor for "
            "maintainability; regression danger is contained."
        )
    if "edit_risk" not in lenses:
        return (
            "Below both labeling floors; retained for its relative priority "
            "from the raw complexity x churn and structural signals."
        )
    if churn is None:
        return (
            f"High edit-risk (risk={edit_risk:.2f}: central and fragile). The churn "
            "lens did not run (no usable git history for this window), so how often "
            "the file changes is unknown - reduce its coupling."
        )
    return (
        f"High edit-risk (risk={edit_risk:.2f}: central and fragile) but not a "
        "churn hotspot. Edits here are dangerous out of proportion to how often "
        "the file changes - reduce its coupling before it becomes an active "
        "hotspot."
    )


class _Signals(NamedTuple):
    """Everything a priority row is read from, computed once per ranking."""

    hotspots: dict[str, Hotspot]
    edit_risk: dict[str, float]
    instability: dict[str, float]
    propagation_cost: dict[str, float]
    coupling: nx.DiGraph
    graph: nx.DiGraph
    risky: set[str]
    candidates: set[str]
    max_hotspot: int
    risk_scale: float


def _gather_signals(
    graph: nx.DiGraph, churn: dict[str, int] | None, *, min_risk: float
) -> _Signals:
    """Run both lenses over `graph` and settle which modules are candidates."""
    # Keep every positive CC x churn row for ranking; labeling has its own floor.
    hotspots = compute_hotspots(graph, churn=churn) if churn is not None else []
    hotspot_by_module = {h.module: h for h in hotspots}

    # Structural lens. Compute the composite plus its three terms so each row
    # can show *why* it ranks. Self-import edges are read out first so a module
    # that only imports itself is not its own importer.
    coupling = without_self_imports(graph)
    edit_risk = compute_edit_risk(coupling)
    instability = compute_instability(coupling)
    _, propagation_cost = compute_propagation_cost(coupling)

    # Candidate set stays independent of the hotspot labeling floor so low
    # behavioral scores keep their position in the fused ranking.
    risky = {m for m, r in edit_risk.items() if r >= min_risk - _RISK_SLACK}
    candidates = set(hotspot_by_module) | risky

    # What each lens is divided by in the ordering blend. Edit risk is already
    # absolute, so a project whose largest is small is not stretched up to 1:
    # that made one module reaching `min_risk` jump every priority (#1912).
    return _Signals(
        hotspots=hotspot_by_module,
        edit_risk=edit_risk,
        instability=instability,
        propagation_cost=propagation_cost,
        coupling=coupling,
        graph=graph,
        risky=risky,
        candidates=candidates,
        max_hotspot=max((h.score for h in hotspots), default=0),
        risk_scale=max(RISK_SCALE_FLOOR, *edit_risk.values()) if edit_risk else RISK_SCALE_FLOOR,
    )


def _priority_row(module: str, signals: _Signals, *, churn_measured: bool) -> RefactorPriority:
    """One candidate's row: its lenses, blended priority, terms and rationale."""
    hs = signals.hotspots.get(module)
    risk = signals.edit_risk.get(module, 0.0)

    lenses: list[str] = []
    if hs is not None and hs.score >= signals.max_hotspot * HOTSPOT_LABEL_FLOOR:
        lenses.append("hotspot")
    if module in signals.risky:
        lenses.append("edit_risk")

    norm_h = (hs.score / signals.max_hotspot) if (hs and signals.max_hotspot) else 0.0
    norm_r = risk / signals.risk_scale

    # Path: prefer the hotspot row's path, else the graph node attribute.
    path = hs.path if hs is not None else signals.graph.nodes.get(module, {}).get("path")

    cc_sum = hs.cc_sum if hs is not None else 0
    churn_n = hs.churn if hs is not None else 0
    return RefactorPriority(
        module=module,
        path=str(path) if path else None,
        lenses=tuple(lenses),
        priority=norm_h + norm_r,
        cc_sum=cc_sum,
        churn=churn_n,
        hotspot_score=hs.score if hs is not None else 0,
        edit_risk=risk,
        propagation_cost=signals.propagation_cost.get(module, 0.0),
        instability=signals.instability.get(module, 0.0),
        fan_in=_internal_fan_in(signals.coupling, module),
        rationale=_rationale(
            tuple(lenses),
            cc_sum=cc_sum,
            churn=churn_n if churn_measured else None,
            edit_risk=risk,
        ),
    )


def _internal_fan_in(coupling: nx.DiGraph, module: str) -> int:
    """How many of the project's own modules import `module`."""
    return sum(1 for p in coupling.predecessors(module) if not coupling.nodes[p].get("external"))


def compute_refactor_priorities(
    graph: nx.DiGraph,
    *,
    churn: dict[str, int] | None,
    min_risk: float = DEFAULT_MIN_RISK,
    churn_window_empty: bool = False,
) -> list[RefactorPriority]:
    """Fuse hotspots and edit-risk into one ranked refactor-priority list.

    ``churn`` is the per-file commit count from :func:`archy.gitlog.git_churn`
    (pass ``None`` when the project is not under git: the behavioral lens cannot
    be computed, so only the rows the structural lens fired on come back).
    ``min_risk`` is the structural floor below which a module is not surfaced on
    the edit-risk lens. ``churn_window_empty`` says ``churn`` came from a
    ``--since`` window that held no commits: the churn lens was not evaluated, so
    no row claims it found the file quiet (#1215).

    The hotspot label requires a CC x churn score of at least
    ``HOTSPOT_LABEL_FLOOR`` (5%) of the project's maximum (inclusive). This
    relative cut trims the weak tail without imposing a fixed quota or
    splitting ties. It is not an absolute quality threshold: a small project
    still labels its largest signal.
    Below this floor, rows retain their raw scores, normalized contribution,
    and rank, but lose the hotspot lens and its rationale sentence. A row below
    both labeling floors has no lenses and a neutral rationale.

    Returns the full ranked candidate list (callers cap with their own
    ``top_n``). An **empty list** is a meaningful result: nothing is both
    complex and churned, and nothing clears ``min_risk`` - there is genuinely
    nothing to prioritize.
    """
    signals = _gather_signals(graph, churn, min_risk=min_risk)
    churn_measured = churn is not None and not churn_window_empty
    rows = [
        _priority_row(module, signals, churn_measured=churn_measured)
        for module in signals.candidates
    ]

    # Highest fused priority first; break ties by raw edit_risk (structural
    # danger is the tie-breaker that matters most to an editing agent), then
    # by hotspot score, then qualname for stable output.
    rows.sort(key=lambda r: (-r.priority, -r.edit_risk, -r.hotspot_score, r.module))
    return rows
