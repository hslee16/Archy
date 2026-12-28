"""The study pre-registered in docs/research/DEPTH_CYCLES_PREREG.md (#2083).

Run every stage, resuming whatever is already on disk:

    uv run python bench/depth_cycles.py run

State is in bench/cache/depth_cycles/ (gitignored); delete it to start over. Each
clone, scan and measurement is one unit with its own time limit. The stages are
clone, scan, g1, g2 and g4; `run` then writes
docs/research/DEPTH_CYCLES_RESULT.md from the files they left.

archy:owns        back_imports, clone, corpus, g1_run, g2, g4, generated_graph, label,
                  machine, main, random_imports, rises, run, scan
archy:gates       non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import platform
import random
import signal
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import networkx as nx  # type: ignore[import-untyped]
from _common import CloneFailure, checkout_pin, load_manifest
from depth_cycles_candidates import (
    MEASURES,
    realisable,
    size_weighted,
)

from archy.graph import build_graph
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.score import compute_score

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE = REPO_ROOT / "bench" / "cache" / "depth_cycles"
RESULT = REPO_ROOT / "docs" / "research" / "DEPTH_CYCLES_RESULT.md"
ARCHY_PIN = "64dba540"


def random_imports(names: list[str], graph: nx.DiGraph, count: int, rng: random.Random) -> list:
    """Up to `count` distinct imports between `names` that `graph` does not have."""
    size = len(names)
    members = set(names)
    free = size * (size - 1) - sum(1 for u, v in graph.edges(names) if v in members and u != v)
    chosen: dict[tuple[str, str], None] = {}
    while len(chosen) < min(count, free):
        u, v = rng.sample(names, 2)
        if not graph.has_edge(u, v):
            chosen[u, v] = None
    return list(chosen)


def back_imports(chain: Iterable[str], graph: nx.DiGraph, rng: random.Random) -> list:
    """Imports from a later module of `chain` to an earlier one, at most 200."""
    order = list(chain)
    missing = [
        (order[j], order[i])
        for j in range(len(order))
        for i in range(j)
        if not graph.has_edge(order[j], order[i])
    ]
    return rng.sample(missing, 200) if len(missing) > 200 else missing


def rises(graph: nx.DiGraph, measure: Callable[[nx.DiGraph], int], imports: list) -> dict:
    """How many of `imports`, added one at a time, raise the depth score."""
    base = measure(graph)
    count, worst = 0, 0
    for u, v in imports:
        graph.add_edge(u, v)
        value = measure(graph)
        graph.remove_edge(u, v)
        if value < base:
            count += 1
            worst = max(worst, base - value)
    return {"base": base, "tried": len(imports), "rose": count, "worst_drop": worst}


def generated_graph() -> nx.DiGraph:
    """G4's graph: 10,000 modules, 50,000 imports, one 5,000-module cycle, seed 0.

    The cycle is a ring through 5,000 modules. The other 45,000 imports are drawn
    uniformly, and each one not wholly inside the ring is pointed along a random
    order, so nothing else can close a cycle.
    """
    rng = random.Random(0)
    modules = list(range(10_000))
    rng.shuffle(modules)
    ring, rest = modules[:5000], modules[5000:]
    order: list[object] = ["ring", *rest]
    rng.shuffle(order)
    place = {item: i for i, item in enumerate(order)}
    rank = {m: place["ring"] for m in ring} | {m: place[m] for m in rest}
    edges = dict.fromkeys(zip(ring, ring[1:] + ring[:1], strict=True))
    while len(edges) < 50_000:
        u, v = rng.sample(range(10_000), 2)
        if rank[u] > rank[v]:
            u, v = v, u
        edges[u, v] = None
    graph = nx.DiGraph()
    graph.add_nodes_from(f"m{i:05d}" for i in range(10_000))
    graph.add_edges_from((f"m{u:05d}", f"m{v:05d}") for u, v in edges)
    return graph


# --- stages -----------------------------------------------------------------


def corpus() -> list[dict]:
    """The manifest, with archy read at the pin the pre-registration names."""
    projects = []
    for project in load_manifest():
        if project["name"] == "archy":
            # Any other name would be read from the working tree.
            project = {**project, "name": "archy-pinned", "sha": ARCHY_PIN}
        projects.append(project)
    return projects


def label(project: dict) -> str:
    return "archy" if project["name"] == "archy-pinned" else project["name"]


def _write(path: Path, data: object) -> None:
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(data, sort_keys=True))
    partial.replace(path)


def clone(name: str) -> None:
    project = next(p for p in corpus() if label(p) == name)
    result = checkout_pin(project)
    if isinstance(result, CloneFailure):
        raise SystemExit(f"{name}: {result.reason}")
    (STATE / f"{name}.clone").write_text(str(result / project["src_dir"]))


def scan(name: str) -> None:
    project = next(p for p in corpus() if label(p) == name)
    root = Path((STATE / f"{name}.clone").read_text())
    ignored = DEFAULT_IGNORED_DIRS | frozenset(project.get("exclude", ()))
    graph = build_graph(root, ignored_dirs=ignored)
    graph.remove_nodes_from([n for n, d in graph.nodes(data=True) if d.get("external")])
    score = compute_score(graph, call_weighted=False)
    (STATE / f"{name}.pkl").write_bytes(pickle.dumps(graph))
    weighted, real = size_weighted(graph), realisable(graph)
    is_chain = len(set(real.chain)) == len(real.chain) == real.value + 1 and all(
        graph.has_edge(u, v) for u, v in zip(real.chain, real.chain[1:], strict=False)
    )
    _write(
        STATE / f"{name}.scan.json",
        {
            "modules": graph.number_of_nodes(),
            "max_depth": score.inputs.max_depth,
            "largest_cycle": max(map(len, nx.strongly_connected_components(graph)), default=0),
            "axes": {
                "modularity": score.modularity,
                "acyclicity": score.acyclicity,
                "depth": score.depth,
                "equality": score.equality,
                "complexity": score.complexity,
            },
            "overall": score.overall,
            "A": weighted.value,
            "A_components": [len(c) for c in weighted.components],
            "B": real.value,
            "B_is_chain": is_chain,
            "B_inside": real.inside,
        },
    )


def _graph(name: str) -> nx.DiGraph:
    # Written by `scan` above, never read from anywhere else.
    return pickle.loads((STATE / f"{name}.pkl").read_bytes())


def g1_run(seed: int, names: list[str]) -> None:
    rng = random.Random(seed)
    values = {}
    for name in names:
        graph = _graph(name)
        nodes, edges = list(graph.nodes(data=True)), list(graph.edges(data=True))
        rng.shuffle(nodes)
        rng.shuffle(edges)
        shuffled = nx.DiGraph()
        shuffled.add_nodes_from(nodes)
        shuffled.add_edges_from(edges)
        values[name] = {key: MEASURES[key](shuffled) for key in ("A", "B")}
    _write(STATE / f"g1.{seed}.json", values)


def g2(name: str, measure: str) -> None:
    graph = _graph(name)
    rng = random.Random(0)
    nodes = sorted(graph)
    largest = sorted(max(nx.strongly_connected_components(graph), key=lambda c: (len(c), min(c))))
    shared = random_imports(nodes, graph, 1000, rng)
    inside = random_imports(largest, graph, 200, rng) if len(largest) > 1 else []
    heaviest = size_weighted(graph).modules
    back = back_imports(heaviest, graph, random.Random(0))
    if measure == "B":
        own = back_imports(realisable(graph).chain, graph, random.Random(0))
        back = list(dict.fromkeys(back + own))
    value = MEASURES[measure]
    _write(
        STATE / f"g2.{measure}.{name}.json",
        {
            "random": rises(graph, value, shared),
            "cycle": rises(graph, value, inside),
            "back": rises(graph, value, back),
        },
    )


def g4(measure: str) -> None:
    graph = generated_graph()
    function = {"A": size_weighted, "B": realisable}[measure]
    times = []
    for _ in range(3):
        began = time.perf_counter()
        result = function(graph)
        times.append(time.perf_counter() - began)
    _write(
        STATE / f"g4.{measure}.json",
        {
            "seconds": times,
            "median": statistics.median(times),
            "value": result.value,
            "largest_cycle": max(map(len, nx.strongly_connected_components(graph))),
            "modules": graph.number_of_nodes(),
            "imports": graph.number_of_edges(),
        },
    )


def _unit(args: list[str], limit: int, seed: str = "0") -> str | None:
    """Run one stage of this script in its own process group; the failure, if any."""
    command = [sys.executable, str(Path(__file__).resolve()), *args]
    environment = {**os.environ, "PYTHONHASHSEED": seed}
    with subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
        start_new_session=True,
    ) as process:
        try:
            _, error = process.communicate(timeout=limit)
        except BaseException as stopped:
            os.killpg(process.pid, signal.SIGKILL)
            if not isinstance(stopped, subprocess.TimeoutExpired):
                raise
            return f"{' '.join(args)}: no result within {limit} seconds"
    if process.returncode == 0:
        return None
    return f"{' '.join(args)}: {error.strip().splitlines()[-1] if error.strip() else 'failed'}"


def _stage(units: list[tuple[list[str], Path]], limit: int, workers: int) -> None:
    todo = [args for args, done in units if not done.exists()]
    with ThreadPoolExecutor(workers) as pool:
        for args, failure in zip(todo, pool.map(lambda a: _unit(a, limit), todo), strict=True):
            print(failure or f"ok {' '.join(args)}", flush=True)


def run(workers: int) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    names = [label(p) for p in corpus()]
    scanned = _prepare(names, workers)
    _measure(scanned, workers)
    from depth_cycles_report import write_report

    write_report(STATE, RESULT, names, machine())


def _prepare(names: list[str], workers: int) -> list[str]:
    """Clone and scan; the projects there is a graph for."""
    _stage([(["clone", n], STATE / f"{n}.clone") for n in names], 3600, 4)
    cloned = [n for n in names if (STATE / f"{n}.clone").exists()]
    _stage([(["scan", n], STATE / f"{n}.scan.json") for n in cloned], 3600, workers)
    return [n for n in names if (STATE / f"{n}.scan.json").exists()]


def _measure(scanned: list[str], workers: int) -> None:
    """The units behind G1, G2 and G4."""
    # G4 is timed, so it runs before the pool that would compete with it.
    _stage([(["g4", m], STATE / f"g4.{m}.json") for m in ("A", "B")], 3600, 1)
    for seed in (1, 2, 3):
        if not (STATE / f"g1.{seed}.json").exists():
            print(_unit(["g1", str(seed)], 3600, str(seed)) or f"ok g1 {seed}", flush=True)
    units = [
        (["g2", n, m], STATE / f"g2.{m}.{n}.json") for m in ("today", "A", "B") for n in scanned
    ]
    _stage(units, 4 * 3600, workers)


def machine() -> str:
    command = ["sysctl", "-n", "machdep.cpu.brand_string"]
    try:
        brand = subprocess.run(command, capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return platform.platform()
    return f"{brand.stdout.strip()}, {platform.platform()}, Python {platform.python_version()}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["run", "clone", "scan", "g1", "g2", "g4"])
    parser.add_argument("args", nargs="*")
    parser.add_argument("--workers", type=int, default=5)
    given = parser.parse_args()
    if given.stage == "run":
        run(given.workers)
    elif given.stage == "clone":
        clone(*given.args)
    elif given.stage == "scan":
        scan(*given.args)
    elif given.stage == "g1":
        seed = int(given.args[0])
        g1_run(seed, [label(p) for p in corpus() if (STATE / f"{label(p)}.pkl").exists()])
    elif given.stage == "g2":
        g2(*given.args)
    else:
        g4(*given.args)


if __name__ == "__main__":
    main()
