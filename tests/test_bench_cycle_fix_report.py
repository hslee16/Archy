"""The cycle-fix study (#1262): the outcome of a measured commit, on rows worked by
hand, and the report's readings and bars."""

from __future__ import annotations

import importlib
import json

import pytest

from tests.affected_recall_helpers import IDENTITY

# `bench/` is put on `sys.path` by the helpers imported above.
cf = importlib.import_module("cycle_fix")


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


def _row(child=(), parent=None, **other) -> dict:
    """A measured commit. `other` may give `deleted`, and `parent_no_tc` or
    `child_no_tc` where a scan without type-checking imports differs."""
    parent = [_cycle(edges=[_edge()])] if parent is None else parent
    ok = lambda cycles: {"status": "ok", "cycles": list(cycles)}  # noqa: E731
    return {
        "control": False,
        "deleted": other.get("deleted", {"p/b.py": [3]}),
        "parent": ok(parent),
        "parent_no_type_checking": ok(other.get("parent_no_tc", parent)),
        "child": ok(child),
        "child_no_type_checking": ok(other.get("child_no_tc", child)),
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


def test_a_cycle_archy_had_already_set_aside_on_the_parent_earns_the_fix_no_outcome():
    """The parent's cycle could not fail at import time, or its edge was deferred,
    or the two modules were together only through a type-checking import. The
    child is clean in each, which would otherwise read as gone."""
    soft = [_cycle(import_time=False, edges=[_edge()])]
    assert cf.outcome(_row(parent=soft)) == "parent_labelled"
    deferred = [_cycle(edges=[_edge(deferred=True)])]
    assert cf.outcome(_row(parent=deferred)) == "parent_labelled"
    assert cf.outcome(_row(parent_no_tc=[])) == "parent_type_checking_only"
    elsewhere = [_cycle(modules=("p.a", "p.c"))]
    assert cf.outcome(_row(parent_no_tc=elsewhere)) == "parent_type_checking_only"


def test_one_reported_edge_archy_had_not_set_aside_keeps_the_commit_creditable():
    """Two deleted imports in two cycles of the parent. One cycle could not fail at
    import time and the other could, so the commit is judged by what came after."""
    other = {"source": "p.c", "target": "p.d", "path": "p/c.py", "lines": [5], "deferred": False}
    parent = [
        _cycle(import_time=False, edges=[_edge()]),
        _cycle(modules=("p.c", "p.d"), edges=[other]),
    ]
    row = _row(parent=parent, deleted={"p/b.py": [3], "p/c.py": [5]})
    assert len(cf._hits(row)) == 2
    assert cf.outcome(row) == "gone"


def test_what_archy_says_of_a_pair_is_read_from_the_cycle_that_holds_it():
    """A cycle that cannot fail at import time, of two other modules, beside the
    one that holds the pair and can: still."""
    soft_other = _cycle(import_time=False, modules=("p.c", "p.d"))
    assert cf.outcome(_row(child=[soft_other, _cycle()])) == "still"
    assert cf.outcome(_row(child=[_cycle(), soft_other])) == "still"


def test_a_still_commit_says_whether_the_import_itself_is_still_an_edge():
    eager = _row(child=[_cycle(edges=[_edge(lines=(9,))])])
    assert (cf.outcome(eager), cf.edge_kept(eager)) == ("still", True)
    moved = _row(child=[_cycle()])
    assert (cf.outcome(moved), cf.edge_kept(moved)) == ("still", False)
    assert (cf.still_size(eager), cf.still_size(moved)) == (2, 2)
    apart = _cycle(modules=("p.w", "p.x", "p.y", "p.z"))
    wide = _row(child=[apart, _cycle(modules=("p.a", "p.b", "p.c"))])
    assert cf.still_size(wide) == 3, "the cycle that holds the pair, not the largest one"
    other = {"source": "p.c", "target": "p.d", "path": "p/c.py", "lines": [5], "deferred": False}
    two = [_cycle(edges=[_edge()]), _cycle(modules=("p.c", "p.d", "p.e"), edges=[other])]
    both = _row(parent=two, child=two, deleted={"p/b.py": [3], "p/c.py": [5]})
    assert cf.still_size(both) == 3, "of two reported edges, the larger cycle"
    back = {"source": "p.a", "target": "p.b", "path": "p/b.py", "lines": [1], "deferred": False}
    assert cf.edge_kept(_row(child=[_cycle(edges=[back])])) is False, "the edge the other way"


@pytest.mark.parametrize("broken", cf.SCANS)
@pytest.mark.parametrize("status", ["refused", "crashed", "timed_out", "empty", "unparsed"])
def test_any_of_the_four_scans_not_ok_leaves_the_commit_unmeasured(broken, status):
    row = _row()
    row[broken] = {"status": status, "reason": "boom"}
    assert cf.outcome(row) == "unmeasured"
    assert len(cf.SCANS) == 4


# --- the report --------------------------------------------------------------------------

MADE = {
    "gone": lambda: _row(),
    "still": lambda: _row(child=[_cycle()]),
    "still_kept": lambda: _row(child=[_cycle(edges=[_edge(lines=(9,))])]),
    "labelled": lambda: _row(child=[_cycle(import_time=False)]),
    "parent_labelled": lambda: _row(parent=[_cycle(import_time=False, edges=[_edge()])]),
    "parent_tc": lambda: _row(parent_no_tc=[]),
    "undetected": lambda: _row(parent=[]),
    "near_miss": lambda: _row(deleted={"p/b.py": [4]}),
    "unmeasured": lambda: {**_row(), "child": {"status": "crashed"}},
    "wide": lambda: _row(deleted={"p/b.py": [3, 4, 5, 6, 7, 8]}),
    "control_hit": lambda: {**_row(child=[_cycle()]), "control": True},
    "control_miss": lambda: {**_row(parent=[]), "control": True},
    "control_broken": lambda: {**_row(), "control": True, "child": {"status": "crashed"}},
}


def _rows(project: str = "proj", **counts: int) -> dict[str, dict]:
    """Rows by the name of what they are; `wide` rows delete six import lines."""
    return {
        f"{project}@{name}{n}": MADE[name]() for name, count in counts.items() for n in range(count)
    }


@pytest.fixture
def report(monkeypatch):
    """`cf.report` on a ledger that holds every sampled commit; each focused fix
    commit is a real cycle fix unless `kinds` says otherwise."""

    def run(rows: dict[str, dict], kinds: dict[str, str] | None = None, *, missing: int = 0):
        monkeypatch.setattr(cf, "units", lambda: [{}] * (len(rows) + missing))
        return cf.report(rows, {**dict.fromkeys(rows, cf.REAL), **(kinds or {})})

    return run


def test_the_report_reads_the_real_fixes_and_sets_every_other_commit_apart(report):
    """30 real fixes: 2 unmeasured, 4 undetected (one of them in a file that starts
    an edge of the cycle), 24 detected. Of those 24, archy had set 2 aside on the
    parent, which leaves 22: 16 gone, 3 labelled, 3 still (one with the import still
    an edge). Detected 24 of 28 = 0.8571; missed 4 of 28 = 0.1429; still and
    labelled 3 of 22 = 0.1364; gone 16 of 22 = 0.7273."""
    rows = _rows(gone=16, labelled=3, still=2, still_kept=1, parent_labelled=1, parent_tc=1)
    rows |= _rows(undetected=3, near_miss=1, unmeasured=2, wide=5)
    rows |= _rows(control_hit=1, control_miss=3, control_broken=1)
    rows |= _rows("other", gone=2, undetected=1)
    kinds = dict.fromkeys(_rows("other", gone=2, undetected=1), "not_a_cycle_fix")
    result = report(rows, kinds)
    assert (result["sampled"], result["rows"], result["complete"]) == (43, 43, True)
    assert result["real"] == {
        "rows": 30,
        "measured": 28,
        "detected": 24,
        "detected_share": 0.8571,
        "in_a_cycle": 25,
        "creditable": 22,
        "still_share": 0.1364,
        "gone_share": 0.7273,
        "labelled_share": 0.1364,
        "still_edge_kept": 1,
        "kept_share": 0.0455,
        "still_cycle_sizes": [2, 2, 2],
        "outcomes": {
            "gone": 16,
            "labelled": 3,
            "parent_labelled": 1,
            "parent_type_checking_only": 1,
            "still": 3,
            "undetected": 4,
            "unmeasured": 2,
        },
    }
    assert result["by_project"] == {"proj": result["real"]}
    assert set(result["other_kinds"]) == set(cf.KINDS) - {cf.REAL}
    assert result["other_kinds"]["not_a_cycle_fix"]["outcomes"] == {"gone": 2, "undetected": 1}
    assert result["other_kinds"]["outside_scan"]["rows"] == 0
    assert result["wide"]["outcomes"] == {"gone": 5}
    control = result["control"]
    assert (control["rows"], control["measured"], control["detected"]) == (5, 4, 1)
    assert control["detected_share"] == 0.25
    assert control["outcomes"] == {"still": 1, "undetected": 3, "unmeasured": 1}
    assert result["specific"] is True
    assert result["artifacts"] == []
    assert result["detection"] == {"misses": 4, "miss_share": 0.1429, "reading": "misses"}
    assert result["credit"] == {
        "kept_share": 0.0455,
        "still_share": 0.1364,
        "labelled_share": 0.1364,
        "reading": "credited",
        "label": "in_use",
    }


def test_a_focused_fix_commit_without_a_label_stops_the_report(report, monkeypatch):
    monkeypatch.setattr(cf, "units", lambda: [{}])
    with pytest.raises(KeyError):
        cf.report(_rows(gone=1), {})
    assert cf.report(_rows(wide=1, control_hit=1), {})["wide"]["rows"] == 1


def test_the_readings_are_withheld_until_every_sampled_commit_has_a_row(report):
    result = report(_rows(gone=30), missing=1)
    assert result["complete"] is False
    assert result["detection"] == result["credit"] == {"reading": "withheld"}
    assert result["real"]["detected"] == 30, "the counts are still printed"


def test_the_detection_bar_is_five_percent_of_the_real_fixes(report):
    """19 detected and 1 miss is 0.05, at the bar; 18 and 2 is 0.1, over it."""
    at = report(_rows(gone=19, undetected=1))["detection"]
    assert at == {"misses": 1, "miss_share": 0.05, "reading": "reports"}
    over = report(_rows(gone=18, undetected=2))["detection"]
    assert (over["miss_share"], over["reading"]) == (0.1, "misses")


def test_a_commit_of_another_kind_is_no_miss(report):
    """Two undetected commits, one of them labelled as no cycle fix: 1 miss of 20."""
    rows = _rows(gone=19, undetected=2)
    result = report(rows, {"proj@undetected1": "not_a_cycle_fix"})
    assert result["detection"] == {"misses": 1, "miss_share": 0.05, "reading": "reports"}


def test_the_credit_bars_are_a_fifth_with_the_edge_kept_and_a_tenth_labelled(report):
    """Of 20 creditable: 4 with the removed import still an edge is 0.2 (credited),
    5 is 0.25 (not). 2 labelled is 0.1 (in use), 1 is 0.05 (rare). A still commit
    whose import is gone does not count against the bar: 8 of those is credited."""
    at = report(_rows(gone=14, still_kept=4, labelled=2))["credit"]
    assert (at["kept_share"], at["reading"], at["label"]) == (0.2, "credited", "in_use")
    over = report(_rows(gone=14, still_kept=5, labelled=1))["credit"]
    assert (over["kept_share"], over["reading"], over["label"]) == (0.25, "not_credited", "rare")
    moved = report(_rows(gone=10, still=8, labelled=2))["credit"]
    assert (moved["kept_share"], moved["still_share"], moved["reading"]) == (0.0, 0.4, "credited")


def test_a_cycle_set_aside_on_the_parent_is_not_among_the_creditable(report):
    """20 detected, 4 of them still: 0.2 of 20. With 5 more whose cycle the parent
    had already set aside the share is unchanged, where 4 of 25 would be 0.16."""
    rows = _rows(gone=16, still=4, parent_labelled=3, parent_tc=2)
    real = report(rows)["real"]
    assert (real["detected"], real["creditable"], real["still_share"]) == (25, 20, 0.2)


def test_too_few_commits_give_no_reading(report):
    """19 measured real fixes is under the floor, whatever the unmeasured and the
    other kinds add; 20 measured with 19 creditable is under the credit floor only."""
    rows = _rows(gone=19, unmeasured=3) | _rows("other", gone=5)
    few = report(rows, dict.fromkeys(_rows("other", gone=5), "not_static"))
    assert few["detection"] == {"reading": "inconclusive"}
    assert few["credit"] == {"reading": "inconclusive"}
    some = report(_rows(gone=19, parent_labelled=1))
    assert some["detection"]["reading"] == "reports"
    assert some["credit"] == {"reading": "inconclusive"}
    assert (cf.MIN_REAL, cf.MIN_CREDITABLE) == (20, 20)


def test_detected_says_something_only_if_controls_are_detected_ten_points_less(report):
    """Real fixes all detected (1.0). Controls at 9 of 10 (0.9) are ten points
    under; at 19 of 20 (0.95) they are not. No measured control: nothing to say."""
    real = _rows(gone=20)
    assert report(real | _rows(control_hit=9, control_miss=1))["specific"] is True
    assert report(real | _rows(control_hit=19, control_miss=1))["specific"] is False
    assert report(real | _rows(control_broken=2))["specific"] is None
    assert report(_rows(control_hit=1))["specific"] is None


def test_numbers_shaped_like_a_harness_fault_are_listed(report):
    """One project whose 3 commits all came out the same, one with nothing
    measured, one too small to say, and a detected share of exactly 1.0."""
    rows = _rows("same", gone=3) | _rows("broken", unmeasured=2) | _rows("small", gone=2)
    assert report(rows)["artifacts"] == [
        "broken: every commit is unmeasured",
        "same: all 3 commits are gone",
        "detected share of real fixes is exactly 1.0",
    ]
    assert report(_rows(undetected=1, near_miss=1))["artifacts"] == [
        "detected share of real fixes is exactly 0.0"
    ]
    mixed = report(_rows(gone=3, undetected=1) | _rows("b", gone=1, still=1, labelled=1))
    assert mixed["artifacts"] == []


def test_the_report_prints_the_papers_two_figures(report):
    assert report({})["paper"] == {"pylint_reported": "14 of 30", "pylint_cleared": "4 of 30"}


def test_the_report_stage_reads_the_ledger_and_the_labels(tmp_path, monkeypatch, capsys):
    """Two sampled commits, one of them measured: one row, and no reading yet."""
    unit_list = [{"project": "p", "commit": c, "deleted": {"p/b.py": [3]}} for c in ("c1", "c2")]
    monkeypatch.setattr(cf, "STATE", tmp_path / "state")
    monkeypatch.setattr(cf, "units", lambda: unit_list)
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p@c1": {"label": cf.REAL, "why": "says so"}}))
    monkeypatch.setattr(cf, "LABELS", labels)
    cf._ledger().record("p@c1", {**_row(), "archy": IDENTITY}, status="ok")
    cf._ledger().record("p@c2", {"error": "boom"}, status="error")
    cf._report_stage()
    printed = json.loads(capsys.readouterr().out)
    assert (printed["sampled"], printed["rows"], printed["complete"]) == (2, 1, False)
    assert printed["real"]["outcomes"] == {"gone": 1}
