"""The report of the `affected` recall study (#1177): judging selections and the
fixed verdict rule, on ledger rows worked by hand.
"""

from __future__ import annotations

import pytest

from tests.affected_recall_helpers import (
    CRASHED,
    IDENTITY,
    REFUSED,
    ar,
    arm,
    one_sample,
    row,
)


@pytest.mark.parametrize(
    ("rate", "answered", "judged", "expected"),
    [
        (1.0, 0.9499, 449, "inconclusive: too few commits answered"),
        (1.0, 0.95, 299, "inconclusive: too few selections to judge"),
        (0.99, 0.95, 300, "agrees with the reference"),
        (0.9899, 1.0, 449, "graph defects: safe on fewer commits than the reference"),
        (0.95, 1.0, 449, "graph defects: safe on fewer commits than the reference"),
        (0.9499, 1.0, 449, "not safe as a selector"),
    ],
)
def test_the_reading_follows_the_fixed_bars(rate, answered, judged, expected):
    assert ar._reading(rate, answered, judged) == expected


@pytest.mark.parametrize(
    ("safe", "judged", "expected"),
    [
        (29, 29, "uninformative: 29 narrow selections with a truth set, under 30"),
        (30, 30, "agrees with the reference"),
        (29, 30, "graph defects: safe on fewer commits than the reference"),
        (28, 30, "not safe as a selector"),
    ],
)
def test_the_narrow_reading_needs_thirty_and_uses_the_same_bars(safe, judged, expected):
    """29 of 30 is 0.967, between the bars; 28 of 30 is 0.933, under both."""
    assert ar._narrow_reading(safe, judged) == expected


@pytest.fixture
def judged(monkeypatch) -> dict:
    """The report on project `one`, 4 test files a commit, a sample of 8 of which 7
    are recorded:

    - s1: truth a, b. Unbounded selects a, b, c and a helper that is no test: safe.
      Depth 5 selects a: unsafe.
    - s2: truth c, 3 commits from its parent. Both arms select d: unsafe in both.
    - s3: truth c. Unbounded selects a, b, c, d, the whole suite, and archy says a
      conftest changed: safe. Depth 5 selects d: unsafe.
    - s4: no truth. Unbounded selects e, depth 5 nothing: safe, and not judged.
      Its row carries the same whole-suite reason as s3, so the reason counts 2.
    - r1: refused, with c in its truth set and a reason of its own, neither of
      which may be counted. k1: crashed. f1: the arms disagree, a failure.
      never: no row.

    Unbounded: 4 selections, 3 safe; 3 with a truth set, 2 safe: rate 2/3. One is the
    whole suite (s3); of the narrower ones s1 and s2 have a truth set and s1 is safe.
    It chose 3 + 1 + 4 + 1 = 9 of 16 test files: skipped 0.4375.
    Depth 5: 1 of 4 safe, 0 of 3 with truth, none the whole suite; chose
    1 + 1 + 1 + 0 = 3 of 16: skipped 0.8125.
    Answered: 4 + 1 + 1 of 8 = 0.75, over the bar of 0.7 set here only because the
    refusal and the crash both count.
    By span: s1 and s3 are one commit from the parent (2 with truth, 2 safe); s2 is
    a range (1 with truth, 0 safe).
    The canary c is in the truth of s2 and s3, and selected on s3 only.
    """
    monkeypatch.setattr(ar, "MIN_JUDGED", 3)
    monkeypatch.setattr(ar, "MIN_ANSWERED", 0.7)
    monkeypatch.setattr(ar, "MIN_NARROW", 2)
    monkeypatch.setattr(ar, "CANARIES", (("one", "c"), ("two", "c")))
    rows = [
        row("s1", ["a", "b"], arm(["a", "b", "c", "tests/helper.py"]), arm(["a"])),
        row("s2", ["c"], arm(["d"]), arm(["d"]), span=3),
        row("s3", ["c"], arm(["a", "b", "c", "d"]), arm(["d"]), reason="conftest changed"),
        row("s4", [], arm(["e"]), arm([]), reason="conftest changed"),
        row("r1", ["c"], REFUSED, REFUSED, reason="refused"),
        row("k1", ["a"], CRASHED, CRASHED),
        row("f1", ["a"], arm(["a"]), REFUSED),
    ]
    sample = one_sample("s1", "s2", "s3", "s4", "r1", "k1", "f1", "never")

    return ar.report({"one": rows}, sample)


def test_report_lists_what_stopped_or_never_answered(judged):
    result = judged
    assert (result["sample"], result["selections"]) == (8, 4)
    assert result["refusals"] == {"one: Error: 5 module names map to more than one file": ["r1"]}
    assert result["crashes"] == {"one: RuntimeError: boom": ["k1"]}
    assert result["unanswered"] == ["one@f1", "one@never"]
    assert result["archy"] == [IDENTITY]


def test_report_judges_each_arm_on_the_selections(judged):
    result = judged
    unbounded = result["arms"]["unbounded"]
    assert unbounded["per_project"]["one"] == {
        "commits": 4,
        "safe": 3,
        "with_truth": 3,
        "safe_with_truth": 2,
        "whole_suite": 1,
        "narrow_with_truth": 2,
        "narrow_safe_with_truth": 1,
        "chosen": 9,
        "test_files": 16,
        "skipped": 0.4375,
    }
    assert unbounded["all"]["mean_skipped"] == 0.4375
    assert (unbounded["misses"], unbounded["missed_files"]) == ({"one:c": ["s2"]}, 1)
    depth5 = result["arms"]["depth5"]
    assert (depth5["all"]["safe"], depth5["all"]["safe_with_truth"]) == (1, 0)
    assert (depth5["all"]["whole_suite"], depth5["all"]["narrow_with_truth"]) == (0, 3)
    assert depth5["per_project"]["one"]["skipped"] == 0.8125
    assert depth5["misses"] == {"one:b": ["s1"], "one:c": ["s2", "s3"]}
    assert depth5["missed_files"] == 2


def test_report_reads_the_verdict_arm_whole_narrow_by_span_and_by_canary(judged):
    result = judged
    assert result["safe_rate"] == pytest.approx(2 / 3)
    assert result["reading"] == "not safe as a selector"
    assert result["narrow_reading"] == "not safe as a selector"
    assert result["by_span"] == {
        "single": {"with_truth": 2, "safe_with_truth": 2},
        "range": {"with_truth": 1, "safe_with_truth": 0},
    }
    assert result["canaries"] == {
        "one:c": {"in_truth": 2, "selected": 1},
        "two:c": {"in_truth": 0, "selected": 0},
    }
    assert result["whole_suite_reasons"] == {"conftest changed": 2}


def test_the_narrow_reading_is_read_on_the_narrow_selections_only(monkeypatch):
    """One commit with a truth set, and the selection is the whole suite of 4. The
    main reading has 1 of 1 safe; the narrow one has nothing to read, and says 0."""
    monkeypatch.setattr(ar, "MIN_JUDGED", 1)
    chosen = arm(["a", "b", "c", "d"])
    rows = {"one": [row("s1", ["a"], chosen, chosen)]}
    result = ar.report(rows, rows)
    assert result["reading"] == "agrees with the reference"
    assert result["narrow_reading"] == (
        "uninformative: 0 narrow selections with a truth set, under 30"
    )


def test_the_skip_rate_is_given_as_the_mean_over_projects_and_pooled():
    """`one`: 1 of 4 chosen, skipped 0.75. `two` and `three`: 16 of 16 chosen, skipped
    0. The mean is 0.25 (the median would be 0); pooled it is 1 - 33/36."""
    files = [f"t{i}" for i in range(16)]

    def whole(project: str) -> list[dict]:
        chosen = arm(files)
        return [row("s", [], chosen, chosen, project=project, total=16, reference=files)]

    rows = {
        "one": [row("s1", ["a"], arm(["a"]), arm(["a"]))],
        "two": whole("two"),
        "three": whole("three"),
    }
    result = ar.report(rows, rows)
    pooled = result["arms"]["unbounded"]["all"]
    assert pooled["mean_skipped"] == 0.25
    assert pooled["skipped"] == pytest.approx(1 - 33 / 36)
    assert pooled["whole_suite"] == 2


def test_a_report_with_too_few_answers_is_inconclusive_whatever_the_rate():
    rows = {"one": [row("s1", ["a"], arm(["a"]), arm(["a"]))]}
    result = ar.report(rows, one_sample(*(f"s{n}" for n in range(1, 501))))
    assert result["safe_rate"] == 1.0
    assert result["reading"] == "inconclusive: too few commits answered"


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
    same = {"one": [rows["one"][0]]}
    assert ar.report(same, same)["reading"] == "agrees with the reference"


def test_an_empty_report_reads_as_inconclusive_and_does_not_divide_by_zero():
    result = ar.report({"one": []}, {"one": []})
    assert result["safe_rate"] == 0.0
    assert result["arms"]["unbounded"]["all"]["mean_skipped"] is None
    assert result["arms"]["unbounded"]["all"]["skipped"] is None
    assert result["arms"]["unbounded"]["per_project"]["one"]["skipped"] is None
    assert result["reading"].startswith("inconclusive")
