"""Measure the #2092 candidates against docs/research/SCORE_ADDED_IMPORT_PREREG.md.

Candidate C takes equality over per-function complexity, candidate E drops it.
Neither term moves with an import, so each edit stores the raw axes once and both
candidates, and today's score, are derived from the row at report time.

    uv run python bench/score_added_import.py [--project NAME] [--workers N]
    uv run python bench/score_added_import_report.py

`run` needs the graphs and clones `bench/depth_cycles.py` caches. It appends one
ledger row per finished edit and resumes from the ledger.

archy:owns        absent_imports, axes_of, cycle_removals, function_equality,
                  ledger_rows, main, module_cyclomatic, overall, planned_edits,
                  reversed_imports, run, run_project, tangled
"""

from __future__ import annotations

import argparse
import json
import math
import pickle
import random
import sys
from collections.abc import Iterator
from itertools import islice
from multiprocessing import Pool
from pathlib import Path

import networkx as nx

from archy.complexity import compute_function_complexity
from archy.score import (
    _gini,
    compute_acyclicity,
    compute_complexity,
    compute_depth,
    compute_equality,
    compute_modularity,
)

BENCH = Path(__file__).resolve().parent
GRAPHS = BENCH / "cache" / "depth_cycles"
LEDGERS = BENCH / "cache" / "score_added_import"

SEED = 1
SAMPLE = 200
MIN_FUNCTIONS = 20
AXES = ("mod", "acy", "dep", "cpx")

Edit = tuple[str, str, str, str]
"""`(key, gate, source, target)`; source and target are empty where unused."""


def overall(axes: dict[str, float], candidate: str, eq_c: float) -> float:
    """The score of one row under `candidate`."""
    values = [axes[name] for name in AXES]
    if candidate != "E":
        values.append(axes["eq"] if candidate == "today" else eq_c)
    return math.prod(values) ** (1 / len(values))


def function_equality(cyclomatic: list[int]) -> float:
    """Candidate C's equality axis."""
    if len(cyclomatic) < MIN_FUNCTIONS:
        return 1.0
    return 1.0 - _gini(cyclomatic)


def module_cyclomatic(graph: nx.DiGraph) -> dict[str, list[int]]:
    """Per-module function complexities, checked against the graph's own roll-up."""
    found: dict[str, list[int]] = {}
    for name in sorted(graph):
        data = graph.nodes[name]
        if not data.get("function_count"):
            continue
        functions = compute_function_complexity(Path(data["path"]).read_bytes())
        values = [f.cyclomatic for f in functions]
        if (len(values), sum(values)) != (data["function_count"], data["cc_sum"]):
            raise ValueError(f"{name}: the checkout does not match the cached graph")
        found[name] = values
    return found


def axes_of(graph: nx.DiGraph, complexity: float) -> dict[str, float]:
    return {
        "mod": compute_modularity(graph)[0],
        "acy": compute_acyclicity(graph)[0],
        "dep": compute_depth(graph)[0],
        "eq": compute_equality(graph)[0],
        "cpx": complexity,
    }


def absent_imports(graph: nx.DiGraph, rng: random.Random) -> list[tuple[str, str]]:
    names = sorted(graph)
    possible = len(names) * (len(names) - 1) - sum(u != v for u, v in graph.edges)
    wanted = min(SAMPLE, possible)
    picked: dict[tuple[str, str], None] = {}
    while len(picked) < wanted:
        pair = (rng.choice(names), rng.choice(names))
        if pair[0] != pair[1] and not graph.has_edge(*pair):
            picked[pair] = None
    return list(picked)


def reversed_imports(graph: nx.DiGraph, rng: random.Random) -> list[tuple[str, str]]:
    found = sorted((v, u) for u, v in graph.edges if u != v and not graph.has_edge(v, u))
    rng.shuffle(found)
    return found[:SAMPLE]


def tangled(graph: nx.DiGraph) -> int:
    """How many modules sit in a cycle of two or more."""
    return sum(len(c) for c in nx.strongly_connected_components(graph) if len(c) > 1)


def _frees_a_module(graph: nx.DiGraph, members: set[str], edge: tuple[str, str]) -> bool:
    part = nx.DiGraph(graph.subgraph(members))
    part.remove_edge(*edge)
    return tangled(part) < len(members)


def cycle_removals(graph: nx.DiGraph, rng: random.Random) -> list[tuple[str, str]]:
    """Imports whose removal takes at least one module out of every cycle."""
    component = {
        name: members for members in nx.strongly_connected_components(graph) for name in members
    }
    inside = sorted((u, v) for u, v in graph.edges if u != v and v in component[u])
    rng.shuffle(inside)
    freeing = (e for e in inside if _frees_a_module(graph, component[e[0]], e))
    return list(islice(freeing, SAMPLE))


def planned_edits(graph: nx.DiGraph) -> list[Edit]:
    rng = random.Random(SEED)
    groups = [
        ("g1", "random", absent_imports(graph, rng)),
        ("g1", "back", reversed_imports(graph, rng)),
        ("g3", "removal", cycle_removals(graph, rng)),
    ]
    edits = [(f"{kind}:{u}>{v}", gate, u, v) for gate, kind, pairs in groups for u, v in pairs]
    return [("base", "base", "", ""), ("g2", "g2", "", ""), *edits]


_WORKER: dict[str, object] = {}


def _load(graph_path: str, complexity: float) -> None:
    _WORKER["graph"] = pickle.loads(Path(graph_path).read_bytes())
    _WORKER["complexity"] = complexity


def _measure(edit: Edit) -> dict[str, object]:
    key, gate, source, target = edit
    graph: nx.DiGraph = _WORKER["graph"]  # type: ignore[assignment]
    if gate != "base":
        graph = graph.copy()
    if gate == "g1":
        graph.add_edge(source, target)
    elif gate == "g3":
        graph.remove_edge(source, target)
    elif gate == "g2":
        graph.add_node("added_empty_module", external=False)
    row: dict[str, object] = {"key": key, "gate": gate, "status": "ok"}
    return row | axes_of(graph, float(_WORKER["complexity"]))  # type: ignore[arg-type]


def ledger_rows(path: Path) -> Iterator[dict]:
    """Finished rows; a torn last line is not one."""
    if not path.exists():
        return
    for line in path.read_text().splitlines(keepends=True):
        if line.endswith("\n"):
            yield json.loads(line)


def _append(path: Path, row: dict) -> None:
    with path.open("a") as handle:
        handle.write(json.dumps(row) + "\n")


def run_project(name: str, workers: int) -> None:
    graph_path = GRAPHS / f"{name}.pkl"
    graph = pickle.loads(graph_path.read_bytes())
    ledger = LEDGERS / f"{name}.jsonl"
    done = {row["key"] for row in ledger_rows(ledger) if row["status"] == "ok"}
    meta_path = LEDGERS / f"{name}.meta.json"
    if not meta_path.exists():
        modules = module_cyclomatic(graph)
        meta_path.write_text(json.dumps(modules))
    values = [v for module in json.loads(meta_path.read_text()).values() for v in module]
    mean = sum(values) / len(values) if values else 0.0
    todo = [e for e in planned_edits(graph) if e[0] not in done]
    print(f"{name}: {len(todo)} to measure, {len(done)} done", flush=True)
    if not todo:
        return
    setup = (str(graph_path), compute_complexity(mean, len(values)))
    with Pool(workers, initializer=_load, initargs=setup) as pool:
        for row in pool.imap_unordered(_measure, todo):
            _append(ledger, row)


def run(only: str | None, workers: int) -> int:
    LEDGERS.mkdir(parents=True, exist_ok=True)
    graphs = sorted(GRAPHS.glob("*.pkl"), key=lambda p: p.stat().st_size)
    failed = []
    for path in graphs:
        if only and path.stem != only:
            continue
        try:
            run_project(path.stem, workers)
        except Exception as error:  # one bad project must not end the run
            print(f"{path.stem}: FAILED {error!r}", flush=True)
            failed.append(path.stem)
    print(f"finished, failed: {failed or 'none'}", flush=True)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    return run(args.project, args.workers)


if __name__ == "__main__":
    sys.exit(main())
