"""The cycle-fix study (#1262): the outcome of a measured commit, on rows worked by
hand, and the report's readings and bars."""

from __future__ import annotations

import importlib
import json

import pytest

from tests.affected_recall_helpers import IDENTITY

# `bench/` is put on `sys.path` by the helpers imported above.
cf = importlib.import_module("cycle_fix")


def _edge(source: str = "p.b", target: str = "p.a", **said) -> dict:
    """An edge of a reported cycle; by default the import of `p.a` on line 3 of
    `p/b.py`, which is the line the default row deletes."""
    return {
        "source": source,
        "target": target,
        "path": said.get("path", f"{source.replace('.', '/')}.py"),
        "lines": list(said.get("lines", (3,))),
        "deferred": said.get("deferred", False),
    }


def _cycle(*edges: dict, import_time: bool = True, modules: tuple[str, ...] = ()) -> dict:
    ends = {end for edge in edges for end in (edge["source"], edge["target"])}
    return {
        "modules": sorted(ends | set(modules)),
        "import_time": import_time,
        "edges": list(edges),
    }


def _row(child=(), parent=None, **other) -> dict:
    """A measured commit that deletes line 3 of `p/b.py`. `other` may give
    `deleted`, `internal` (how many deleted lines import a module of the project)
    and `parent_no_tc` or `child_no_tc` where the scan without type-checking
    imports differs from the one with them."""
    parent = [_cycle(_edge())] if parent is None else parent
    ok = lambda cycles: {"status": "ok", "cycles": list(cycles)}  # noqa: E731
    return {
        "archy": IDENTITY,
        "control": False,
        "deleted": other.get("deleted", {"p/b.py": [3]}),
        "internal": other.get("internal", 1),
        "parent": ok(parent),
        "parent_no_type_checking": ok(other.get("parent_no_tc", parent)),
        "child": ok(child),
        "child_no_type_checking": ok(other.get("child_no_tc", child)),
    }


AGAIN = _edge(lines=(9,))  # the same import, on another line of the commit
RING = _cycle(modules=("p.a", "p.b", "p.c"))  # both modules in a cycle, the edge not kept


# --- the outcome of one commit -----------------------------------------------------------


def test_the_outcome_follows_the_import_and_not_the_cycle_its_modules_are_in():
    """The deleted import is no edge of a cycle on the commit: gone, whether its two
    modules are out of every cycle or still in one."""
    assert cf.outcome(_row()) == "gone"
    assert cf.outcome(_row(child=[RING])) == "gone"
    assert cf.outcome(_row(child=[_cycle(AGAIN)])) == "kept"
    back = _edge("p.a", "p.b", path="p/b.py")
    assert cf.outcome(_row(child=[_cycle(back)])) == "gone", "an import the other way"


def test_an_import_archy_now_calls_deferred_is_labelled():
    assert cf.outcome(_row(child=[_cycle(_edge(deferred=True))])) == "labelled"
    assert cf.outcome(_row(child=[_cycle(AGAIN, import_time=False)])) == "labelled"


def test_an_import_moved_under_type_checking_is_gone_without_it_even_inside_a_ring():
    """With type-checking imports the edge is still reported. Without them it is
    not, though a ring of other imports keeps the two modules in one cycle."""
    typed = [_cycle(AGAIN, modules=("p.c",))]
    assert cf.outcome(_row(child=typed, child_no_tc=[])) == "gone_without_type_checking"
    assert cf.outcome(_row(child=typed, child_no_tc=[RING])) == "gone_without_type_checking"


def test_an_import_archy_had_already_set_aside_on_the_parent_earns_no_outcome():
    """The parent's edge was deferred, or in a cycle that could not fail, or an
    edge only through a type-checking import (here too inside a ring). The commit
    is clean in each, which would otherwise read as gone."""
    assert cf.outcome(_row(parent=[_cycle(_edge(deferred=True))])) == "parent_labelled"
    assert cf.outcome(_row(parent=[_cycle(_edge(), import_time=False)])) == "parent_labelled"
    assert cf.outcome(_row(parent_no_tc=[])) == "parent_type_checking_only"
    assert cf.outcome(_row(parent_no_tc=[RING])) == "parent_type_checking_only"


def test_of_two_deleted_imports_the_commit_takes_the_one_that_changed_most():
    """`b` lost its imports of `a` and of `c`, one line each."""
    to_c = _edge("p.b", "p.c", lines=(5,))
    parent = [_cycle(_edge(), to_c)]
    deleted = {"p/b.py": [3, 5]}
    row = lambda child: _row(parent=parent, deleted=deleted, child=child)  # noqa: E731
    assert len(cf._hits(row([]))) == 2
    assert cf.outcome(row([_cycle(to_c)])) == "gone", "`from p import a, c` cut to `c`"
    assert cf.outcome(row([_cycle(_edge(), to_c)])) == "kept"
    assert cf.outcome(row([_cycle(_edge(deferred=True), to_c)])) == "labelled"


def test_an_import_that_is_gone_outranks_one_that_is_gone_only_without_type_checking():
    """`b` lost its imports of `a` and of `c`. On the commit the import of `a` is an
    edge only with type-checking imports, and the import of `c` is no edge at all."""
    to_c = _edge("p.b", "p.c", lines=(5,))
    row = _row(
        parent=[_cycle(_edge(), to_c)],
        deleted={"p/b.py": [3, 5]},
        child=[_cycle(AGAIN)],
        child_no_tc=[],
    )
    assert {pair["fate"] for pair in cf.pairs(row)} == {"gone", "gone_without_type_checking"}
    assert cf.outcome(row) == "gone"
    assert cf.FATES.index("gone") < cf.FATES.index("gone_without_type_checking")


def test_an_import_set_aside_on_the_parent_does_not_decide_for_one_that_was_not():
    """The import of `a` was deferred on the parent and is still there; the import
    of `c` could fail and is gone. Then both set aside, in two ways."""
    soft, to_c = _edge(deferred=True), _edge("p.b", "p.c", lines=(5,))
    deleted = {"p/b.py": [3, 5]}
    mixed = _row(parent=[_cycle(soft, to_c)], deleted=deleted, child=[_cycle(soft)])
    assert cf.outcome(mixed) == "gone"
    kept = _row(parent=[_cycle(soft, to_c)], deleted=deleted, child=[_cycle(soft, to_c)])
    assert cf.outcome(kept) == "kept"
    aside = _row(parent=[_cycle(soft, to_c)], deleted=deleted, parent_no_tc=[_cycle(soft)])
    assert cf.outcome(aside) == "parent_type_checking_only"


def test_an_import_archy_reports_twice_can_fail_if_either_report_says_so():
    """Two entries for the same import, one of them deferred."""
    for both in ([AGAIN, _edge(deferred=True)], [_edge(deferred=True), AGAIN]):
        assert cf.outcome(_row(child=[_cycle(*both)])) == "kept"


def test_each_reported_edge_is_listed_with_what_archy_said_before_and_after():
    row = _row(child=[_cycle(AGAIN, modules=("p.c", "p.d"))])
    assert cf.pairs(row) == [
        {"source": "p.b", "target": "p.a", "before": None, "fate": "kept", "cycle_size_after": 4}
    ]
    apart = _cycle(modules=("p.w", "p.x", "p.y", "p.z", "p.a"))
    assert cf.pairs(_row(child=[apart]))[0]["cycle_size_after"] == 0
    other_end = _cycle(modules=("p.w", "p.b"))
    assert cf.pairs(_row(child=[other_end]))[0]["cycle_size_after"] == 0, "only `p.b` is in it"
    assert cf.pairs(_row(child=[apart, RING]))[0]["cycle_size_after"] == 3


def test_a_parent_edge_on_another_line_or_in_another_file_is_no_hit():
    assert cf.outcome(_row(deleted={"p/b.py": [4]})) == "undetected"
    assert cf.outcome(_row(deleted={"p/c.py": [3]})) == "undetected"
    assert cf.outcome(_row(parent=[])) == "undetected"


def test_a_hit_is_read_from_the_scan_with_type_checking_imports():
    """The parent's edge exists only with them: still a hit, and set aside."""
    row = _row(parent_no_tc=[])
    assert cf._hits(row) == [("p.b", "p.a")]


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
    "kept": lambda: _row(child=[_cycle(AGAIN)]),
    "gone_without_tc": lambda: _row(child=[_cycle(AGAIN)], child_no_tc=[]),
    "labelled": lambda: _row(child=[_cycle(_edge(deferred=True))]),
    "parent_labelled": lambda: _row(parent=[_cycle(_edge(deferred=True))]),
    "parent_tc": lambda: _row(parent_no_tc=[]),
    "undetected": lambda: _row(parent=[]),
    "near_miss": lambda: _row(deleted={"p/b.py": [4]}),
    "unmeasured": lambda: {**_row(), "child": {"status": "crashed"}},
    "wide": lambda: _row(deleted={"p/b.py": [3, 4, 5, 6, 7, 8]}),
    "control_hit": lambda: {**_row(child=[_cycle(AGAIN)]), "control": True},
    "control_miss": lambda: {**_row(parent=[]), "control": True},
    "control_broken": lambda: {**_row(), "control": True, "child": {"status": "crashed"}},
    "control_external": lambda: {**_row(parent=[], internal=0), "control": True},
    "control_unsaid": lambda: {**_row(parent=[], internal=None), "control": True},
}


def _rows(project: str = "proj", **counts: int) -> dict[str, dict]:
    """Rows by the name of what they are; `wide` rows delete six import lines."""
    return {
        f"{project}@{name}{n}": MADE[name]() for name, count in counts.items() for n in range(count)
    }


def _control_unit(control: str, fix: str) -> dict:
    project, commit = control.split("@")
    return {"project": project, "commit": commit, "control": True, "for": fix.split("@")[1]}


@pytest.fixture
def report(monkeypatch):
    """`cf.report` on a ledger that holds every sampled commit; each focused fix
    commit is a real cycle fix unless `kinds` says otherwise. `drawn_for` names
    the fix each control was drawn for."""

    def run(rows, kinds=None, *, missing: int = 0, drawn_for=None, doubt=()):
        drawn = [_control_unit(control, fix) for control, fix in (drawn_for or {}).items()]
        rest = [{}] * (len(rows) + missing - len(drawn))
        monkeypatch.setattr(cf, "units", lambda: [*drawn, *rest])
        labelled = {**dict.fromkeys(rows, cf.REAL), **(kinds or {})}
        return cf.report(rows, labelled, frozenset(doubt))

    return run


def test_the_report_reads_the_real_fixes_and_sets_every_other_commit_apart(report):
    """30 real fixes: 2 unmeasured, 4 undetected (one of them in a file that starts
    an edge of the cycle), 24 detected. Of those 24, archy had set 2 aside on the
    parent, which leaves 22: 16 gone, 3 labelled, 3 kept. Detected 24 of 28 =
    0.8571; missed 4 of 28 = 0.1429; kept and labelled 3 of 22 = 0.1364; gone 16
    of 22 = 0.7273."""
    rows = _rows(gone=16, labelled=3, kept=3, parent_labelled=1, parent_tc=1)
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
        "kept_share": 0.1364,
        "gone_share": 0.7273,
        "labelled_share": 0.1364,
        "outcomes": {
            "gone": 16,
            "kept": 3,
            "labelled": 3,
            "parent_labelled": 1,
            "parent_type_checking_only": 1,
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
    assert control["outcomes"] == {"kept": 1, "undetected": 3, "unmeasured": 1}
    assert result["artifacts"] == []
    detection = result["detection"]
    assert (detection["misses"], detection["miss_share"]) == (4, 0.1429)
    assert detection["reading"] == "misses"
    assert result["credit"] == {
        "kept_share": 0.1364,
        "labelled_share": 0.1364,
        "reading": "credited",
        "label": "in_use",
    }


def test_the_report_names_every_commit_with_its_group_and_its_edges(report):
    rows = _rows(kept=1, unmeasured=1, wide=1, control_miss=1) | _rows("other", gone=1)
    table = report(rows, {"other@gone0": "preventive"})["commits"]
    assert [(line["commit"], line["group"], line["outcome"]) for line in table] == [
        ("other@gone0", "preventive", "gone"),
        ("proj@control_miss0", "control", "undetected"),
        ("proj@kept0", cf.REAL, "kept"),
        ("proj@unmeasured0", cf.REAL, "unmeasured"),
        ("proj@wide0", "wide", "gone"),
    ]
    assert table[2]["pairs"] == cf.pairs(rows["proj@kept0"])
    assert table[2]["pairs"][0]["fate"] == "kept"
    assert table[3]["pairs"] == [], "a commit with a failed scan has no edges to list"
    assert table[3]["unmeasured"] == {"child": "crashed: "}
    assert table[2]["unmeasured"] == {}


def test_an_unmeasured_commit_says_which_scans_failed_and_why(report):
    row = {**_row(), "parent": {"status": "refused", "reason": "Error: two files, one name"}}
    row["child_no_type_checking"] = {"status": "timed_out", "reason": "passed its limit"}
    (line,) = report({"proj@x": row})["commits"]
    assert line["unmeasured"] == {
        "parent": "refused: Error: two files, one name",
        "child_no_type_checking": "timed_out: passed its limit",
    }


def test_the_report_names_the_archy_that_wrote_its_rows(report):
    rows = _rows(gone=2)
    assert report(rows)["archy"] == [IDENTITY]
    other = {**IDENTITY, "commit": "another"}
    rows["proj@gone1"] = {**rows["proj@gone1"], "archy": other}
    assert report(rows)["archy"] == [IDENTITY, other]


def test_gone_only_without_type_checking_is_not_in_the_gone_share(report):
    """10 creditable: 6 gone, 3 gone only without type-checking imports, 1 kept."""
    real = report(_rows(gone=6, gone_without_tc=3, kept=1))["real"]
    assert (real["creditable"], real["gone_share"], real["kept_share"]) == (10, 0.6, 0.1)
    assert real["outcomes"]["gone_without_type_checking"] == 3


def test_a_focused_fix_commit_with_no_label_or_an_unknown_one_stops_the_report(monkeypatch):
    monkeypatch.setattr(cf, "units", lambda: [{}])
    with pytest.raises(KeyError):
        cf.report(_rows(gone=1), {})
    with pytest.raises(SystemExit, match="cycel_fix"):
        cf.report(_rows(gone=1), {"proj@gone0": "cycel_fix"})
    assert cf.report(_rows(wide=1, control_hit=1), {})["wide"]["rows"] == 1


def test_the_readings_are_withheld_until_every_sampled_commit_has_a_row(report):
    real = _rows(gone=30)
    nine = _rows(control_hit=9, control_miss=1)
    result = report(real | nine, missing=1, drawn_for=_drawn(nine, real))
    assert result["complete"] is False
    assert result["detection"] == result["credit"] == {"reading": "withheld"}
    assert result["specific"] is None
    assert result["real"]["detected"] == 30, "the counts are still printed"
    whole = report(real | nine, drawn_for=_drawn(nine, real))
    assert whole["specific"] is True, "the same rows, with none missing"
    assert whole["detection"]["reading"] == "reports"


def test_the_detection_bar_is_five_percent_of_the_real_fixes(report):
    """19 detected and 1 miss is 0.05, at the bar; 18 and 2 is 0.1, over it."""
    at = report(_rows(gone=19, undetected=1))["detection"]
    assert at == {
        "misses": 1,
        "miss_share": 0.05,
        "misses_without_doubt": 1,
        "miss_share_without_doubt": 0.05,
        "reading": "reports",
    }
    over = report(_rows(gone=18, undetected=2))["detection"]
    assert (over["miss_share"], over["reading"]) == (0.1, "misses")


def test_a_miss_cannot_hide_behind_commits_labelled_in_doubt(report):
    """19 detected and 1 miss is at the bar. With 10 of the detected labelled in
    doubt, the 10 sure commits hold the miss: 1 of 10 is 0.1, over the bar, and
    that share is the one read. Doubt on the miss itself leaves 0 of 19 sure
    misses, and the share over all 20 (0.05) is still the one read."""
    rows = _rows(gone=19, undetected=1)
    detected = [name for name in rows if "gone" in name]
    (miss,) = set(rows) - set(detected)

    hidden = report(rows, doubt=detected[:10])
    assert hidden["real_without_doubt"]["measured"] == 10
    assert hidden["detection"]["miss_share"] == 0.05
    assert hidden["detection"]["misses_without_doubt"] == 1
    assert hidden["detection"]["miss_share_without_doubt"] == 0.1
    assert hidden["detection"]["reading"] == "misses"

    doubtful = report(rows, doubt=[miss])["detection"]
    assert (doubtful["misses_without_doubt"], doubtful["miss_share_without_doubt"]) == (0, 0.0)
    assert doubtful["reading"] == "reports"

    every = report(rows, doubt=rows)["detection"]
    assert (every["miss_share_without_doubt"], every["reading"]) == (None, "reports")


def test_doubt_on_the_misses_themselves_does_not_take_them_out_of_the_reading(report):
    """18 detected and 2 misses, both labelled in doubt: none of the 18 sure commits
    is a miss, and the 2 of 20 (0.1) over all real fixes still fail the bar."""
    rows = _rows(gone=18, undetected=2)
    misses = [name for name in rows if "undetected" in name]
    detection = report(rows, doubt=misses)["detection"]
    assert (detection["miss_share"], detection["miss_share_without_doubt"]) == (0.1, 0.0)
    assert detection["reading"] == "misses"


def test_the_table_of_commits_says_which_labels_were_given_in_doubt(report):
    rows = _rows(gone=2)
    first, second = sorted(rows)
    table = report(rows, doubt=[second])["commits"]
    assert [(line["commit"], line["doubt"]) for line in table] == [(first, False), (second, True)]


def test_a_commit_of_another_kind_is_no_miss(report):
    """Two undetected commits, one of them labelled as a fix made elsewhere: 1 miss
    of 20."""
    result = report(_rows(gone=19, undetected=2), {"proj@undetected1": "fix_elsewhere"})
    detection = result["detection"]
    assert (detection["misses"], detection["miss_share"]) == (1, 0.05)
    assert detection["reading"] == "reports"


def test_the_credit_bars_are_a_fifth_kept_and_a_tenth_labelled(report):
    """Of 20 creditable: 4 kept is 0.2 (credited), 5 is 0.25 (not). 2 labelled is
    0.1 (in use), 1 is 0.05 (rare)."""
    at = report(_rows(gone=14, kept=4, labelled=2))["credit"]
    assert (at["kept_share"], at["reading"], at["label"]) == (0.2, "credited", "in_use")
    over = report(_rows(gone=14, kept=5, labelled=1))["credit"]
    assert (over["kept_share"], over["reading"], over["label"]) == (0.25, "not_credited", "rare")


def test_an_import_set_aside_on_the_parent_is_not_among_the_creditable(report):
    """20 creditable, 4 of them kept: 0.2. With 5 more that archy had already set
    aside the share is unchanged, where 4 of 25 would be 0.16."""
    real = report(_rows(gone=16, kept=4, parent_labelled=3, parent_tc=2))["real"]
    assert (real["detected"], real["creditable"], real["kept_share"]) == (25, 20, 0.2)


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


def _drawn(controls: dict[str, dict], fixes: dict[str, dict]) -> dict[str, str]:
    """Each control paired with a fix, in order."""
    return dict(zip(controls, fixes, strict=False))


def test_detected_says_something_only_if_the_fixes_own_controls_are_ten_points_under(report):
    """Real fixes all detected (1.0). Their controls at 9 of 10 (0.9) are ten points
    under; at 19 of 20 (0.95) they are not. No measured control: nothing to say."""
    real = _rows(gone=20)
    nine = _rows(control_hit=9, control_miss=1)
    assert report(real | nine, drawn_for=_drawn(nine, real))["specific"] is True
    nineteen = _rows(control_hit=19, control_miss=1)
    assert report(real | nineteen, drawn_for=_drawn(nineteen, real))["specific"] is False
    broken = _rows(control_broken=2)
    assert report(real | broken, drawn_for=_drawn(broken, real))["specific"] is None
    assert report(real | nine)["specific"] is None, "controls drawn for no real fix"


def test_a_control_drawn_for_a_commit_of_another_kind_is_not_compared(report):
    """10 controls drawn for the real fixes, all detected, and 10 drawn for commits
    that are no cycle fix, none detected. Together they are at 0.5; the real fixes'
    own are at 1.0, level with the fixes."""
    real, other = _rows(gone=10), _rows("other", gone=10)
    hits, misses = _rows(control_hit=10), _rows("other", control_miss=10)
    result = report(
        real | other | hits | misses,
        dict.fromkeys(other, "not_a_cycle_fix"),
        drawn_for=_drawn(hits, real) | _drawn(misses, other),
    )
    assert result["control"]["detected_share"] == 0.5
    assert result["control_of_real"]["detected_share"] == 1.0
    assert result["specific"] is False
    apart = result["control_of_other_kinds"]
    assert (apart["rows"], apart["detected_share"]) == (10, 0.0)


def test_a_control_that_deletes_no_import_of_the_project_is_not_compared(report):
    """20 real fixes, all detected. Of their controls, 20 delete an import of the
    project and 19 of those are detected (0.95: not ten points under). The other
    10 delete only imports of other libraries, or lines the trace could not read,
    and can never be detected; counted, they would put the controls at 19 of 30
    (0.6333) and "specific" would be true for no reason."""
    real = _rows(gone=30)
    own = _rows(control_hit=19, control_miss=1, control_external=6, control_unsaid=4)
    result = report(real | own, drawn_for=_drawn(own, real))
    assert result["control_of_real"]["rows"] == 30
    assert result["control_of_real"]["detected_share"] == 0.6333
    compared = result["control_of_real_compared"]
    assert (compared["rows"], compared["detected_share"]) == (20, 0.95)
    assert result["specific"] is False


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
    mixed = report(_rows(gone=3, undetected=1) | _rows("b", gone=1, kept=1, labelled=1))
    assert mixed["artifacts"] == []


def test_the_report_prints_the_papers_two_figures(report):
    assert report({})["paper"] == {"pylint_reported": "14 of 30", "pylint_cleared": "4 of 30"}


def test_the_report_stage_reads_the_ledger_and_the_labels(tmp_path, monkeypatch, capsys):
    """Two sampled commits, one of them measured and labelled in doubt: one row,
    none without doubt, and no reading yet."""
    unit_list = [{"project": "p", "commit": c, "deleted": {"p/b.py": [3]}} for c in ("c1", "c2")]
    monkeypatch.setattr(cf, "STATE", tmp_path / "state")
    monkeypatch.setattr(cf, "units", lambda: unit_list)
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p@c1": {"label": cf.REAL, "doubt": True, "why": "says so"}}))
    monkeypatch.setattr(cf, "LABELS", labels)
    cf._ledger().record("p@c1", {**_row(), "archy": IDENTITY}, status="ok")
    cf._ledger().record("p@c2", {"error": "boom"}, status="error")
    cf._report_stage()
    printed = json.loads(capsys.readouterr().out)
    assert (printed["sampled"], printed["rows"], printed["complete"]) == (2, 1, False)
    assert printed["real"]["outcomes"] == {"gone": 1}
    assert printed["real_without_doubt"]["rows"] == 0
    assert [(line["commit"], line["doubt"]) for line in printed["commits"]] == [("p@c1", True)]
