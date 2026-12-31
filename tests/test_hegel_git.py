"""Property tests for the git-backed metrics, checked against the history that was generated.

The oracle is a model of the repository built while the commits are written: which
logical file each commit touched, under which name, and which commit last wrote
each line. Nothing expected is read back from archy.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections import Counter
from contextlib import contextmanager
from itertools import combinations, permutations
from pathlib import Path
from unittest import mock

import networkx as nx
import pytest

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.coupling import compute_coupling, git_cochange
from archy.gitlog import changed_python_since, git_churn
from archy.hotspots import compute_function_hotspots, compute_hotspots
from tests.hegel_support import hegel_test

# Characters git C-quotes without `-z`, plus spaces and non-ASCII (#1628).
AWKWARD = ("", " ", '"', "\\", "\t", "\n", "'", " é", "{x}", "=> ", "#")
FOLDERS = ("", "pkg/", 'we"ird dir/', "uni é/")


@contextmanager
def _sandbox():
    """A throwaway directory that is also HOME, so no real git config or ignore file is read."""
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw).resolve()
        home = tmp / "home"
        home.mkdir()
        repo = tmp / "repo"
        repo.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(home)}):
            _git(repo, "init", "-q")
            _no_background_git(repo)
            yield repo


def _no_background_git(repo: Path) -> None:
    """Keep git from leaving a process behind that still writes into the repository.

    After a commit git may start `gc --auto` or `maintenance run --auto` detached. One
    still running when the sandbox is removed makes the removal fail with "Directory
    not empty" (#1780, seen once in 38 replays). The settings are the repository's
    own, so the git that archy runs in it reads them too.
    """
    for name, value in (
        ("gc.auto", "0"),
        ("gc.autoDetach", "false"),
        ("maintenance.auto", "false"),
    ):
        _git(repo, "config", name, value)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "--allow-empty", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


class Model:
    """The files that exist, and which logical file each commit touched."""

    def __init__(self) -> None:
        self.paths: dict[int, str] = {}  # live file id -> current path
        self.commits: list[set[int]] = []  # per commit: ids of the `.py` files touched
        self.names = 0

    def fresh_path(self, tc, ident: int, suffix: str = ".py") -> str:
        self.names += 1
        folder = tc.draw(gs.sampled_from(FOLDERS))
        mark = tc.draw(gs.sampled_from(AWKWARD))
        return f"{folder}f{ident}_{self.names}{mark}z{suffix}"


class _History:
    """The repository being written, the model of it, and the shapes drawn."""

    def __init__(self, tc, repo: Path, seen: Counter[str]) -> None:
        self.tc = tc
        self.repo = repo
        self.seen = seen
        self.model = Model()
        self.names_before: dict[int, list[str]] = {}
        self.ident = 0

    def commit(self, number: int) -> None:
        touched: set[int] = set()
        busy: set[int] = set()
        for _ in range(self.tc.draw(gs.integers(1, 4))):
            target = self._operation(number, busy)
            if target is None:
                continue
            busy.add(target)
            touched.add(target)
        _commit(self.repo, f"c{number}")
        self.model.commits.append(touched)

    def _operation(self, number: int, busy: set[int]) -> int | None:
        """One change before a commit; the id of the `.py` file it touched, if any."""
        idle = sorted(i for i in self.model.paths if i not in busy)
        kinds = ["create", "text"] + (["edit", "rename", "back", "delete"] if idle else [])
        kind = self.tc.draw(gs.sampled_from(kinds))
        if kind == "text":
            (self.repo / f"notes{number}_{len(busy)}.txt").write_text(f"{number}\n")
            self.seen["non_py"] += 1
            return None
        if kind == "create":
            target, path = self._create()
        else:
            target = self.tc.draw(gs.sampled_from(idle))
            path = self._change(kind, target, number)
        if any(c in path for c in '"\\\t\n'):
            self.seen["c_quoted_path"] += 1
        return target

    def _create(self) -> tuple[int, str]:
        self.ident += 1
        target = self.ident
        path = self.model.fresh_path(self.tc, target)
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_text("".join(f"# file {target} line {n}\n" for n in range(30)))
        self.model.paths[target] = path
        return target, path

    def _change(self, kind: str, target: int, number: int) -> str:
        """Edit, delete or rename `target`; the path it is left at (or was deleted from)."""
        path = self.model.paths[target]
        if kind == "edit":
            with (self.repo / path).open("a") as fh:
                fh.write(f"# commit {number}\n")
        elif kind == "delete":
            (self.repo / path).unlink()
            del self.model.paths[target]
        else:
            path = self._rename(kind, target, number)
        self.seen[kind] += 1
        return path

    def _rename(self, kind: str, target: int, number: int) -> str:
        path = self.model.paths[target]
        new = self._new_name(kind, target)
        (self.repo / new).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).rename(self.repo / new)
        if self.tc.draw(gs.booleans()):
            with (self.repo / new).open("a") as fh:
                fh.write(f"# moved in {number}\n")
            self.seen["renamed_and_edited"] += 1
        self.names_before.setdefault(target, []).append(path)
        self.model.paths[target] = new
        return new

    def _new_name(self, kind: str, target: int) -> str:
        history = self.names_before.get(target, [])
        if kind == "back" and history:
            self.seen["renamed_back"] += 1
            return history[0]
        new = self.model.fresh_path(self.tc, target)
        self.seen["renamed"] += 1
        return new


def _draw_history(tc, repo: Path, seen: Counter[str], *, max_commits: int = 6) -> Model:
    history = _History(tc, repo, seen)
    for number in range(tc.draw(gs.integers(2, max_commits))):
        history.commit(number)
    return history.model


def _assert_shapes(seen: Counter[str], *shapes: str) -> None:
    for shape in shapes:
        assert seen[shape], (shape, seen)


def _check_churn(tc, repo: Path, seen: Counter[str]) -> None:
    model = _draw_history(tc, repo, seen)
    since = None
    start = 0
    if tc.draw(gs.booleans()) and len(model.commits) > 1:
        start = tc.draw(gs.integers(1, len(model.commits) - 1))
        since = _git(repo, "rev-parse", f"HEAD~{len(model.commits) - start}").strip()
        seen["since"] += 1
    churn = git_churn(repo, since=since)
    assert churn is not None
    window = model.commits[start:]
    expected = {str(repo / path): _touches(window, ident) for ident, path in model.paths.items()}
    assert {p: churn.get(p, 0) for p in expected} == expected
    assert all(p.endswith(".py") for p in churn)


def _touches(commits: list[set[int]], ident: int) -> int:
    return sum(ident in c for c in commits)


def test_churn_counts_every_commit_of_a_file_across_renames_and_awkward_names() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=30)
    def run(tc) -> None:
        with _sandbox() as repo:
            _check_churn(tc, repo, seen)

    run()
    _assert_shapes(seen, "renamed", "renamed_back", "renamed_and_edited", "delete", "since")
    assert seen["c_quoted_path"] and seen["non_py"], seen


def _count_cochange(
    model: Model, live: dict[int, str], cap: int, seen: Counter[str]
) -> tuple[Counter[str], Counter[tuple[str, str]]]:
    """Per-file and per-pair commit counts over the commits no larger than `cap`."""
    counts: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    for commit in model.commits:
        if len(commit) > cap:
            seen["sweep_dropped"] += 1
            continue
        here = sorted(live[i] for i in commit if i in live)
        counts.update(here)
        pairs.update(combinations(here, 2))
        seen["pair"] += bool(len(here) > 1)
    return counts, pairs


def _assert_scoped(scoped, counts: dict, pairs: dict, some: frozenset) -> None:
    assert scoped is not None
    assert scoped.counts == {p: n for p, n in counts.items() if p in some}
    assert scoped.pair_support == {k: n for k, n in pairs.items() if set(k) <= some}


def _check_cochange(tc, repo: Path, seen: Counter[str]) -> None:
    model = _draw_history(tc, repo, seen)
    cap = tc.draw(gs.integers(1, 4))
    data = git_cochange(repo, max_commit_files=cap)
    assert data is not None
    live = {ident: str(repo / path) for ident, path in model.paths.items()}
    counts, pairs = _count_cochange(model, live, cap, seen)
    kept = set(live.values())
    assert {p: n for p, n in data.counts.items() if p in kept} == dict(counts)
    assert {k: n for k, n in data.pair_support.items() if set(k) <= kept} == dict(pairs)
    # Restricting to some files changes which are counted, not the cap.
    some = frozenset(sorted(kept)[::2])
    scoped = git_cochange(repo, max_commit_files=cap, keep_paths=some)
    _assert_scoped(scoped, counts, pairs, some)


def test_cochange_counts_match_brute_force_over_the_history() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=30)
    def run(tc) -> None:
        with _sandbox() as repo:
            _check_cochange(tc, repo, seen)

    run()
    assert seen["sweep_dropped"] and seen["pair"] and seen["renamed"], seen


def _draw_graph(tc, root: Path) -> tuple[list[str], dict[str, str], nx.DiGraph]:
    names = [f"m{i}" for i in range(tc.draw(gs.integers(2, 4)))]
    paths = {n: str(root / f"{n}.py") for n in names}
    graph = nx.DiGraph()
    for n in names:
        graph.add_node(n, external=False, path=paths[n])
    for a, b in permutations(names, 2):
        if tc.draw(gs.integers(0, 5)) == 0:
            graph.add_edge(a, b)
    return names, paths, graph


def _coupled_pairs(
    graph: nx.DiGraph, commits: list[list[str]], thresholds: tuple[int, int], seen: Counter[str]
) -> list[tuple]:
    """Every pair that co-changes enough and has no import, ranked."""
    min_support, percent = thresholds
    expected = []
    for a, b in combinations(graph.nodes, 2):
        both = sum(a in c and b in c for c in commits)
        rarer = min(sum(a in c for c in commits), sum(b in c for c in commits))
        if _below(both, rarer, min_support, percent):
            seen["below_threshold"] += 1
            continue
        if _imported(graph, a, b):
            seen["structural"] += 1
            continue
        seen["exact_threshold"] += both * 100 == percent * rarer
        expected.append((-both / rarer, -both, a, b))
    return sorted(expected)


def _imported(graph: nx.DiGraph, a: str, b: str) -> bool:
    return graph.has_edge(a, b) or graph.has_edge(b, a)


def _below(both: int, rarer: int, min_support: int, percent: int) -> bool:
    return both < min_support or both * 100 < percent * rarer


def _check_coupling(tc, root: Path, seen: Counter[str]) -> None:
    from archy.coupling import CoChangeData

    names, paths, graph = _draw_graph(tc, root)
    commits = tc.draw(
        gs.lists(gs.lists(gs.sampled_from(names), min_size=1, unique=True), max_size=8)
    )
    counts = Counter(paths[n] for c in commits for n in c)
    support = Counter((paths[a], paths[b]) for c in commits for a, b in combinations(sorted(c), 2))
    min_support = tc.draw(gs.integers(1, 3))
    percent = tc.draw(gs.sampled_from((0, 25, 50, 75, 100)))
    got = compute_coupling(
        graph,
        CoChangeData(counts=dict(counts), pair_support=dict(support)),
        min_support=min_support,
        min_confidence=percent / 100,
    )
    expected = _coupled_pairs(graph, commits, (min_support, percent), seen)
    seen["several"] += len(expected) > 1
    assert [(-p.confidence, -p.support, p.module_a, p.module_b) for p in got] == expected


def test_coupling_pairs_match_a_brute_force_over_all_module_pairs() -> None:
    """Pure data: the thresholds and the structural-edge filter, without git."""
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=100)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as raw:
            _check_coupling(tc, Path(raw).resolve(), seen)

    run()
    _assert_shapes(seen, "below_threshold", "structural", "exact_threshold", "several")


def _check_hotspots(tc, root: Path, seen: Counter[str]) -> None:
    graph = nx.DiGraph()
    churn = {}
    rows = []
    for name in tc.draw(gs.permutations(["a", "b", "c", "d"])):
        external = tc.draw(gs.integers(0, 4)) == 0
        cc = tc.draw(gs.integers(0, 3))
        commits = tc.draw(gs.integers(0, 3))
        path = str(root / f"{name}.py")
        graph.add_node(name, external=external, path=path, cc_sum=cc)
        churn[path] = commits
        if _is_ranked(external, cc, commits):
            rows.append((-cc * commits, -commits, name, cc))
        else:
            seen["excluded"] += 1
    seen["tie"] += len({r[0] for r in rows}) < len(rows)
    got = compute_hotspots(graph, churn=churn)
    assert [(-h.score, -h.churn, h.module, h.cc_sum) for h in got] == sorted(rows)


def _is_ranked(external: bool, cc: int, commits: int) -> bool:
    return bool(not external and cc and commits)


def test_hotspots_rank_every_module_with_complexity_and_churn() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=100)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as raw:
            _check_hotspots(tc, Path(raw).resolve(), seen)

    run()
    assert seen["excluded"] and seen["tie"], seen


class _Functions:
    """A module of functions; each line is [text, commit that wrote it], None if not committed."""

    def __init__(self, tc, path: Path, shapes: list[int]) -> None:
        self.tc = tc
        self.path = path
        self.shapes = shapes
        self.functions = [_function(f, branches) for f, branches in enumerate(shapes)]
        self.wrote = [{0} for _ in self.functions]

    def write(self) -> None:
        text = "".join("".join(f"{line}\n" for line, _ in fn) + "\n\n" for fn in self.functions)
        self.path.write_text(text)

    def edit(self, owner: int | None) -> None:
        f = self.tc.draw(gs.integers(0, len(self.functions) - 1))
        n = self.tc.draw(gs.integers(1, 3))
        self.functions[f][n] = [f"    x = 'v{owner}_{f}_{n}'", owner]
        if owner is not None:
            self.wrote[f].add(owner)

    def expected(self, seen: Counter[str]) -> list[tuple]:
        rows = []
        for f, fn in enumerate(self.functions):
            survivors = {owner for _, owner in fn if owner is not None}
            commits = len(survivors)
            cc = 1 + self.shapes[f]
            rows.append((-cc * commits, -cc, f"fn{f}", commits))
            # A commit whose lines were all replaced is not counted any more.
            seen["overwritten"] += bool(self.wrote[f] - survivors)
            seen["several_commits"] += commits > 1
        return sorted(rows)


def _function(f: int, branches: int) -> list[list]:
    body = [[f"    x = 'v0_{f}_{n}'", 0] for n in range(3)]
    body += [[f"    if x == {10 * f + b + 1}: pass", 0] for b in range(branches)]
    return [[f"def fn{f}():", 0], *body]


def _check_function_hotspots(tc, repo: Path, seen: Counter[str]) -> None:
    shapes = tc.draw(gs.lists(gs.integers(0, 2), min_size=1, max_size=3))
    name = tc.draw(gs.sampled_from(("m.py", 'we"ird m.py', "é\tm.py")))
    module = _Functions(tc, repo / name, shapes)
    module.write()
    _commit(repo, "c0")
    for number in range(1, tc.draw(gs.integers(1, 4)) + 1):
        for _ in range(tc.draw(gs.integers(1, 3))):
            module.edit(number)
        module.write()
        _commit(repo, f"c{number}")
    if tc.draw(gs.booleans()):
        module.edit(None)
        module.write()
        seen["uncommitted"] += 1
    expected = module.expected(seen)
    got = compute_function_hotspots(repo, name)
    assert [(-r.score, -r.cyclomatic, r.function, r.commits) for r in got] == expected


def test_function_hotspots_count_the_commits_behind_the_surviving_lines() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=20)
    def run(tc) -> None:
        with _sandbox() as repo:
            _check_function_hotspots(tc, repo, seen)

    run()
    assert seen["uncommitted"] and seen["overwritten"] and seen["several_commits"], seen


def _python_at(repo: Path, ref: str) -> dict[str, str]:
    listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")
    return {p: _git(repo, "show", f"{ref}:{p}") for p in listed if p.endswith(".py")}


def _python_now(repo: Path) -> dict[str, str]:
    return {
        str(p.relative_to(repo)): p.read_text() for p in repo.rglob("*.py") if ".git" not in p.parts
    }


def _check_changed_since(tc, repo: Path, seen: Counter[str]) -> None:
    model = _draw_history(tc, repo, seen, max_commits=4)
    back = tc.draw(gs.integers(0, len(model.commits) - 1))
    ref = _git(repo, "rev-parse", f"HEAD~{back}").strip()
    if tc.draw(gs.booleans()):
        (repo / 'un"tracked é.py').write_text("new = 1\n")
        seen["untracked"] += 1
    if model.paths and tc.draw(gs.booleans()):
        victim = tc.draw(gs.sampled_from(sorted(model.paths.values())))
        (repo / victim).unlink()
        seen["uncommitted_delete"] += 1
    at_ref = _python_at(repo, ref)
    now = _python_now(repo)
    got = changed_python_since(repo, ref)
    assert list(got.present) == sorted(p for p in now if now[p] != at_ref.get(p))
    assert list(got.removed) == sorted(set(at_ref) - set(now))
    seen["present"] += bool(got.present)
    seen["removed"] += bool(got.removed)


def test_changed_since_a_ref_matches_the_working_tree_difference() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=25)
    def run(tc) -> None:
        with _sandbox() as repo:
            _check_changed_since(tc, repo, seen)

    run()
    _assert_shapes(seen, "untracked", "uncommitted_delete", "present", "removed", "renamed")
