"""The measures, the sampling and the ledger of the added-import study (#2092)."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import networkx as nx
import pytest

from archy.score import compute_score

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import score_added_import as study  # ty: ignore[unresolved-import]  (added to sys.path above)
import score_added_import_report as report  # ty: ignore[unresolved-import]


def _graph_of(*edges: tuple[str, str]) -> nx.DiGraph:
    return nx.DiGraph(edges)


def test_today_matches_the_score_archy_reports() -> None:
    graph = _graph_of(("a", "b"), ("b", "c"), ("c", "a"), ("a", "d"))
    score = compute_score(graph, call_weighted=False)
    row = study.axes_of(graph, score.complexity)
    assert study.overall(row, "today", 0.0) == pytest.approx(score.overall)


def test_candidates_replace_or_drop_equality() -> None:
    """Hand-worked: four axes of 0.5 and an equality of 1/32 or 1/2."""
    row = {"mod": 0.5, "acy": 0.5, "dep": 0.5, "cpx": 0.5, "eq": 1 / 32}
    assert study.overall(row, "today", 0.5) == pytest.approx((0.5**4 / 32) ** 0.2)
    assert study.overall(row, "C", 0.5) == pytest.approx(0.5)
    assert study.overall(row, "E", 0.01) == pytest.approx(0.5)


def test_function_equality() -> None:
    """Nineteen ones and a 21: Gini = (20 - 1) * 20 / (20 * 40) = 0.475."""
    assert study.function_equality([1] * 19) == 1.0
    assert study.function_equality([2] * 20) == 1.0
    assert study.function_equality([1] * 19 + [21]) == pytest.approx(0.525)
    assert report.concentration_passes()


def test_added_imports_are_new_and_reversals_reverse() -> None:
    graph = _graph_of(("a", "b"), ("b", "c"), ("c", "b"), ("c", "d"))
    added = study.absent_imports(graph, random.Random(1))
    # 4 modules give 12 ordered pairs and 4 are taken.
    assert len(set(added)) == 8
    assert not any(graph.has_edge(u, v) or u == v for u, v in added)
    assert sorted(study.reversed_imports(graph, random.Random(1))) == [("b", "a"), ("d", "c")]


def test_cycle_removals_are_those_that_free_a_module() -> None:
    """In a <-> b -> c -> a the chord b -> a frees nothing; the other three do."""
    graph = _graph_of(("a", "b"), ("b", "a"), ("b", "c"), ("c", "a"), ("a", "d"))
    found = study.cycle_removals(graph, random.Random(1))
    assert sorted(found) == [("a", "b"), ("b", "c"), ("c", "a")]


def test_run_resumes_and_reports_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "m.py"
    source.write_text("def f(x):\n    if x:\n        return 1\n    return 2\n")
    graph = _graph_of(("a", "b"), ("b", "c"))
    graph.nodes["a"].update(path=str(source), function_count=1, cc_sum=2)
    graphs, ledgers = tmp_path / "graphs", tmp_path / "ledgers"
    graphs.mkdir()
    (graphs / "p.pkl").write_bytes(study.pickle.dumps(graph))
    monkeypatch.setattr(study, "GRAPHS", graphs)
    monkeypatch.setattr(study, "LEDGERS", ledgers)
    assert study.run(None, 1) == 0
    written = (ledgers / "p.jsonl").read_text()
    assert study.run(None, 1) == 0
    assert (ledgers / "p.jsonl").read_text() == written
    rows = [study.json.loads(line) for line in written.splitlines()]
    summary = report.project_summary(rows, {"a": [2]})
    # 3 modules give 6 ordered pairs, 2 are taken, and both imports can be reversed.
    assert summary["edits"] == 6
    assert summary["today"]["removals"] == 0


def test_self_imports_count_as_cycles() -> None:
    """Acyclicity counts a self-importer, so removing that import frees a module."""
    graph = _graph_of(("a", "a"), ("a", "b"))
    assert study.tangled(graph) == 1
    assert study.cycle_removals(graph, random.Random(1)) == [("a", "a")]


def test_the_report_judges_each_gate_and_names_what_ships() -> None:
    """Two projects, one rise in ten edits for today and none for C or E: G1 is 0% for both."""

    def project(eq_c: float, axis: float) -> dict:
        row = {"overall": 0.5, "g1": 0, "g1b": 0.0, "g2": 0.0, "g3": 1, "removals": 1}
        base = dict.fromkeys(study.AXES, axis)
        return {"eq_c": eq_c, "base": base, "edits": 10, "today": row, "C": row, "E": row}

    text = report.render({"low": project(0.2, 0.5), "high": project(0.6, 0.4)})
    # r = -1 between the new axis and every other one, so C fails G4 and E ships.
    assert "**Ships: E.** 2 projects, 20 added imports." in text
    assert "| G4 | r = -1.00 with mod: **FAIL** | n/a |" in text


def test_a_checkout_that_differs_from_the_graph_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "m.py"
    source.write_text("def f():\n    pass\n")
    graph = nx.DiGraph()
    graph.add_node("m", path=str(source), function_count=2, cc_sum=2)
    with pytest.raises(ValueError, match="does not match"):
        study.module_cyclomatic(graph)
