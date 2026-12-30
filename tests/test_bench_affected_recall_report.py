"""The report of the `affected` recall study (#1177): judging selections and the
fixed verdict rule, on ledger rows worked by hand.
"""

from __future__ import annotations

import pytest

from tests.affected_recall_helpers import (
    CRASHED,
    IDENTITY,
    REFUSED,
    USAGE,
    ar,
    arm,
    one_sample,
    row,
)

AGREES = "agrees with the reference"
DEFECTS = "graph defects: safe on fewer commits than the reference"
NOT_SAFE = "not safe as a selector"
UNTESTED = "safe on this sample by selecting nearly everything; its narrowing is untested"


@pytest.mark.parametrize(
    ("rate", "answered", "judged", "expected"),
    [
        (1.0, 0.9499, 449, "inconclusive: too few commits answered"),
        (1.0, 0.95, 299, "inconclusive: too few selections to judge"),
        (0.99, 0.95, 300, AGREES),
        (0.9899, 1.0, 449, DEFECTS),
        (0.95, 1.0, 449, DEFECTS),
        (0.9499, 1.0, 449, NOT_SAFE),
    ],
)
def test_the_reading_follows_the_fixed_bars(rate, answered, judged, expected):
    assert ar._reading(rate, answered, judged) == expected


@pytest.mark.parametrize(
    ("safe", "judged", "expected"),
    [
        (29, 29, "uninformative: 29 narrow selections with a truth set, under 30"),
        (28, 29, "left tests out: 1 of 29 narrow selections with a truth set"),
        (30, 30, AGREES),
        (29, 30, DEFECTS),
        (28, 30, NOT_SAFE),
    ],
)
def test_the_narrow_reading_needs_thirty_to_agree_and_none_to_say_a_test_was_left_out(
    safe, judged, expected
):
    """29 of 30 is 0.967, between the bars; 28 of 30 is 0.933, under both. Under 30
    the bars are not read, but one unsafe selection of 29 is still said."""
    assert ar._narrow_reading(safe, judged) == expected


@pytest.mark.parametrize(
    ("reading", "narrow", "unsafe", "expected"),
    [
        ("inconclusive: too few commits answered", AGREES, 0, "nothing: the run is inconclusive"),
        (AGREES, AGREES, 1, "safe on this sample"),
        (AGREES, "uninformative: 3 narrow selections with a truth set, under 30", 0, UNTESTED),
        (AGREES, "uninformative: 3 narrow selections with a truth set, under 30", 1, "not safe"),
        (AGREES, "left tests out: 1 of 3 narrow selections with a truth set", 1, "not safe"),
        (AGREES, DEFECTS, 1, "not safe"),
        (DEFECTS, AGREES, 5, "not safe"),
        (DEFECTS, "uninformative: 0 narrow selections with a truth set, under 30", 0, "not safe"),
    ],
)
def test_safe_may_be_said_only_when_both_readings_agree(reading, narrow, unsafe, expected):
    """ "Untested" needs the main reading to agree and no selection at all to have left
    a test out: an unsafe selection that is nearly the whole suite sits outside the
    narrow reading and still forbids it."""
    assert ar._claim(reading, narrow, unsafe).startswith(expected)


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        (["a", "b", "c", "d"], "whole"),
        (["a", "b", "c", "d", "e"], "whole"),
        (["a", "b", "c", "tests/helper.py"], "near_whole"),
        (["a", "b"], "near_whole"),
        (["a", "x", "y", "z"], "narrow"),
        ([], "narrow"),
    ],
)
def test_breadth_counts_the_datasets_test_files_against_the_commits_four(selected, expected):
    """The commit has 4 test files and the dataset names a to e for the project.
    4 or more of them is the whole suite; 2 or 3 is half or more; 1 or 0 is narrow.
    A file the dataset does not name is not counted."""
    judged = row("c", [], arm(selected), arm([]))
    assert ar.breadth(judged, "unbounded", {"a", "b", "c", "d", "e"}) == expected


@pytest.fixture
def judged(monkeypatch) -> dict:
    """The report on project `one`, 4 test files a commit, a sample of 9 of which 8
    are recorded:

    - s1: truth a, b. Unbounded selects a, b, c and a helper that is no test: 3 of
      4, near the whole suite, safe. Depth 5 selects a: narrow, unsafe.
    - s2: truth c, 3 commits from its parent; the reference chose only a and d.
      Both arms select d: narrow and unsafe in both.
    - s3: truth c. Unbounded selects a, b, c, d, the whole suite, and archy says a
      conftest changed: safe. Depth 5 selects d: narrow, unsafe.
    - s4: no truth; the reference chose only e. Unbounded selects e, depth 5
      nothing: safe, and not judged. Its row carries the same whole-suite reason as
      s3, so the reason counts 2.
    - h1: truth a, c. Unbounded selects a, b: half the suite, and unsafe. Depth 5
      is refused, so that arm does not judge it.
    - r1: unbounded refused, with c as its truth set and as the reference's only
      choice, and a reason of its own, none of which may be counted; depth 5 says
      something else. k1: crashed. f1: a command line archy did not accept, a
      failure. never: no row.

    Unbounded: 5 selections, 3 safe; 4 with a truth set, 2 safe: rate 2/4. One is the
    whole suite (s3); s1 and h1 are near it, one of them safe; s2 is the one narrow
    selection with a truth set, and it is unsafe. It chose 3 + 1 + 4 + 1 + 2 = 11 of
    20 test files: skipped 0.45. The reference chose 4 + 2 + 4 + 1 + 4 = 15: skipped
    0.25. Its narrow selections with a truth set, among the commits with a
    selection, are s2 alone: 2 files where unbounded chose 1.
    Depth 5: 4 selections, 1 safe, 0 of 3 with truth, all narrow; chose
    1 + 1 + 1 + 0 = 3 of 16: skipped 0.8125.
    Answered: 5 + 1 + 1 of 9 = 0.78, over the bar of 0.7 set here only because the
    refusal and the crash both count.
    By span: s1, s3 and h1 are one commit from the parent (3 with truth, 2 safe);
    s2 is a range (1 with truth, 0 safe).
    The canary c is in the truth of s2, s3 and h1, and selected on s3 only.
    """
    monkeypatch.setattr(ar, "MIN_JUDGED", 3)
    monkeypatch.setattr(ar, "MIN_ANSWERED", 0.7)
    monkeypatch.setattr(ar, "MIN_NARROW", 2)
    monkeypatch.setattr(ar, "CANARIES", (("one", "c"), ("two", "c")))
    rows = [
        row("s1", ["a", "b"], arm(["a", "b", "c", "tests/helper.py"]), arm(["a"])),
        row("s2", ["c"], arm(["d"]), arm(["d"]), span=3, reference=["a", "d"]),
        row("s3", ["c"], arm(["a", "b", "c", "d"]), arm(["d"]), reason="conftest changed"),
        row("s4", [], arm(["e"]), arm([]), reason="conftest changed", reference=["e"]),
        row("h1", ["a", "c"], arm(["a", "b"]), REFUSED),
        row("r1", ["c"], REFUSED, arm([], 2, "Error: other"), reason="refused", reference=["c"]),
        row("k1", ["a"], CRASHED, CRASHED),
        row("f1", ["a"], USAGE, USAGE),
    ]
    sample = one_sample("s1", "s2", "s3", "s4", "h1", "r1", "k1", "f1", "never")
    return ar.report({"one": rows}, sample)


def test_report_lists_what_stopped_or_never_answered(judged):
    assert (judged["sample"], judged["selections"]) == (9, 5)
    assert judged["refusals"] == {"one: Error: 5 module names map to more than one file": ["r1"]}
    assert judged["crashes"] == {"one: RuntimeError: boom": ["k1"]}
    assert judged["unanswered"] == ["one@f1", "one@never"]
    assert judged["archy"] == [IDENTITY]


def test_report_judges_each_arm_on_its_own_selections(judged):
    unbounded = judged["arms"]["unbounded"]
    assert unbounded["per_project"]["one"] == {
        "commits": 5,
        "safe": 3,
        "with_truth": 4,
        "safe_with_truth": 2,
        "whole_suite": 1,
        "near_whole_with_truth": 2,
        "near_whole_safe_with_truth": 1,
        "narrow_with_truth": 1,
        "narrow_safe_with_truth": 0,
        "chosen": 11,
        "reference_chosen": 15,
        "test_files": 20,
        "skipped": pytest.approx(0.45),
        "reference_skipped": pytest.approx(0.25),
    }
    assert unbounded["all"]["mean_skipped"] == pytest.approx(0.45)
    assert unbounded["all"]["mean_reference_skipped"] == pytest.approx(0.25)
    assert (unbounded["misses"], unbounded["missed_files"]) == ({"one:c": ["s2", "h1"]}, 1)
    depth5 = judged["arms"]["depth5"]["all"]
    assert (depth5["commits"], depth5["safe"], depth5["safe_with_truth"]) == (4, 1, 0)
    assert (depth5["whole_suite"], depth5["narrow_with_truth"]) == (0, 3)
    assert depth5["skipped"] == 0.8125
    assert judged["arms"]["depth5"]["misses"] == {"one:b": ["s1"], "one:c": ["s2", "s3"]}
    assert judged["arms"]["depth5"]["missed_files"] == 2


def test_report_reads_the_verdict_arm_whole_narrow_by_span_and_by_canary(judged):
    assert judged["safe_rate"] == pytest.approx(2 / 4)
    assert judged["reading"] == NOT_SAFE
    assert judged["narrow_reading"] == "left tests out: 1 of 1 narrow selections with a truth set"
    assert judged["claim"] == "not safe on this sample"
    assert judged["by_span"] == {
        "single": {"with_truth": 3, "safe_with_truth": 2},
        "range": {"with_truth": 1, "safe_with_truth": 0},
    }
    assert judged["canaries"] == {
        "one:c": {"in_truth": 3, "selected": 1},
        "two:c": {"in_truth": 0, "selected": 0},
    }
    assert judged["whole_suite_reasons"] == {"conftest changed": 2}
    assert judged["reference_narrow"] == {
        "one@s2": {"reference": 2, "selected": 1, "test_files": 4, "safe": False}
    }


def test_the_skip_rate_is_given_as_the_mean_over_projects_and_pooled():
    """`one`: 1 of 4 chosen, skipped 0.75. `two` and `three`: 16 of 16 chosen, skipped
    0. The mean is 0.25 (the median would be 0); pooled it is 1 - 33/36. The
    reference chose 4 of 4, 16 and 16: nothing skipped either way."""
    files = [f"t{i}" for i in range(16)]

    def whole(project: str) -> list[dict]:
        chosen = arm(files)
        return [row("s", [], chosen, chosen, project=project, total=16, reference=files)]

    rows = {
        "one": [row("s1", ["a"], arm(["a"]), arm(["a"]))],
        "two": whole("two"),
        "three": whole("three"),
    }
    pooled = ar.report(rows, rows)["arms"]["unbounded"]["all"]
    assert pooled["mean_skipped"] == 0.25
    assert pooled["skipped"] == pytest.approx(1 - 33 / 36)
    assert (pooled["mean_reference_skipped"], pooled["reference_skipped"]) == (0.0, 0.0)
    assert pooled["whole_suite"] == 2


def test_a_report_with_too_few_answers_is_inconclusive_whatever_the_rate():
    rows = {"one": [row("s1", ["a"], arm(["a"]), arm(["a"]))]}
    result = ar.report(rows, one_sample(*(f"s{n}" for n in range(1, 501))))
    assert result["safe_rate"] == 1.0
    assert result["reading"] == "inconclusive: too few commits answered"
    assert result["narrow_reading"] == "not read: the run is inconclusive"
    assert result["claim"] == "nothing: the run is inconclusive"


def test_a_whole_suite_selection_is_safe_and_says_nothing_for_the_narrowing(monkeypatch):
    """One commit with a truth set, and the selection is the whole suite of 4. The
    main reading has 1 of 1 safe; the narrow one has nothing to read, and says 0."""
    monkeypatch.setattr(ar, "MIN_JUDGED", 1)
    chosen = arm(["a", "b", "c", "d"])
    rows = {"one": [row("s1", ["a"], chosen, chosen)]}
    result = ar.report(rows, rows)
    assert result["reading"] == AGREES
    assert result["narrow_reading"] == (
        "uninformative: 0 narrow selections with a truth set, under 30"
    )
    assert result["claim"] == UNTESTED


def test_an_unsafe_selection_near_the_whole_suite_forbids_untested(monkeypatch):
    """Two commits with a truth set and a bar for agreeing lowered to a half. One
    selection is the whole suite and safe; the other holds 3 of 4 and leaves c out.
    The main reading agrees at 1 of 2 and no selection is narrow, yet a test was
    left out, so the narrowing cannot be called untested."""
    monkeypatch.setattr(ar, "MIN_JUDGED", 1)
    monkeypatch.setattr(ar, "AGREES_AT", 0.5)
    whole, near = arm(["a", "b", "c", "d"]), arm(["a", "b", "d"])
    rows = {"one": [row("s1", ["a"], whole, whole), row("s2", ["c"], near, near)]}
    result = ar.report(rows, rows)
    assert result["reading"] == AGREES
    assert result["narrow_reading"].startswith("uninformative: 0 ")
    assert result["claim"] == "not safe on this sample"


def test_rows_from_two_archys_are_not_read_together(monkeypatch):
    monkeypatch.setattr(ar, "MIN_JUDGED", 1)
    other = {**IDENTITY, "commit": "def"}
    rows = {
        "one": [
            row("s1", ["a"], arm(["a"]), arm(["a"])),
            row("s2", ["a"], arm(["a"]), arm(["a"]), archy=other),
        ]
    }
    result = ar.report(rows, rows)
    assert result["archy"] == [IDENTITY, other]
    assert result["reading"] == "inconclusive: rows from more than one archy"
    assert result["claim"] == "nothing: the run is inconclusive"
    same = {"one": [rows["one"][0]]}
    assert ar.report(same, same)["reading"] == AGREES


def test_an_empty_report_reads_as_inconclusive_and_does_not_divide_by_zero():
    result = ar.report({"one": []}, {"one": []})
    assert result["safe_rate"] == 0.0
    assert result["arms"]["unbounded"]["all"]["mean_skipped"] is None
    assert result["arms"]["unbounded"]["all"]["skipped"] is None
    assert result["arms"]["unbounded"]["per_project"]["one"]["skipped"] is None
    assert result["reading"].startswith("inconclusive")
