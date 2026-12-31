"""The importers-by-name study's report (#1722): the readings and bars of the
pre-registration, from rows worked by hand."""

from __future__ import annotations

import pytest

from tests.test_bench_importers_by_name import ib

WHO = {"commit": "abc"}


@pytest.fixture
def small_samples_are_read(monkeypatch):
    """The report's tests use a handful of places; the floor has tests of its own."""
    monkeypatch.setattr(ib, "BROKEN_AT_LEAST", 1)
    monkeypatch.setattr(ib, "NAMES_BROKEN_AT_LEAST", 1)


def _unit(name: str, kind: str = "definition") -> dict:
    return {"path": "src/archy/m.py", "module": "archy.m", "name": name, "kind": kind, "line": 1}


def _places(prefix: str, count: int) -> list[list]:
    return [[f"{prefix}.py", number] for number in range(count)]


def _row(**counts: int) -> dict:
    """A row with `both` broken places both listers give, `only_listed` and
    `only_grep` broken places one of them gives, `missed` broken places neither
    gives, and `noise` places `grep` gives that did not break. The type checker
    saw the first three kinds; only the tests saw the missed ones."""
    assert set(counts) <= {"both", "only_listed", "only_grep", "missed", "noise"}
    found = _places("both", counts.get("both", 0))
    ours = _places("ours", counts.get("only_listed", 0))
    theirs = _places("theirs", counts.get("only_grep", 0))
    missed = counts.get("missed", 0)
    return {
        "archy": WHO,
        "listed": [[*place, "import", "certain"] for place in found + ours],
        "grepped": found + theirs + _places("noise", counts.get("noise", 0)),
        "typed": found + ours + theirs,
        "tested": _places("missed", missed) + found[:1],
        "tests": {"aborted": False, "failures": missed, "about_the_name": missed, "unplaced": 0},
    }


def _study(*rows: dict) -> tuple[list[dict], dict[str, dict]]:
    listed = [_unit(f"n{number}") for number in range(len(rows))]
    return listed, {ib.key(unit): row for unit, row in zip(listed, rows, strict=True)}


@pytest.mark.usefixtures("small_samples_are_read")
def test_recall_is_the_broken_places_listed_over_all_broken_places_pooled():
    """Two names. 19 + 0 of 19 + 1 broken places are listed: 0.95, at the bar. `grep`
    gives the 19 and 21 more that did not break: 19 of 40 are broken (0.475), and
    the lister gives 19 places where `grep` gives 40."""
    result = ib.report(*_study(_row(both=19, noise=21), _row(missed=1)))
    assert (result["broken"], result["listed"], result["grepped"]) == (20, 19, 40)
    assert result["only_tests_saw"] == 1
    assert (result["recall_share"], result["recall"]) == (0.95, "lists_what_breaks")
    assert (result["grep_recall_share"], result["grep_precision"]) == (0.95, 0.475)
    assert (result["precision"], result["listed_of_grepped"]) == (1.0, 0.475)
    assert result["against_grep"] == "beats"
    assert result["names_where_nothing_broke"] == 0


@pytest.mark.usefixtures("small_samples_are_read")
def test_one_more_miss_is_under_the_recall_bar():
    """18 of 19 + 1 + 0: 0.9474."""
    result = ib.report(*_study(_row(both=18, noise=40), _row(missed=1, only_grep=1)))
    assert (result["recall_share"], result["recall"]) == (0.9, "misses")
    under = ib.report(*_study(_row(both=18, noise=40), _row(missed=1)))
    assert (under["recall_share"], under["recall"]) == (0.9474, "misses")


@pytest.mark.usefixtures("small_samples_are_read")
@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ((_row(both=49, only_grep=1, noise=50),), "beats"),
        ((_row(both=97, only_grep=3, noise=100),), "does_not"),
        ((_row(both=50, noise=50),), "beats"),
        ((_row(both=50, noise=49),), "does_not"),
        ((_row(both=10, only_listed=10, noise=30),), "beats"),
    ],
)
def test_the_lister_beats_grep_when_it_keeps_up_and_lists_at_most_half_as_much(rows, expected):
    """49 of 50 against 50 of 50 gives up 0.02 and lists 49 for 100: beats. 97 of
    100 against 100 gives up 0.03: does not. 50 listed for 100 is half: beats; 50
    for 99 is more than half: does not. Finding what `grep` misses is no fault."""
    assert ib.report(*_study(*rows))["against_grep"] == expected


def test_only_the_certain_and_the_likely_places_count_as_listed():
    """One broken place is listed as possible: it is a miss, and is counted apart."""
    row = _row(both=3)
    row["listed"][0][3] = "possible"
    row["listed"][1][3] = "likely"
    result = ib.report(*_study(row))
    assert (result["listed"], result["recall_share"]) == (2, 0.6667)
    assert result["found_only_as_possible"] == 1
    assert result["lines"][0]["missed"] == [["both.py", 0]]


def test_each_name_is_listed_with_its_counts_and_what_was_missed():
    result = ib.report(*_study(_row(both=2, only_listed=1, only_grep=1, missed=1, noise=4)))
    assert result["lines"] == [
        {
            "name": "archy.m:n0",
            "kind": "definition",
            "broken": 5,
            "only_tests_saw": 1,
            "only_tests_saw_and_listed": 0,
            "listed": 3,
            "listed_and_broken": 3,
            "broken_outside": 5,
            "listed_and_broken_outside": 3,
            "grepped": 7,
            "grepped_and_broken": 3,
            "missed": [["missed.py", 0], ["theirs.py", 0]],
            "missed_by_grep": [["missed.py", 0], ["ours.py", 0]],
            "found_only_as_possible": 0,
            "tests": {"aborted": False, "failures": 1, "about_the_name": 1, "unplaced": 0},
        }
    ]


def test_until_every_name_has_a_row_nothing_is_read():
    listed, rows = _study(_row(both=2), _row(both=2))
    del rows["archy.m:n1"]
    result = ib.report(listed, rows)
    assert result == {
        "names": 2,
        "rows": 1,
        "gave_up": [],
        "complete": False,
        "archy": [WHO],
        "tests_aborted": [],
        "reading": "withheld",
    }


def test_a_name_whose_tests_left_no_report_is_named_and_is_in_no_number():
    lost = _row(both=5, noise=5)
    lost["tests"]["aborted"] = True
    result = ib.report(*_study(_row(both=2, noise=2), lost))
    assert result["tests_aborted"] == ["archy.m:n1"]
    assert (result["rows"], result["broken"], len(result["lines"])) == (2, 2, 1)


def test_more_than_three_names_whose_suite_could_not_start_and_nothing_is_read():
    """Three are known to before the run. A fourth says the method is failing."""

    def study(aborted: int):
        made = [_row(both=2, noise=2) for _ in range(aborted + 1)]
        for row in made[:aborted]:
            row["tests"] = {**row["tests"], "aborted": True}
        return ib.report(*_study(*made))

    assert len(study(3)["tests_aborted"]) == 3
    assert "lines" in study(3)
    assert study(4)["reading"] == "withheld"


@pytest.mark.usefixtures("small_samples_are_read")
def test_the_readings_are_also_given_without_the_names_where_nothing_broke():
    """One name breaks 10 places, all listed, among 18 `grep` gives. Another breaks
    nothing and `grep` gives 4 for it. Over both the lister gives 10 for 22 and
    beats `grep`; over the first alone it gives 10 for 18 and does not."""
    result = ib.report(*_study(_row(both=10, noise=8), _row(noise=4)))
    assert (result["listed_of_grepped"], result["against_grep"]) == (0.4545, "beats")
    apart = result["where_something_broke"]
    assert (apart["listed_of_grepped"], apart["against_grep"]) == (0.5556, "does_not")
    assert apart["recall_share"] == 1.0


def test_a_name_whose_tests_failed_with_no_place_to_show_is_named():
    """The pilot's `hotspots`: 55 tests failed, and neither the type checker nor
    a failure gave a line. A name with a place, or with no failure, is not named."""
    silent = _row(noise=3)
    silent["tests"]["failures"] = 55
    placed = _row(both=2, missed=1)
    result = ib.report(*_study(silent, placed, _row(noise=1)))
    assert result["failed_with_no_place"] == ["archy.m:n0"]
    assert result["names_where_nothing_broke"] == 2


def _seen_by_tests_only(row: dict, listed: int, unlisted: int) -> dict:
    """The row with broken places only the tests saw: some the lister gives as
    likely (a patch target), some it does not give."""
    ours = _places("patched", listed)
    row["listed"] += [[*place, "dotted string", "likely"] for place in ours]
    row["tested"] += ours + _places("dynamic", unlisted)
    return row


def test_under_ten_places_only_the_tests_saw_shows_nothing_beyond_the_checker():
    """9 such places, all listed: one short of the floor, so no share is read."""
    result = ib.report(*_study(_seen_by_tests_only(_row(both=4, noise=4), 9, 0)))
    assert result["beyond_the_checker"] == {"places": 9, "listed": 9, "reading": "not_shown"}
    at_the_floor = ib.report(*_study(_seen_by_tests_only(_row(both=4, noise=4), 10, 0)))
    assert at_the_floor["beyond_the_checker"]["reading"] == "adds_to_the_checker"


def test_the_list_adds_to_the_checker_when_it_gives_95_in_100_of_what_only_tests_saw():
    """19 of 20 over two names is 0.95 and reads as adding; 18 of 20 is 0.9 and misses."""
    rows = (_seen_by_tests_only(_row(both=2), 10, 0), _seen_by_tests_only(_row(both=2), 9, 1))
    adds = ib.report(*_study(*rows))["beyond_the_checker"]
    assert adds == {
        "places": 20,
        "listed": 19,
        "recall_share": 0.95,
        "reading": "adds_to_the_checker",
    }
    rows = (_seen_by_tests_only(_row(both=2), 10, 0), _seen_by_tests_only(_row(both=2), 8, 2))
    short = ib.report(*_study(*rows))["beyond_the_checker"]
    assert (short["recall_share"], short["reading"]) == (0.9, "misses")


def test_a_place_the_checker_also_saw_is_not_beyond_it():
    """12 broken places the checker reported, one of which a test reached as well."""
    result = ib.report(*_study(_row(both=12)))
    assert result["beyond_the_checker"]["places"] == 0


def test_under_fifty_broken_places_or_ten_names_that_broke_nothing_is_read():
    """Ten names of 5 broken places are 50 and are read. Nine of 6 are 54 places
    on too few names, whatever the names that broke nothing; ten names with 49
    places are too few places. The shares are given all the same."""
    read = ib.report(*_study(*[_row(both=5, noise=10) for _ in range(10)]))
    assert (read["recall"], read["against_grep"]) == ("lists_what_breaks", "beats")
    nine = [_row(both=6, noise=12) for _ in range(9)]
    few_names = ib.report(*_study(*nine, _row(noise=1), _row(noise=1)))
    assert (few_names["recall"], few_names["against_grep"]) == ("inconclusive", "inconclusive")
    rows = [_row(both=5, noise=10) for _ in range(9)] + [_row(both=4, noise=10)]
    few_places = ib.report(*_study(*rows))
    assert (few_places["recall"], few_places["recall_share"]) == ("inconclusive", 1.0)
    assert few_places["where_something_broke"]["against_grep"] == "inconclusive"


def test_a_sample_where_nothing_broke_has_no_reading():
    result = ib.report(*_study(_row(), _row(noise=3)))
    assert (result["recall"], result["against_grep"]) == ("nothing_broke", "nothing_broke")
    assert result["names_where_nothing_broke"] == 2


def test_the_report_names_each_archy_once():
    other = {"commit": "def"}
    listed, rows = _study(_row(both=1), _row(both=1), _row(both=1))
    rows["archy.m:n1"]["archy"] = other
    result = ib.report(listed, rows)
    assert result == {
        "names": 3,
        "rows": 3,
        "gave_up": [],
        "complete": True,
        "archy": [WHO, other],
        "tests_aborted": [],
        "reading": "withheld",
    }


@pytest.mark.usefixtures("small_samples_are_read")
def test_a_name_the_harness_could_not_measure_is_given_up_and_is_in_no_number():
    """Three names, the second with no row. Named as given up, the other two are
    read; not named, nothing is. A name that has a row is not given up."""
    listed, rows = _study(_row(both=2), _row(both=5), _row(both=3))
    del rows["archy.m:n1"]
    assert ib.report(listed, rows)["reading"] == "withheld"
    result = ib.report(listed, rows, ["archy.m:n1", "archy.m:n2", "archy.m:other"])
    assert (result["gave_up"], result["complete"]) == (["archy.m:n1"], True)
    assert (result["rows"], result["broken"], len(result["lines"])) == (2, 5, 2)


def test_more_names_given_up_than_the_pre_registration_allows_and_nothing_is_read():
    listed, rows = _study(*[_row(both=1) for _ in range(6)])
    lost = [f"archy.m:n{number}" for number in range(4)]
    for name in lost:
        del rows[name]
    assert ib.GIVEN_UP_AT_MOST == 3
    assert ib.report(listed, rows, [*lost[:3], "archy.m:n9"])["reading"] == "withheld"
    assert ib.report(listed, rows, lost)["reading"] == "withheld"
    rows[lost[3]] = _row(both=1)
    assert "reading" not in ib.report(listed, rows, lost)


@pytest.mark.usefixtures("small_samples_are_read")
def test_the_two_listers_are_compared_on_every_broken_place():
    """200 broken places, 180 of them in the defining module. The prototype lists
    198 (0.99) and `grep` all 200, with 200 more that did not break: within 2
    points, and half as long. Outside the module the prototype has 18 of 20, which
    is what the recall bar is read on and not what this comparison is."""
    row = _inside(_row(both=18, only_grep=2, noise=200), listed=180, missed=0)
    row["grepped"] += [place[:2] for place in row["listed"] if place[0] == "src/archy/m.py"]
    result = ib.report(*_study(row))
    assert (result["recall_share"], result["grep_recall_share"]) == (0.99, 1.0)
    assert (result["recall_outside_share"], result["listed_of_grepped"]) == (0.9, 0.495)
    assert (result["recall"], result["against_grep"]) == ("misses", "beats")


def _inside(row: dict, listed: int, missed: int) -> dict:
    """The row with `listed` more broken places in the name's own module that
    the lister gives, and `missed` more that it does not."""
    ours = [["src/archy/m.py", 100 + number] for number in range(listed)]
    theirs = [["src/archy/m.py", 200 + number] for number in range(missed)]
    row["listed"] += [[*place, "name", "certain"] for place in ours]
    row["typed"] += ours + theirs
    return row


@pytest.mark.usefixtures("small_samples_are_read")
def test_recall_is_read_on_the_places_outside_the_module_when_that_share_is_smaller():
    """38 of 40 broken places are listed (0.95, at the bar), but 20 of the 38 are
    in the module that defines the name. Outside it 18 of 20 are listed: 0.90,
    and that is the share the bar is read on."""
    result = ib.report(*_study(_inside(_row(both=18, missed=2), listed=20, missed=0)))
    assert (result["recall_share"], result["recall_outside_share"]) == (0.95, 0.9)
    assert result["recall"] == "misses"


@pytest.mark.usefixtures("small_samples_are_read")
def test_recall_is_read_on_every_place_when_the_module_itself_is_where_it_misses():
    """19 of 19 outside the module, 19 of 21 with the two missed inside it."""
    result = ib.report(*_study(_inside(_row(both=19), listed=0, missed=2)))
    assert (result["recall_share"], result["recall_outside_share"]) == (0.9048, 1.0)
    assert result["recall"] == "misses"


@pytest.mark.usefixtures("small_samples_are_read")
def test_a_name_that_broke_only_its_own_module_has_no_share_outside_it():
    result = ib.report(*_study(_inside(_row(noise=2), listed=2, missed=0)))
    assert (result["recall_share"], result["recall_outside_share"]) == (1.0, None)
    assert result["recall"] == "lists_what_breaks"


@pytest.mark.usefixtures("small_samples_are_read")
def test_the_bars_are_read_on_the_counts_and_not_on_the_rounded_shares():
    """10,001 places listed against 20,001 from `grep` is over half, and prints
    as 0.5."""
    over_half = ib.report(*_study(_row(both=10_001, noise=10_000)))
    assert (over_half["listed_of_grepped"], over_half["against_grep"]) == (0.5, "does_not")
