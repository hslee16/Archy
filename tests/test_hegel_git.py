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
from itertools import combinations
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
            yield repo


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


def _draw_history(tc, repo: Path, seen: Counter[str], *, max_commits: int = 6) -> Model:
    model = Model()
    names_before: dict[int, list[str]] = {}
    ident = 0
    for number in range(tc.draw(gs.integers(2, max_commits))):
        touched: set[int] = set()
        busy: set[int] = set()
        for _ in range(tc.draw(gs.integers(1, 4))):
            idle = sorted(i for i in model.paths if i not in busy)
            kinds = ["create", "text"] + (["edit", "rename", "back", "delete"] if idle else [])
            kind = tc.draw(gs.sampled_from(kinds))
            if kind == "text":
                (repo / f"notes{number}_{len(busy)}.txt").write_text(f"{number}\n")
                seen["non_py"] += 1
                continue
            if kind == "create":
                ident += 1
                target = ident
                path = model.fresh_path(tc, target)
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                (repo / path).write_text("".join(f"# file {target} line {n}\n" for n in range(30)))
                model.paths[target] = path
            else:
                target = tc.draw(gs.sampled_from(idle))
                path = model.paths[target]
                if kind == "edit":
                    with (repo / path).open("a") as fh:
                        fh.write(f"# commit {number}\n")
                elif kind == "delete":
                    (repo / path).unlink()
                    del model.paths[target]
                else:
                    history = names_before.get(target, [])
                    if kind == "back" and history:
                        new = history[0]
                        seen["renamed_back"] += 1
                    else:
                        new = model.fresh_path(tc, target)
                        seen["renamed"] += 1
                    (repo / new).parent.mkdir(parents=True, exist_ok=True)
                    (repo / path).rename(repo / new)
                    if tc.draw(gs.booleans()):
                        with (repo / new).open("a") as fh:
                            fh.write(f"# moved in {number}\n")
                        seen["renamed_and_edited"] += 1
                    names_before.setdefault(target, []).append(path)
                    model.paths[target] = new
                    path = new
                seen[kind] += 1
            busy.add(target)
            touched.add(target)
            if any(c in path for c in '"\\\t\n'):
                seen["c_quoted_path"] += 1
        _commit(repo, f"c{number}")
        model.commits.append(touched)
    return model


def test_churn_counts_every_commit_of_a_file_across_renames_and_awkward_names() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=30)
    def run(tc) -> None:
        with _sandbox() as repo:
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
            expected = {
                str(repo / path): sum(ident in c for c in window)
                for ident, path in model.paths.items()
            }
            assert {p: churn.get(p, 0) for p in expected} == expected
            assert all(p.endswith(".py") for p in churn)

    run()
    for shape in ("renamed", "renamed_back", "renamed_and_edited", "delete", "since"):
        assert seen[shape], (shape, seen)
    assert seen["c_quoted_path"] and seen["non_py"], seen


def test_cochange_counts_match_brute_force_over_the_history() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=30)
    def run(tc) -> None:
        with _sandbox() as repo:
            model = _draw_history(tc, repo, seen)
            cap = tc.draw(gs.integers(1, 4))
            data = git_cochange(repo, max_commit_files=cap)
            assert data is not None
            live = {ident: str(repo / path) for ident, path in model.paths.items()}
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
            kept = set(live.values())
            assert {p: n for p, n in data.counts.items() if p in kept} == dict(counts)
            assert {k: n for k, n in data.pair_support.items() if set(k) <= kept} == dict(pairs)
            # Restricting to some files changes which are counted, not the cap.
            some = frozenset(sorted(kept)[::2])
            scoped = git_cochange(repo, max_commit_files=cap, keep_paths=some)
            assert scoped is not None
            assert scoped.counts == {p: n for p, n in counts.items() if p in some}
            assert scoped.pair_support == {k: n for k, n in pairs.items() if set(k) <= some}

    run()
    assert seen["sweep_dropped"] and seen["pair"] and seen["renamed"], seen


def test_coupling_pairs_match_a_brute_force_over_all_module_pairs() -> None:
    """Pure data: the thresholds and the structural-edge filter, without git."""
    from archy.coupling import CoChangeData

    seen: Counter[str] = Counter()

    @hegel_test(test_cases=100)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            names = [f"m{i}" for i in range(tc.draw(gs.integers(2, 4)))]
            paths = {n: str(root / f"{n}.py") for n in names}
            graph = nx.DiGraph()
            for n in names:
                graph.add_node(n, external=False, path=paths[n])
            for a in names:
                for b in names:
                    if a != b and tc.draw(gs.integers(0, 5)) == 0:
                        graph.add_edge(a, b)
            commits = tc.draw(
                gs.lists(gs.lists(gs.sampled_from(names), min_size=1, unique=True), max_size=8)
            )
            counts = Counter(paths[n] for c in commits for n in c)
            support = Counter(
                (paths[a], paths[b]) for c in commits for a, b in combinations(sorted(c), 2)
            )
            min_support = tc.draw(gs.integers(1, 3))
            percent = tc.draw(gs.sampled_from((0, 25, 50, 75, 100)))
            got = compute_coupling(
                graph,
                CoChangeData(counts=dict(counts), pair_support=dict(support)),
                min_support=min_support,
                min_confidence=percent / 100,
            )
            expected = []
            for a, b in combinations(names, 2):
                both = sum(a in c and b in c for c in commits)
                rarer = min(sum(a in c for c in commits), sum(b in c for c in commits))
                if both < min_support or both * 100 < percent * rarer:
                    seen["below_threshold"] += 1
                    continue
                if graph.has_edge(a, b) or graph.has_edge(b, a):
                    seen["structural"] += 1
                    continue
                seen["exact_threshold"] += both * 100 == percent * rarer
                expected.append((-both / rarer, -both, a, b))
            seen["several"] += len(expected) > 1
            assert [(-p.confidence, -p.support, p.module_a, p.module_b) for p in got] == sorted(
                expected
            )

    run()
    for shape in ("below_threshold", "structural", "exact_threshold", "several"):
        assert seen[shape], (shape, seen)


def test_hotspots_rank_every_module_with_complexity_and_churn() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=100)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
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
                if not external and cc and commits:
                    rows.append((-cc * commits, -commits, name, cc))
                else:
                    seen["excluded"] += 1
            seen["tie"] += len({r[0] for r in rows}) < len(rows)
            got = compute_hotspots(graph, churn=churn)
            assert [(-h.score, -h.churn, h.module, h.cc_sum) for h in got] == sorted(rows)

    run()
    assert seen["excluded"] and seen["tie"], seen


def test_function_hotspots_count_the_commits_behind_the_surviving_lines() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=20)
    def run(tc) -> None:
        with _sandbox() as repo:
            shapes = tc.draw(gs.lists(gs.integers(0, 2), min_size=1, max_size=3))
            # Each line is [text, commit that wrote it]; None means not committed.
            functions = []
            for f, branches in enumerate(shapes):
                body = [[f"    x = 'v0_{f}_{n}'", 0] for n in range(3)]
                body += [[f"    if x == {10 * f + b + 1}: pass", 0] for b in range(branches)]
                functions.append([[f"def fn{f}():", 0], *body])
            name = tc.draw(gs.sampled_from(("m.py", 'we"ird m.py', "é\tm.py")))

            def write() -> None:
                text = "".join("".join(f"{line}\n" for line, _ in fn) + "\n\n" for fn in functions)
                (repo / name).write_text(text)

            wrote = [{0} for _ in functions]

            def edit(owner: int | None) -> None:
                f = tc.draw(gs.integers(0, len(functions) - 1))
                n = tc.draw(gs.integers(1, 3))
                functions[f][n] = [f"    x = 'v{owner}_{f}_{n}'", owner]
                if owner is not None:
                    wrote[f].add(owner)

            write()
            _commit(repo, "c0")
            for number in range(1, tc.draw(gs.integers(1, 4)) + 1):
                for _ in range(tc.draw(gs.integers(1, 3))):
                    edit(number)
                write()
                _commit(repo, f"c{number}")
            if tc.draw(gs.booleans()):
                edit(None)
                write()
                seen["uncommitted"] += 1
            expected = []
            for f, fn in enumerate(functions):
                survivors = {owner for _, owner in fn if owner is not None}
                commits = len(survivors)
                cc = 1 + shapes[f]
                expected.append((-cc * commits, -cc, f"fn{f}", commits))
                # A commit whose lines were all replaced is not counted any more.
                seen["overwritten"] += bool(wrote[f] - survivors)
                seen["several_commits"] += commits > 1
            got = compute_function_hotspots(repo, name)
            assert [(-r.score, -r.cyclomatic, r.function, r.commits) for r in got] == sorted(
                expected
            )

    run()
    assert seen["uncommitted"] and seen["overwritten"] and seen["several_commits"], seen


def test_changed_since_a_ref_matches_the_working_tree_difference() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=25)
    def run(tc) -> None:
        with _sandbox() as repo:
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
            at_ref = {
                p: _git(repo, "show", f"{ref}:{p}")
                for p in _git(repo, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")
                if p.endswith(".py")
            }
            now = {
                str(p.relative_to(repo)): p.read_text()
                for p in repo.rglob("*.py")
                if ".git" not in p.parts
            }
            got = changed_python_since(repo, ref)
            assert list(got.present) == sorted(p for p in now if now[p] != at_ref.get(p))
            assert list(got.removed) == sorted(set(at_ref) - set(now))
            seen["present"] += bool(got.present)
            seen["removed"] += bool(got.removed)

    run()
    for shape in ("untracked", "uncommitted_delete", "present", "removed", "renamed"):
        assert seen[shape], (shape, seen)
