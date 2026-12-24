"""Check `score`'s longest chain against an independent recomputation (#1721).

This reads `archy graph` and `archy score` as serialized JSON and has its own
cycle collapse and longest path: nothing is imported from `archy.depth_chain`.
The one shared rule is what counts as a test file (`archy.path_kinds`).

    uv run python bench/depth_chain_oracle.py --repos /tmp/repos [--seed CLONES]
        [name ...]

`materialize` takes the `archy` entry from `origin/main`; to hold it at another
commit, unpack `git archive <sha>` into `REPOS/archy` first.

archy:owns        Dag, chain_facts, check, components, main, scans
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from edge_names_oracle import materialize
from run import load_manifest

from archy.path_kinds import is_test_path, project_relative_path


class _Tarjan:
    """Tarjan without recursion; a component comes after every one it reaches."""

    def __init__(self, succ: dict[str, list[str]]) -> None:
        self.succ = succ
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.on_stack: set[str] = set()
        self.work: list = []
        self.found: list[list[str]] = []

    def visit(self, root: str) -> None:
        if root in self.index:
            return
        self._open(root)
        while self.work:
            node, rest = self.work[-1]
            child = next(rest, None)
            if child is None:
                self._close(node)
            elif child not in self.index:
                self._open(child)
            elif child in self.on_stack:
                self.low[node] = min(self.low[node], self.index[child])

    def _open(self, node: str) -> None:
        self.index[node] = self.low[node] = len(self.index)
        self.stack.append(node)
        self.on_stack.add(node)
        self.work.append((node, iter(self.succ[node])))

    def _close(self, node: str) -> None:
        self.work.pop()
        if self.work:
            parent = self.work[-1][0]
            self.low[parent] = min(self.low[parent], self.low[node])
        if self.low[node] == self.index[node]:
            self._pop_component(node)

    def _pop_component(self, node: str) -> None:
        group: list[str] = []
        while not group or group[-1] != node:
            group.append(self.stack.pop())
            self.on_stack.discard(group[-1])
        self.found.append(group)


def components(nodes: list[str], succ: dict[str, list[str]]) -> list[list[str]]:
    search = _Tarjan(succ)
    for root in nodes:
        search.visit(root)
    return search.found


class Dag:
    def __init__(self, nodes: list[str], edges: set[tuple[str, str]]) -> None:
        succ: dict[str, list[str]] = {n: [] for n in nodes}
        for source, target in edges:
            succ[source].append(target)
        self.groups = components(nodes, succ)
        self.of = {n: i for i, group in enumerate(self.groups) for n in group}
        self.succ: list[set[int]] = [set() for _ in self.groups]
        for source, target in edges:
            a, b = self.of[source], self.of[target]
            if a != b:
                self.succ[a].add(b)

    def tails(self) -> list[int]:
        """Longest path from each component; index order is sinks first."""
        tail = [0] * len(self.groups)
        for i in range(len(self.groups)):
            tail[i] = max((tail[j] + 1 for j in self.succ[i]), default=0)
        return tail


def chain_facts(dag: Dag, in_test: list[bool]) -> tuple[int, int, int]:
    """(depth, chains that long, of which start in a test)."""
    tail = dag.tails()
    depth = max(tail, default=0)
    count = [0] * len(dag.groups)
    for i in range(len(dag.groups)):
        nexts = [j for j in dag.succ[i] if tail[j] + 1 == tail[i]]
        count[i] = sum(count[j] for j in nexts) if tail[i] else 1
    starts = [i for i in range(len(dag.groups)) if tail[i] == depth]
    return depth, sum(count[i] for i in starts), sum(count[i] for i in starts if in_test[i])


def check(graph: dict, chain: dict | None) -> list[str]:
    """Every way the reported chain disagrees with this file's own reading."""
    nodes = [n["id"] for n in graph["nodes"]]
    edges = {(e["source"], e["target"]) for e in graph["edges"]}
    root = Path(graph["root"])
    paths = {n["id"]: project_relative_path(n["path"], root) for n in graph["nodes"]}
    dag = Dag(nodes, edges)
    in_test = [all(is_test_path(paths[n]) for n in group) for group in dag.groups]
    depth, ties, test_ties = chain_facts(dag, in_test)
    if chain is None:
        return [] if depth == 0 else [f"no chain reported at depth {depth}"]
    wrong = [
        f"{name}: reported {got}, oracle {want}"
        for name, got, want in (
            ("depth", chain["depth"], depth),
            ("ties", chain["ties"], ties),
            ("test_rooted_ties", chain["test_rooted_ties"], test_ties),
        )
        if got != want
    ]
    wrong += _check_shown(dag, chain, edges, in_test)
    return wrong


def _check_shown(dag: Dag, chain: dict, edges: set, in_test: list[bool]) -> list[str]:
    groups = [dag.of[step["modules"][0]] for step in chain["steps"]]
    wrong = _check_steps(dag, chain, groups)
    wrong += _check_hops(dag, chain, edges, groups)
    if chain["test_rooted"] != in_test[groups[0]]:
        wrong.append("test_rooted is wrong for the shown chain")
    return wrong


def _check_steps(dag: Dag, chain: dict, groups: list[int]) -> list[str]:
    wrong = []
    if len(groups) != chain["depth"] + 1:
        wrong.append("the shown chain is not `depth` links long")
    if [len(dag.groups[g]) for g in groups] != [s["size"] for s in chain["steps"]]:
        wrong.append("a step's size is not its component's")
    return wrong


def _check_hops(dag: Dag, chain: dict, edges: set, groups: list[int]) -> list[str]:
    wrong = []
    for i, hop in enumerate(chain["hops"]):
        link = (hop["link"]["source"], hop["link"]["target"])
        if link not in edges or (dag.of[link[0]], dag.of[link[1]]) != (groups[i], groups[i + 1]):
            wrong.append(f"hop {link} does not join its two steps")
    return wrong


def _archy(*args: str) -> dict:
    command = [sys.executable, "-m", "archy.cli", *args, "--format", "json"]
    return json.loads(subprocess.run(command, capture_output=True, check=True, text=True).stdout)


def scans(proj: dict, tree: Path) -> dict[str, Path]:
    return (
        {"src": tree / proj["src_dir"], "root": tree} if proj["src_dir"] != "." else {"src": tree}
    )


def _scan(target: Path) -> tuple[dict, dict | None]:
    graph = _archy("graph", str(target), "--internal-only")
    return graph, _archy("score", str(target))["depth_chain"]


def _summary(chain: dict | None) -> str:
    if chain is None:
        return "no chain"
    return f"depth={chain['depth']} ties={chain['ties']} test_ties={chain['test_rooted_ties']}"


def _measure_scan(label: str, target: Path) -> bool | None:
    """Whether the scan disagrees with this file, or None if it could not be run."""
    try:
        graph, chain = _scan(target)
    except subprocess.CalledProcessError as exc:
        print(f"{label}: not measured: {exc.stderr[-300:]}", flush=True)
        return None
    wrong = check(graph, chain)
    print(f"{label}: {_summary(chain)} wrong={wrong}", flush=True)
    return bool(wrong)


def _measure(proj: dict, repos: Path, seed: Path | None) -> dict[str, bool | None]:
    """Each of a project's scans with its verdict; the project alone if it has no tree."""
    name = proj["name"]
    tree = materialize(proj, repos, seed)
    if tree is None:
        return {name: None}
    return {
        f"{name}/{scope}": _measure_scan(f"{name}/{scope}", target)
        for scope, target in scans(proj, tree).items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True)
    parser.add_argument("--seed", type=Path)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    args.repos.mkdir(parents=True, exist_ok=True)
    verdicts: dict[str, bool | None] = {}
    for proj in load_manifest():
        if not args.names or proj["name"] in args.names:
            verdicts |= _measure(proj, args.repos.resolve(), args.seed)
    skipped = [label for label, bad in verdicts.items() if bad is None]
    failed = sum(bool(bad) for bad in verdicts.values())
    print(f"scans={len(verdicts) - len(skipped)} failed={failed} not_measured={skipped}")
    return 1 if failed or skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())
