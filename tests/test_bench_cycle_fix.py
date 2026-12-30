"""The harness of the cycle-fix study (#1262): its sample rule, what it reads from
`archy cycles` on a real repository, and the report's bars."""

from __future__ import annotations

import importlib
import json
from collections import Counter
from pathlib import Path

import pytest

from tests.affected_recall_helpers import IDENTITY, git_in

# `bench/` is put on `sys.path` by the helpers imported above.
cf = importlib.import_module("cycle_fix")

TOP = "from pkg import a\n"
INSIDE = "def later():\n    from pkg import a\n\n    return a\n"


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-q", "-m", message)
    return git_in(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> dict[str, str]:
    """`src/pkg` where `a` and `b` import each other at the top, then three
    commits on `b`: the import moved into a function, the import removed, and a
    commit that names a cycle and deletes no import."""
    clone = tmp_path / "clones" / "demo"
    clone.mkdir(parents=True)
    git_in(clone, "init", "-q")
    made = {
        "cycle": _commit(
            clone,
            "start",
            {
                "src/pkg/__init__.py": "",
                "src/pkg/a.py": "import os\nfrom pkg import b\n",
                "src/pkg/b.py": TOP,
                "docs/notes.py": "import os\n",
            },
        )
    }
    made["tidy"] = _commit(clone, "tidy", {"src/pkg/a.py": "from pkg import b\n"})
    made["deferred"] = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": INSIDE})
    made["removed"] = _commit(clone, "break the Import Cycle", {"src/pkg/b.py": "X = 1\n"})
    made["no_import"] = _commit(clone, "circular import docs", {"src/pkg/b.py": "X = 2\n"})
    made["elsewhere"] = _commit(clone, "cyclic import", {"docs/notes.py": "X = 3\n"})
    project = {"name": "demo", "sha": made["elsewhere"], "src_dir": "src"}
    monkeypatch.setattr(cf, "CLONES", tmp_path / "clones")
    monkeypatch.setattr(cf, "projects", lambda: [project])
    return made


def test_a_commit_is_matched_by_its_message_and_by_touching_the_source_directory(repo, tmp_path):
    """Three messages name a cycle and change `src`; "start" does not name one, and
    "cyclic import" changes only `docs`. Newest first."""
    found = cf.matching_commits(tmp_path / "clones" / "demo", repo["elsewhere"], "src")
    assert found == [repo["no_import"], repo["removed"], repo["deferred"]]
    others = cf.matching_commits(
        tmp_path / "clones" / "demo", repo["elsewhere"], "src", matching=False
    )
    assert others == [repo["tidy"]], "the first commit has no parent to compare with"


def test_deleted_import_lines_are_numbered_in_the_parent_and_relative_to_the_source(repo, tmp_path):
    clone = tmp_path / "clones" / "demo"
    assert cf.deleted_imports(clone, repo["deferred"], "src") == {"pkg/b.py": [1]}
    assert cf.deleted_imports(clone, repo["removed"], "src") == {"pkg/b.py": [2]}
    assert cf.deleted_imports(clone, repo["no_import"], "src") == {}
    assert cf.deleted_imports(clone, repo["elsewhere"], "src") == {}
    assert cf.deleted_imports(clone, repo["elsewhere"], ".") == {"docs/notes.py": [1]}


def test_an_import_like_line_deleted_from_a_file_that_is_not_python_does_not_count(repo, tmp_path):
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "notes", {"src/pkg/notes.txt": "import os\n"})
    gone = _commit(clone, "circular import", {"src/pkg/notes.txt": "nothing\n"})
    assert cf.deleted_imports(clone, gone, "src") == {}


def test_a_merge_is_not_a_fix_commit(repo, tmp_path):
    """A merge that names a cycle and differs from its first parent under `src`."""
    clone = tmp_path / "clones" / "demo"
    git_in(clone, "checkout", "-q", "-b", "side")
    _commit(clone, "side work", {"src/pkg/c.py": "X = 1\n"})
    git_in(clone, "checkout", "-q", "-")
    git_in(clone, "merge", "-q", "--no-ff", "-m", "merge the circular import work", "side")
    tip = git_in(clone, "rev-parse", "HEAD")
    assert git_in(clone, "rev-list", "--count", "--merges", tip) == "1"
    assert cf.matching_commits(clone, tip, "src")[0] == repo["no_import"]


def _unit(name: str, lines: int) -> dict:
    return {"project": "demo", "commit": name, "deleted": {"m.py": list(range(1, lines + 1))}}


def test_controls_are_focused_and_number_the_focused_fix_commits(repo, monkeypatch):
    """Three fix commits, one of them wide (6 lines): two controls. The first
    candidate is wide and is passed over."""
    fixes = [_unit("f1", 1), _unit("f2", 6), _unit("f3", 5)]
    others = [_unit("o1", 6), _unit("o2", 1), _unit("o3", 5), _unit("o4", 1)]
    monkeypatch.setattr(
        cf, "_deleting", lambda project, matching: iter(fixes if matching else others)
    )
    controls = [{**_unit("o2", 1), "control": True}, {**_unit("o3", 5), "control": True}]
    assert cf.sample() == [*fixes, *controls]


def test_the_sample_keeps_only_commits_that_delete_an_import_and_caps_each_project(
    repo, monkeypatch
):
    """Two fix commits, then the one commit that names no cycle and deletes an
    import as their control. One control at most for each focused fix commit."""
    removed = {"project": "demo", "commit": repo["removed"], "deleted": {"pkg/b.py": [2]}}
    deferred = {"project": "demo", "commit": repo["deferred"], "deleted": {"pkg/b.py": [1]}}
    tidy = {"project": "demo", "commit": repo["tidy"], "deleted": {"pkg/a.py": [1]}}
    assert cf.sample() == [removed, deferred, {**tidy, "control": True}]
    monkeypatch.setattr(cf, "PER_PROJECT", 1)
    assert cf.sample() == [removed, {**tidy, "control": True}]
    monkeypatch.setattr(cf, "FOCUSED_AT_MOST", 0)
    assert cf.sample() == [removed], "no focused fix commit, so no control"


def _measured(repo: dict[str, str], name: str, deleted: dict[str, list[int]]) -> dict:
    return cf.measure({"project": "demo", "commit": repo[name], "deleted": deleted}, IDENTITY)


def test_an_import_moved_into_a_function_is_detected_and_then_labelled(repo):
    """Real `archy cycles`: the parent's cycle has the deleted line as an edge, and
    the commit's cycle is still reported but can no longer fail at import time."""
    row = _measured(repo, "deferred", {"pkg/b.py": [1]})
    assert row["archy"] == IDENTITY
    assert row["control"] is False
    kept = [edge["path"] for cycle in row["parent"]["cycles"] for edge in cycle["edges"]]
    assert kept == ["pkg/b.py"], "the edge that starts in a.py is not kept"
    assert [scan["status"] for scan in (row["parent"], row["child"])] == ["ok", "ok"]
    assert row["parent"]["cycles"][0]["import_time"] is True
    assert cf._hits(row) == [("pkg.b", "pkg.a")]
    assert row["child"]["cycles"][0]["import_time"] is False
    assert cf.outcome(row) == "labelled"
    assert cf.in_a_cycle(row)


def test_an_import_that_is_removed_is_detected_and_then_gone(repo):
    """The parent here is the deferred commit, whose import sits on line 2."""
    row = _measured(repo, "removed", {"pkg/b.py": [2]})
    assert cf._hits(row) == [("pkg.b", "pkg.a")]
    assert row["child"]["cycles"] == []
    assert cf.outcome(row) == "gone"


def test_an_import_moved_under_type_checking_is_gone_only_without_those_imports(repo, tmp_path):
    """Real `archy cycles`, with and without `--exclude-type-checking`."""
    clone = tmp_path / "clones" / "demo"
    typed = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from pkg import a\n"
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP})
    repo["typed"] = _commit(clone, "circular import", {"src/pkg/b.py": typed})
    unit = {
        "project": "demo",
        "commit": repo["typed"],
        "deleted": {"pkg/b.py": [1]},
        "control": True,
    }
    row = cf.measure(unit, IDENTITY)
    assert row["control"] is True
    assert len(row["child"]["cycles"]) == 1
    assert row["child_no_type_checking"]["cycles"] == []
    assert len(row["parent_no_type_checking"]["cycles"]) == 1
    assert cf.outcome(row) == "gone_without_type_checking"


class _Done:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


@pytest.mark.parametrize(("code", "status"), [(2, "refused"), (1, "crashed"), (-9, "crashed")])
def test_a_scan_tells_a_refusal_from_a_crash(monkeypatch, tmp_path, code, status):
    monkeypatch.setattr(cf, "_archy", lambda *args: _Done(code, stderr="Error: why"))
    assert cf.scan(tmp_path, set()) == {"status": status, "reason": "Error: why"}


def test_a_deleted_line_that_was_no_edge_of_a_cycle_is_undetected(repo):
    """Line 1 of the deferred `b` is the `def`, not the import."""
    row = _measured(repo, "removed", {"pkg/b.py": [1]})
    assert cf._hits(row) == []
    assert cf.outcome(row) == "undetected"
    assert cf.in_a_cycle(row), "the file still starts an edge of the cycle"


def test_a_source_directory_missing_from_the_commit_is_unmeasured(repo, monkeypatch):
    project = {"name": "demo", "sha": repo["elsewhere"], "src_dir": "lib"}
    monkeypatch.setattr(cf, "projects", lambda: [project])
    row = _measured(repo, "removed", {"pkg/b.py": [2]})
    assert row["parent"] == {"status": "refused", "reason": "lib is not in this commit"}
    assert cf.outcome(row) == "unmeasured"


# --- outcome, on rows worked by hand ---------------------------------------------------


def _edge(deferred: bool = False, lines: tuple[int, ...] = (3,)) -> dict:
    return {
        "source": "p.b",
        "target": "p.a",
        "path": "p/b.py",
        "lines": list(lines),
        "deferred": deferred,
    }


def _cycle(*, import_time: bool = True, modules=("p.a", "p.b"), edges=()) -> dict:
    return {"modules": list(modules), "import_time": import_time, "edges": list(edges)}


def _row(child=(), child_no_tc=None, parent=None, deleted=None) -> dict:
    parent = [_cycle(edges=[_edge()])] if parent is None else parent
    ok = lambda cycles: {"status": "ok", "cycles": list(cycles)}  # noqa: E731
    return {
        "deleted": {"p/b.py": [3]} if deleted is None else deleted,
        "parent": ok(parent),
        "parent_no_type_checking": ok(parent),
        "child": ok(child),
        "child_no_type_checking": ok(child if child_no_tc is None else child_no_tc),
    }


def test_the_outcome_follows_the_two_modules_of_the_deleted_edge():
    assert cf.outcome(_row()) == "gone"
    other = _cycle(modules=("p.a", "p.c"))
    assert cf.outcome(_row(child=[other])) == "gone", "a cycle without both modules"
    eager = _cycle(edges=[_edge(lines=(9,))])
    assert cf.outcome(_row(child=[eager])) == "still"
    assert cf.outcome(_row(child=[eager], child_no_tc=[])) == "gone_without_type_checking"
    assert cf.outcome(_row(child=[_cycle(import_time=False)])) == "labelled"
    assert cf.outcome(_row(child=[_cycle(edges=[_edge(deferred=True)])])) == "labelled"
    assert cf.outcome(_row(child=[_cycle()])) == "still", (
        "retargeted: the edge is gone, the cycle is not"
    )


def test_with_two_deleted_edges_the_weaker_fate_is_the_commits():
    """`b` and `c` both lost an import of `a`. Only `b` and `a` are still in a
    cycle: not gone. With both pairs still in cycles and only one of those cycles
    unable to fail at import time: still, not labelled."""
    third = {"source": "p.c", "target": "p.a", "path": "p/c.py", "lines": [5], "deferred": False}
    parent = [_cycle(modules=("p.a", "p.b", "p.c"), edges=[_edge(), third])]
    deleted = {"p/b.py": [3], "p/c.py": [5]}
    one_left = _row(parent=parent, deleted=deleted, child=[_cycle()])
    assert cf.outcome(one_left) == "still"
    soft = _cycle(import_time=False)
    hard = _cycle(modules=("p.a", "p.c"))
    assert cf.outcome(_row(parent=parent, deleted=deleted, child=[soft, hard])) == "still"
    both_soft = [soft, _cycle(import_time=False, modules=("p.a", "p.c"))]
    assert cf.outcome(_row(parent=parent, deleted=deleted, child=both_soft)) == "labelled"


def test_a_parent_edge_on_another_line_or_in_another_file_is_no_hit():
    assert cf.outcome(_row(deleted={"p/b.py": [4]})) == "undetected"
    assert cf.outcome(_row(deleted={"p/c.py": [3]})) == "undetected"
    assert cf.outcome(_row(parent=[])) == "undetected"


@pytest.mark.parametrize("broken", ["parent", "child", "child_no_type_checking"])
def test_a_scan_that_refused_or_crashed_leaves_the_commit_unmeasured(broken):
    row = _row()
    row[broken] = {"status": "crashed", "reason": "boom"}
    assert cf.outcome(row) == "unmeasured"


# --- the report --------------------------------------------------------------------------


def _rows(**counts: int) -> dict[str, dict]:
    """Rows by outcome name; `wide` rows delete six import lines and are gone."""
    made = {
        "gone": _row(),
        "still": _row(child=[_cycle()]),
        "labelled": _row(child=[_cycle(import_time=False)]),
        "undetected": _row(parent=[]),
        "unmeasured": {**_row(), "parent": {"status": "refused", "reason": "x"}},
        "wide": _row(deleted={"p/b.py": [3, 4, 5, 6, 7, 8]}),
        "control_hit": {**_row(child=[_cycle()]), "control": True},
        "control_miss": {**_row(parent=[]), "control": True},
        "control_broken": {**_row(), "control": True, "child": {"status": "crashed"}},
    }
    return {f"proj@{name}{n}": made[name] for name, count in counts.items() for n in range(count)}


@pytest.fixture
def sampled(monkeypatch):
    monkeypatch.setattr(cf, "units", lambda: [{}] * 99)


def test_the_report_counts_focused_commits_and_sets_the_wide_ones_apart(sampled):
    """30 focused rows: 2 unmeasured, 4 undetected, 24 detected (18 gone, 3 labelled,
    3 still). Detected share 24 of 28. Still 3 of 24 = 0.125, labelled 0.125."""
    rows = _rows(gone=18, labelled=3, still=3, undetected=4, unmeasured=2, wide=5)
    rows |= _rows(control_hit=1, control_miss=3, control_broken=1)
    causes = {f"proj@undetected{n}": "not_a_cycle_fix" for n in range(3)}
    result = cf.report(rows, {**causes, "proj@undetected3": "archy_miss"})
    assert result["sampled"] == 99
    assert (result["rows"], result["measured"], result["detected"]) == (30, 28, 24)
    assert result["wide"] == {"gone": 5}
    assert result["control"] == {
        "measured": 4,
        "detected": 1,
        "detected_share": 0.25,
        "outcomes": {"still": 1, "undetected": 3, "unmeasured": 1},
    }
    assert result["outcomes"] == {
        "gone": 18,
        "labelled": 3,
        "still": 3,
        "undetected": 4,
        "unmeasured": 2,
    }
    assert result["detected_share"] == round(24 / 28, 4)
    assert result["in_a_cycle"] == 24
    assert result["by_project"] == {"proj": result["outcomes"]}
    assert result["causes"] == {"archy_miss": 1, "not_a_cycle_fix": 3}
    assert result["detection"] == {"archy_misses": 1, "miss_share": 0.04, "reading": "reports"}
    assert result["credit"] == {
        "still_share": 0.125,
        "labelled_share": 0.125,
        "reading": "credited",
        "label": "in_use",
    }


def test_the_detection_reading_waits_for_every_undetected_commit_to_have_a_cause(sampled):
    rows = _rows(gone=24, undetected=2)
    result = cf.report(rows, {"proj@undetected0": "archy_miss", "proj@undetected1": "typo"})
    assert result["unclassified"] == ["proj@undetected1"]
    assert result["detection"] == {"reading": "withheld"}


def test_the_detection_bar_is_five_percent_of_real_cycle_fixes(sampled):
    """19 detected and 1 miss is 0.05, at the bar; 18 and 2 is 0.1, over it."""
    one = {"proj@undetected0": "archy_miss"}
    at = cf.report(_rows(gone=19, undetected=1), one)["detection"]
    assert (at["miss_share"], at["reading"]) == (0.05, "reports")
    two = {**one, "proj@undetected1": "archy_miss"}
    over = cf.report(_rows(gone=18, undetected=2), two)["detection"]
    assert (over["miss_share"], over["reading"]) == (0.1, "misses")


def test_the_credit_bars_are_a_fifth_still_and_a_tenth_labelled(sampled):
    """Of 20 detected: 4 still is 0.2 (credited), 5 is 0.25 (not). 2 labelled is
    0.1 (in use), 1 is 0.05 (rare)."""
    at = cf.report(_rows(gone=14, still=4, labelled=2), {})["credit"]
    assert (at["reading"], at["label"]) == ("credited", "in_use")
    over = cf.report(_rows(gone=14, still=5, labelled=1), {})["credit"]
    assert (over["reading"], over["label"]) == ("not_credited", "rare")


def test_too_few_commits_give_no_reading(sampled):
    """19 measured is under the sample floor; 20 measured with 19 detected is under
    the floor for the credit reading only."""
    few = cf.report(_rows(gone=19), {})
    assert few["enough"] is False
    assert few["detection"] == {"reading": "withheld"}
    assert few["credit"] == {"reading": "inconclusive"}
    some = cf.report(_rows(gone=19, undetected=1), {"proj@undetected0": "outside_scan"})
    assert some["enough"] is True
    assert some["detection"]["reading"] == "reports"
    assert some["credit"] == {"reading": "inconclusive"}


# --- the run -----------------------------------------------------------------------------


def _run_setup(monkeypatch, tmp_path: Path, unit_list: list[dict]) -> None:
    monkeypatch.setattr(cf, "STATE", tmp_path / "state")
    monkeypatch.setattr(cf, "units", lambda: unit_list)
    monkeypatch.setattr(cf, "archy_identity", lambda: IDENTITY)


def _ledger_rows(tmp_path: Path) -> list[dict]:
    lines = (tmp_path / "state" / "ledger.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_a_run_records_each_commit_once_and_retries_only_the_ones_that_errored(
    monkeypatch, tmp_path
):
    unit_list = [{"project": "p", "commit": c, "deleted": {}} for c in ("c1", "c2")]
    _run_setup(monkeypatch, tmp_path, unit_list)
    calls = []

    def measure(unit, identity):
        calls.append(unit["commit"])
        if unit["commit"] == "c2" and calls.count("c2") == 1:
            raise RuntimeError("boom")
        return {"archy": identity}

    monkeypatch.setattr(cf, "measure", measure)
    with pytest.raises(SystemExit) as first:
        cf.run()
    assert first.value.code == 1
    assert [row["status"] for row in _ledger_rows(tmp_path)] == ["ok", "error"]
    cf.run()
    assert calls == ["c1", "c2", "c2"]
    assert [row["status"] for row in _ledger_rows(tmp_path)] == ["ok", "error", "ok"]


def test_a_run_stops_at_a_row_another_archy_measured(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [{"project": "p", "commit": "c1", "deleted": {}}])
    monkeypatch.setattr(
        cf, "measure", lambda unit, identity: {"archy": {**identity, "commit": "x"}}
    )
    cf.run()
    with pytest.raises(SystemExit, match="another archy"):
        cf.run()


def test_a_run_stops_without_recording_when_archy_changes_under_it(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [{"project": "p", "commit": "c1", "deleted": {}}])
    seen = iter([IDENTITY, {**IDENTITY, "commit": "moved"}])
    monkeypatch.setattr(cf, "archy_identity", lambda: next(seen))
    monkeypatch.setattr(cf, "measure", lambda unit, identity: {"archy": identity})
    with pytest.raises(SystemExit, match="archy changed under the run"):
        cf.run()
    assert not (tmp_path / "state" / "ledger.jsonl").exists()


def test_a_run_refuses_an_archy_that_is_dirty_or_off_main(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [])
    monkeypatch.setattr(cf, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    with pytest.raises(SystemExit, match="clean checkout"):
        cf.run()


def test_an_interrupt_exits_130_and_keeps_what_was_recorded(monkeypatch, tmp_path):
    unit_list = [{"project": "p", "commit": c, "deleted": {}} for c in ("c1", "c2")]
    _run_setup(monkeypatch, tmp_path, unit_list)

    def measure(unit, identity):
        if unit["commit"] == "c2":
            raise KeyboardInterrupt
        return {"archy": identity}

    monkeypatch.setattr(cf, "measure", measure)
    with pytest.raises(SystemExit) as stopped:
        cf.run()
    assert stopped.value.code == 130
    assert [row["key"] for row in _ledger_rows(tmp_path)] == ["p@c1"]


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(cf.SAMPLE.read_text())


def test_the_committed_sample_has_the_fix_commits_the_pre_registration_counts(committed):
    """94 fix commits of 12 repositories, at most 20 each, every one deleting an
    import line; 70 delete five or fewer."""
    fixes = [unit for unit in committed["units"] if not unit.get("control")]
    per_project = Counter(unit["project"] for unit in fixes)
    assert (committed["message"], committed["per_project"]) == (cf.MESSAGE, cf.PER_PROJECT)
    assert (len(fixes), len(per_project), max(per_project.values())) == (94, 12, 20)
    assert all(unit["deleted"] and all(unit["deleted"].values()) for unit in fixes)
    assert sum(map(cf.focused, fixes)) == 70


def test_the_committed_sample_has_one_focused_control_for_each_focused_fix(committed):
    """70 controls, all focused, none of them also a fix commit."""
    controls = [unit for unit in committed["units"] if unit.get("control")]
    assert len(controls) == 70
    assert all(map(cf.focused, controls))
    assert len({cf.key(unit) for unit in committed["units"]}) == 164
