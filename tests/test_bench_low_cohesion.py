"""The detector and the agreement measures of the Low Cohesion study (#923).

Every expected value is worked by hand in the test that asserts it. Nothing here
reads git history: the study's ground truth does, and CI's checkout may be shallow.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import low_cohesion as lc  # ty: ignore[unresolved-import]  (added to sys.path above)

SOURCE = """
import os

SHARED = 1
__all__ = ["a"]


def a():
    return b() + SHARED


def b():
    return SHARED


def c() -> int:
    return d() + SHARED


@a
def d():
    return SHARED if os.sep else 0


class E:
    value: int = SHARED
"""


def test_definitions_are_top_level_names_in_source_order_without_dunders():
    defs = lc.definitions(SOURCE)
    assert [d.name for d in defs] == ["SHARED", "a", "b", "c", "d", "E"]
    by_name = {d.name: d.refs for d in defs}
    # `os` is a ref like any other name; the partition ignores it because no
    # definition is called `os`. The decorator on `d` makes `a` a ref of `d`.
    assert by_name["d"] == {"a", "SHARED", "os"}
    assert by_name["c"] == {"d", "SHARED", "int"}
    assert by_name["SHARED"] == set()


def test_a_name_bound_twice_keeps_its_first_position_and_both_sets_of_refs():
    defs = lc.definitions("X = one\nY = 2\nX = two\n")
    assert [(d.name, d.refs) for d in defs] == [("X", {"one", "two"}), ("Y", set())]


def test_a_definition_named_by_three_others_is_a_hub_and_the_rest_fall_apart():
    """SHARED is named by a, b, c, d and E: five, so it is set aside at K = 3.

    What is left: a-b (a calls b), c-d (c calls d), d-a (the decorator), so
    {a, b, c, d} is one component and E, which named only SHARED, is alone.
    `a` is named by d alone and `b`, `d` by one each: below the cut-off.
    """
    components, hubs = lc.partition(lc.definitions(SOURCE))
    assert hubs == ["SHARED"]
    assert components == [["a", "b", "c", "d"], ["E"]]


def test_the_cut_off_is_inclusive():
    """`a` and `b` each name `H`, and so does `c`: exactly three, which is a hub at
    K = 3 and not at K = 4, where H joins everything into one component."""
    source = "H = 0\ndef a(): return H\ndef b(): return H\ndef c(): return H\n"
    defs = lc.definitions(source)
    assert lc.partition(defs, 3) == ([["a"], ["b"], ["c"]], ["H"])
    assert lc.partition(defs, 4) == ([["H", "a", "b", "c"]], [])


def test_components_are_ordered_largest_first_then_by_source_position():
    source = (
        "def solo(): pass\n"
        "def p(): return q()\n"
        "def q(): pass\n"
        "def x(): return y() + z()\n"
        "def y(): pass\n"
        "def z(): pass\n"
        "def r(): return s()\n"
        "def s(): pass\n"
    )
    components, hubs = lc.partition(lc.definitions(source))
    assert hubs == []
    assert components == [["x", "y", "z"], ["p", "q"], ["r", "s"], ["solo"]]


def test_predicted_labels_give_each_hub_its_own_group():
    labels = lc.predicted_labels(lc.definitions(SOURCE))
    assert labels == {
        "SHARED": "hub:SHARED",
        "a": "c0",
        "b": "c0",
        "c": "c0",
        "d": "c0",
        "E": "c1",
    }


@pytest.mark.parametrize(
    ("sizes", "expected"),
    [
        ([4, 4], True),
        ([9, 4, 1], True),
        ([4, 3], False),
        ([30], False),
        ([], False),
    ],
)
def test_a_flag_needs_two_components_at_the_size_floor(sizes, expected):
    components = [[f"n{i}_{j}" for j in range(size)] for i, size in enumerate(sizes)]
    assert lc.flagged(components) is expected


def test_adjusted_rand_is_zero_for_the_docstring_case():
    """a = {w,x | y,z}, b = {w,x,y | z}.

    Pairs together in both: (w,x) = 1. Row sums 1 + 1 = 2. Column sums
    C(3,2) + 0 = 3. All pairs C(4,2) = 6. Expected = 2 * 3 / 6 = 1, max = 5/2.
    ARI = (1 - 1) / (5/2 - 1) = 0.
    """
    a = {"w": "1", "x": "1", "y": "2", "z": "2"}
    b = {"w": "1", "x": "1", "y": "1", "z": "2"}
    assert lc.adjusted_rand(a, b) == pytest.approx(0.0)


def test_adjusted_rand_on_a_partly_right_grouping():
    """a = {w,x | y,z}, b = {w,x | y | z}.

    Pairs together in both: (w,x) = 1. Row sums 1 + 1 = 2. Column sums
    C(2,2) + 0 + 0 = 1. All pairs C(4,2) = 6. Expected = 2 * 1 / 6 = 1/3,
    max = (2 + 1) / 2 = 3/2. ARI = (1 - 1/3) / (3/2 - 1/3) = (2/3) / (7/6) = 4/7.
    """
    a = {"w": "1", "x": "1", "y": "2", "z": "2"}
    b = {"w": "1", "x": "1", "y": "2", "z": "3"}
    assert lc.adjusted_rand(a, b) == pytest.approx(4 / 7)


def test_adjusted_rand_is_one_for_the_same_grouping_under_other_names():
    a = {"w": "1", "x": "1", "y": "2", "z": "2"}
    b = {"w": "q", "x": "q", "y": "p", "z": "p"}
    assert lc.adjusted_rand(a, b) == pytest.approx(1.0)


@pytest.mark.parametrize("trivial", ["one group", "all alone"])
def test_adjusted_rand_gives_a_trivial_grouping_nothing(trivial):
    """Both degenerate answers score 0 against any real grouping, which is why
    setting everything aside as hubs cannot pass Bar 1."""
    truth = {"w": "1", "x": "1", "y": "2", "z": "2"}
    guess = {k: ("same" if trivial == "one group" else k) for k in truth}
    assert lc.adjusted_rand(truth, guess) == pytest.approx(0.0)


def test_pair_precision_and_recall():
    """Prediction {w,x,y | z} puts 3 pairs together: wx, wy, xy. The split
    {w,x | y,z} kept 2 together: wx, yz. One pair is in both: wx.
    Precision 1/3, recall 1/2."""
    pred = {"w": "1", "x": "1", "y": "1", "z": "2"}
    true = {"w": "1", "x": "1", "y": "2", "z": "2"}
    precision, recall = lc.pair_precision_recall(pred, true)
    assert precision == pytest.approx(1 / 3)
    assert recall == pytest.approx(1 / 2)


def test_source_order_baseline_cuts_near_equal_runs():
    """Five names into 2 runs: i * 2 // 5 is 0, 0, 0, 1, 1."""
    labels = lc.source_order_baseline(["a", "b", "c", "d", "e"], 2)
    assert labels == {"a": "run0", "b": "run0", "c": "run0", "d": "run1", "e": "run1"}


TWO_GROUPS = (
    "def a1(): return a2()\ndef a2(): return a3()\ndef a3(): return a4()\ndef a4(): pass\n"
    "def b1(): return b2()\ndef b2(): return b3()\ndef b3(): return b4()\ndef b4(): pass\n"
)
ONE_CHAIN = TWO_GROUPS.replace("def a4(): pass", "def a4(): return b1()")
SOURCES = {"two.py": TWO_GROUPS, "chain.py": ONE_CHAIN, "small.py": SOURCE}


@pytest.mark.parametrize(
    ("role", "low_cohesion", "eligible", "expected"),
    [
        ("test", True, True, "positive"),
        ("test", True, False, "positive"),
        ("test", False, True, "unused"),
        ("head", False, True, "negative"),
        ("head", False, False, "unused"),
        ("dev", True, True, "reported"),
        ("reported", False, True, "reported"),
    ],
)
def test_which_side_of_bar_2_a_labelled_file_is_on(role, low_cohesion, eligible, expected):
    assert lc._side(role, low_cohesion, eligible) == expected


def test_flag_report_counts_positives_and_false_alarms(monkeypatch, tmp_path):
    """Hand count. `two.py` is two chains of 4 that never name each other: 8
    definitions, components [4, 4], flagged. `chain.py` joins them: one component of
    8, not flagged. `small.py` has 6 definitions, below the 8 a negative needs.

    Positives: two.py (flagged) and chain.py (not), so 1 of 2 flagged.
    Negatives: two.py (a false alarm) and chain.py; small.py is not eligible.
    False-alarm rate 1 / 2. The dev and reported rows count toward neither.
    """
    labels = [
        ("two.py", "test", True),
        ("chain.py", "test", True),
        ("two.py", "test", False),
        ("two.py", "head", False),
        ("chain.py", "head", False),
        ("small.py", "head", False),
        ("two.py", "dev", True),
        ("two.py", "reported", False),
    ]
    files = [
        {"commit": "abc", "path": path, "role": role, "low_cohesion": low}
        for path, role, low in labels
    ]
    labels_file = tmp_path / "labels.json"
    labels_file.write_text(lc.json.dumps({"files": files}))
    monkeypatch.setattr(lc, "LABELS", labels_file)
    monkeypatch.setattr(lc, "_show", lambda commit, path: SOURCES[path])

    report = lc.flag_report()

    assert [r["file"] for r in report["positives"]] == ["abc:two.py", "abc:chain.py"]
    assert report["positives_flagged"] == 1
    assert report["negatives_eligible"] == 2
    assert report["negatives_flagged"] == 1
    assert report["false_alarm_rate"] == pytest.approx(0.5)
    assert [r["file"] for r in report["false_alarms"]] == ["abc:two.py"]
    assert len(report["reported_only"]) == 2
    assert report["positives"][0]["component_sizes"] == [4, 4]
    assert report["positives"][1]["component_sizes"] == [8]


def test_truth_maps_a_name_with_one_home_and_counts_the_rest(monkeypatch):
    """`keep` is defined in one changed file, `twice` in two, `gone` in none. The
    deleted file (status D) and the file outside src/archy are not candidates, so
    their copies of `gone` and `keep` do not count."""
    status = (
        "M\tsrc/archy/old.py\nA\tsrc/archy/new.py\nD\tsrc/archy/dead.py\n"
        "A\tdocs/other.py\nA\tsrc/archy/notes.md\n"
    )
    after = {
        "src/archy/old.py": "def twice(): pass\n",
        "src/archy/new.py": "def keep(): pass\ndef twice(): pass\n",
        "src/archy/dead.py": "def gone(): pass\n",
        "docs/other.py": "def keep(): pass\ndef gone(): pass\n",
        "src/archy/notes.md": "def gone(): pass\n",
    }
    before = "def keep(): pass\ndef twice(): pass\ndef gone(): pass\n"
    monkeypatch.setattr(lc, "_git", lambda *args: status)
    monkeypatch.setattr(
        lc, "_show", lambda commit, path: before if commit.endswith("^") else after[path]
    )

    mapped, dropped = lc.truth("src/archy/old.py", "abc")

    assert mapped == {"keep": "src/archy/new.py"}
    assert dropped == {"gone": 1, "ambiguous": 1}


def test_a_flag_row_lists_only_components_at_the_size_floor(monkeypatch):
    """SOURCE splits into {a, b, c, d} and E alone once SHARED is set aside: the
    component of 1 is below the floor of 4 and is left out of the sizes."""
    monkeypatch.setattr(lc, "_show", lambda commit, path: SOURCE)
    row = lc._flag_row({"commit": "abc", "path": "x.py", "role": "head", "low_cohesion": False})
    assert row == {
        "file": "abc:x.py",
        "side": "unused",
        "codescene_low_cohesion": False,
        "definitions": 6,
        "flagged": False,
        "component_sizes": [4],
    }
