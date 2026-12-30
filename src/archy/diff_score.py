"""The score and internal graph recorded together in a full snapshot.

Older snapshots may have only a score. A findings-only file has neither.

archy:owns        SnapshotEdges, score_fields, score_from_payload
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from archy.diff_wire import expect_dict, expect_float
from archy.score import Score, ScoreInputs, compute_complexity


class SnapshotEdges(BaseModel):
    """Directed edges in the scored graph, keyed by positions in Snapshot.modules.

    The sorted module list must match before comparing keys. Recording source:target
    (and :count for calls) keeps full snapshots from repeating long module names.
    """

    model_config = ConfigDict(frozen=True)

    imports: frozenset[str]
    calls: frozenset[str]

    @classmethod
    def of(cls, graph, modules: tuple[str, ...]) -> SnapshotEdges:
        index = {name: i for i, name in enumerate(modules)}
        imports = set()
        calls = set()
        for src, dst, data in graph.edges(data=True):
            if src not in index or dst not in index:
                continue
            edge = f"{index[src]}:{index[dst]}"
            # A call can share an import edge or reach a deeper module on its own.
            kinds = data.get("kinds") or ("import",)
            if "import" in kinds:
                imports.add(edge)
            if "call" in kinds:
                calls.add(f"{edge}:{data.get('call_count', 1)}")
        return cls(imports=frozenset(imports), calls=frozenset(calls))

    @classmethod
    def from_payload(cls, payload: dict[str, object]) -> SnapshotEdges | None:
        if "internal_edges" not in payload:
            return None
        return cls.model_validate(payload["internal_edges"])

    def only_added_imports(self, old: SnapshotEdges | None) -> bool:
        if old is None:
            return False
        return old.imports < self.imports and old.calls == self.calls


def score_fields(score: Score | None, edges: SnapshotEdges | None) -> dict[str, object]:
    if score is None:
        return {}
    fields: dict[str, object] = {"score": _score_to_dict(score)}
    if edges is not None:
        fields["internal_edges"] = {
            "imports": sorted(edges.imports),
            "calls": sorted(edges.calls),
        }
    return fields


def _score_to_dict(s: Score) -> dict[str, object]:
    return {
        "overall": s.overall,
        "components": {
            "modularity": s.modularity,
            "acyclicity": s.acyclicity,
            "depth": s.depth,
            "equality": s.equality,
            "complexity": s.complexity,
        },
        "inputs": s.inputs.model_dump(),
    }


def score_from_payload(payload: dict[str, object]) -> Score | None:
    raw_score = payload.get("score")
    if raw_score is None:
        return None
    score_dict = expect_dict(raw_score)
    components = expect_dict(score_dict["components"])
    raw_inputs = dict(expect_dict(score_dict["inputs"]))
    # tangle_ratio added post-tangle-ratio rollout; default for old snapshots.
    raw_inputs.setdefault("tangle_ratio", 0.0)
    # ScoreInputs.model_validate handles per-field type coercion and raises a
    # clear ValidationError if a key is missing or wrongly typed.
    inputs = ScoreInputs.model_validate(raw_inputs)
    # complexity (v0.20): re-derive from cc_mean / function_count on an old
    # snapshot rather than refusing to load. The components dict on a pre-v0.20
    # baseline.json doesn't carry the field; reconstructing it from inputs
    # keeps the diff loop working across the version boundary.
    if "complexity" in components:
        complexity = expect_float(components["complexity"])
    else:
        complexity = compute_complexity(inputs.cc_mean, inputs.function_count)
    return Score(
        overall=expect_float(score_dict["overall"]),
        modularity=expect_float(components["modularity"]),
        acyclicity=expect_float(components["acyclicity"]),
        depth=expect_float(components["depth"]),
        equality=expect_float(components["equality"]),
        complexity=complexity,
        inputs=inputs,
    )
