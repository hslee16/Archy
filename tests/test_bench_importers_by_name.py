"""The importers-by-name study's harness (#1722): the sample, taking a name away,
reading what the type checker and the tests say broke, and the stages."""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from tests.affected_recall_helpers import git_in

ib = importlib.import_module("importers_by_name")

MODULE = '''\
"""A module."""

import os

LIMIT = 3
A = B = 1
__all__ = ["shown"]


@decorated
def shown():
    return LIMIT


class Kept:
    pass


def twice(): ...


def twice(): ...
'''


# --- the sample ----------------------------------------------------------------------


def test_the_names_at_the_top_of_a_module_are_its_definitions_and_plain_assignments():
    """`A = B = 1` has two targets and `__all__` is a dunder; `twice` is defined
    more than once at the top. The line of a decorated function is its `def`."""
    found = ib._top_level("src/archy/m.py", MODULE)
    assert [(entry["name"], entry["kind"], entry["line"]) for entry in found] == [
        ("LIMIT", "assignment", 5),
        ("shown", "definition", 11),
        ("Kept", "definition", 15),
    ]
    assert {(entry["path"], entry["module"]) for entry in found} == {("src/archy/m.py", "archy.m")}


FILES = {
    "src/archy/m.py": MODULE,
    "src/archy/n.py": "from archy.m import shown\n\n\ndef alone():\n    return shown()\n",
    "tests/test_m.py": "import archy.m\n\nassert archy.m.Kept\n",
    "bench/tool.py": "def shown(): ...\n",
}


def test_the_pool_is_the_names_of_the_source_tree_that_another_file_mentions():
    """`LIMIT` and `alone` are named in their own file only. `bench/tool.py` defines
    a `shown` of its own and is not under the source directory."""
    assert [ib.key(entry) for entry in ib.pool(FILES)] == ["archy.m:shown", "archy.m:Kept"]


def _many(count: int) -> dict[str, str]:
    """`count` modules that each define one function another file names."""
    files = {f"src/archy/m{n:02}.py": f"def f{n:02}(): ...\n" for n in range(count)}
    return files | {"tests/test_all.py": " ".join(f"f{n:02}" for n in range(count)) + "\n"}


def test_the_sample_is_a_fixed_draw_of_the_study_and_then_the_pilot():
    drawn = ib.sample(_many(60))
    assert (len(drawn["study"]), len(drawn["pilot"])) == (30, 5)
    names = [ib.key(unit) for group in ("study", "pilot") for unit in drawn[group]]
    assert len(set(names)) == 35, "no name is in both"
    assert drawn == ib.sample(_many(60)), "the same draw every time"
    assert names != sorted(names), "a draw, not the first 35"


def test_a_pool_smaller_than_the_sample_is_an_error_and_not_a_smaller_sample():
    with pytest.raises(ValueError):
        ib.sample(_many(34))


# --- taking the name away ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "line", "before", "after"),
    [
        ("shown", 11, "def shown():", "def shown__moved():"),
        ("Kept", 15, "class Kept:", "class Kept__moved:"),
        ("LIMIT", 5, "LIMIT = 3", "LIMIT__moved = 3"),
    ],
)
def test_only_the_definition_is_renamed(name, line, before, after):
    """Every other line is as it was, uses of the name included."""
    changed = ib.renamed(MODULE, {"name": name, "line": line, "path": "m.py", "module": "m"})
    old, new = MODULE.split("\n"), changed.split("\n")
    assert (old[line - 1], new[line - 1]) == (before, after)
    assert [n for n, (a, b) in enumerate(zip(old, new, strict=True), 1) if a != b] == [line]


def test_a_name_longer_than_the_one_wanted_is_not_renamed():
    text = "shown_too = 1\nshown = shown_too\n"
    unit = {"name": "shown", "line": 2, "path": "m.py", "module": "m"}
    assert ib.renamed(text, unit) == "shown_too = 1\nshown__moved = shown_too\n"


def test_a_use_of_the_name_on_its_own_defining_line_is_left_alone():
    unit = {"name": "shown", "line": 1, "path": "m.py", "module": "m"}
    assert ib.renamed("shown = wrap(shown)\n", unit) == "shown__moved = wrap(shown)\n"


def test_a_line_that_does_not_define_the_name_is_refused():
    with pytest.raises(ValueError, match="m:shown is not defined on line 5"):
        ib.renamed(MODULE, {"name": "shown", "line": 5, "path": "m.py", "module": "m"})


# --- what breaks ---------------------------------------------------------------------

TY = """\
src/archy/n.py:1:21: error[unresolved-import] Module `archy.m` has no member `shown`
tests/test_m.py:3:8: error[unresolved-attribute] Module `archy.m` has no member `Kept`
src/archy/n.py:1:21: error[unresolved-import] again
warning: something else
Found 3 diagnostics
"""


def test_the_type_checker_is_read_one_place_a_diagnostic(tmp_path, monkeypatch):
    asked = []

    def run(command, **how):
        asked.append((command, how["cwd"]))
        return subprocess.CompletedProcess(command, 1, TY, "")

    monkeypatch.setattr(ib.subprocess, "run", run)
    assert ib.typed(tmp_path) == [
        ["src/archy/n.py", 1],
        ["src/archy/n.py", 1],
        ["tests/test_m.py", 3],
    ]
    assert asked == [(["uv", "run", "ty", "check", "--output-format", "concise"], tmp_path)]


def test_a_warning_of_the_type_checker_is_no_broken_place(tmp_path, monkeypatch):
    said = "src/archy/n.py:4:1: warning[possibly-unresolved] maybe\n"
    done = subprocess.CompletedProcess([], 0, said, "")
    monkeypatch.setattr(ib.subprocess, "run", lambda command, **how: done)
    assert ib.typed(tmp_path) == []


@pytest.mark.parametrize("code", [2, 101, -9])
def test_a_type_checker_that_crashed_is_an_error_and_not_a_clean_checkout(
    tmp_path, monkeypatch, code
):
    done = subprocess.CompletedProcess([], code, "", "panicked at the disco")
    monkeypatch.setattr(ib.subprocess, "run", lambda command, **how: done)
    with pytest.raises(RuntimeError, match=f"no verdict \\(exit {code}\\): panicked"):
        ib.typed(tmp_path)


def test_a_failure_is_read_with_its_message_as_well_as_its_text(tmp_path):
    """pytest puts a collection error's exception in `message` alone."""
    report = tmp_path / "report.xml"
    report.write_text(
        '<testsuite><testcase name="a"><error message="ImportError: no shown">frames</error>'
        "</testcase></testsuite>"
    )
    assert ib.failures(report) == ["ImportError: no shown\nframes"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ImportError: cannot import name 'shown' from 'archy.m'", True),
        ("AttributeError: module 'archy.m' has no attribute 'shown'", True),
        ("AttributeError: <module 'archy.m'> does not have the attribute 'shown'", True),
        ("NameError: name 'shown' is not defined", True),
        ("ImportError: cannot import name 'shown_too' from 'archy.m'", False),
        ("AssertionError: exit code 1, stderr mentions shown", False),
        ("AttributeError: module 'archy.m' has no attribute 'other'", False),
    ],
)
def test_a_failure_is_about_the_name_only_when_python_says_the_name_is_missing(text, expected):
    assert ib._names_the_missing(text, "shown") is expected


def _trace(tree: Path, *frames: tuple[str, int]) -> str:
    lines = ["Traceback (most recent call last):"]
    for path, line in frames:
        where = path if path.startswith("/") else str(tree / path)
        lines += [f'  File "{where}", line {line}, in f', "    code"]
    return "\n".join(lines)


def test_the_broken_place_is_the_last_frame_inside_the_checkout(tmp_path):
    """Frames of the checkout's own virtual environment and of Python do not count."""
    text = _trace(
        tmp_path,
        ("tests/test_m.py", 9),
        ("src/archy/n.py", 1),
        (".venv/lib/python3.12/site-packages/_pytest/monkeypatch.py", 250),
        ("/usr/lib/python3.12/importlib/__init__.py", 90),
    )
    assert ib._deepest(text, tmp_path) == ["src/archy/n.py", 1]
    assert ib._deepest(_trace(tmp_path, ("/usr/lib/python3.12/x.py", 3)), tmp_path) is None


COLLECTING = """ImportError while importing test module '/x/tests/test_m.py'.
Traceback:
../.local/share/uv/python/lib/python3.12/importlib/__init__.py:90: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
tests/test_m.py:8: in <module>
    from archy.n import thing
src/archy/n.py:14: in <module>
    from archy.gone import Name
.venv/lib/python3.12/site-packages/later.py:3: in helper
    raise ImportError
E   ImportError: cannot import name 'Name' from 'archy.gone' (/x/src/archy/gone.py)
"""


def test_a_module_that_fails_to_import_while_collecting_is_placed_too(tmp_path):
    """pytest prints those frames as `path:line: in name`, relative to the checkout,
    whatever `--tb` says. The pilot placed none of 219 such failures before this."""
    assert ib._deepest(COLLECTING, tmp_path) == ["src/archy/n.py", 14]
    outside = "../elsewhere/x.py:3: in <module>\n    import y\n"
    assert ib._deepest(outside, tmp_path) is None
    assert ib._deepest("see src/archy/n.py:14: in passing", tmp_path) is None


REPORT = """<?xml version="1.0"?>
<testsuites><testsuite>
<testcase name="ok"/>
<testcase name="a"><failure message="AttributeError: no attribute 'shown'">{a}</failure></testcase>
<testcase name="b"><error message="collection">{b}</error></testcase>
<testcase name="c"><failure message="assert 1 == 0">{c}</failure></testcase>
<testcase name="d"><failure message="x">{d}</failure></testcase>
<testcase name="e"><failure message="x">{e}</failure></testcase>
<testcase name="skipped"><skipped message="no"/></testcase>
</testsuite></testsuites>
"""


@pytest.fixture
def suite(tmp_path, monkeypatch) -> Path:
    """A test run that fails five ways. `a` patches the name at tests/test_m.py:9.
    `b` cannot import it, at src/archy/n.py:1. `c` fails on something else. `d` is
    about the name with no frame in the checkout. `e` is `b`'s place again."""
    tree = tmp_path / "tree"
    texts = {
        "a": _trace(tree, ("tests/test_m.py", 9))
        + "\nAttributeError: <module> has no attribute 'shown'",
        "b": _trace(tree, ("tests/test_n.py", 2), ("src/archy/n.py", 1))
        + "\nImportError: cannot import name 'shown' from 'archy.m'",
        "c": _trace(tree, ("tests/test_cli.py", 40)) + "\nAssertionError: exit 1",
        "d": _trace(tree, ("/usr/lib/x.py", 1)) + "\nNameError: name 'shown' is not defined",
        "e": _trace(tree, ("src/archy/n.py", 1)) + "\nImportError: cannot import name 'shown'",
    }

    def run(where: Path, report: Path) -> None:
        assert where == tree
        report.write_text(REPORT.format(**{name: escape(text) for name, text in texts.items()}))

    monkeypatch.setattr(ib, "_run_tests", run)
    return tree


def test_the_tests_give_the_places_the_missing_name_was_reached_and_count_the_rest(suite):
    assert ib.tested(suite, "shown") == {
        "places": [["src/archy/n.py", 1], ["tests/test_m.py", 9]],
        "aborted": False,
        "failures": 5,
        "about_the_name": 4,
        "unplaced": 1,
    }


def test_a_test_run_that_left_no_report_is_aborted_and_not_a_run_with_no_failure(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(ib, "_run_tests", lambda tree, report: None)
    assert ib.tested(tmp_path, "shown") == {
        "places": [],
        "aborted": True,
        "failures": 0,
        "about_the_name": 0,
        "unplaced": 0,
    }
    monkeypatch.setattr(ib, "_run_tests", lambda tree, report: report.write_text("<testsuites"))
    assert ib.tested(tmp_path, "shown")["aborted"] is True


def test_a_stalled_test_run_is_killed_with_everything_under_it(tmp_path, monkeypatch):
    """The command is a shell that starts a sleeper and waits; after the limit both
    are gone, where killing the shell alone would leave the sleeper."""
    marker = tmp_path / "pid"
    script = f"sleep 60 & echo $! > {marker}; wait"
    real = subprocess.Popen

    def popen(command, **how):
        if command[:3] != ["uv", "run", "pytest"]:
            return real(command, **how)
        assert command[-1].startswith("--junitxml=")
        assert how["cwd"] == tmp_path
        return real(["sh", "-c", script], **how)

    monkeypatch.setattr(ib.subprocess, "Popen", popen)
    monkeypatch.setattr(ib, "TEST_LIMIT_SECONDS", 1)
    with pytest.raises(subprocess.TimeoutExpired):
        ib._run_tests(tmp_path, tmp_path / "report.xml")
    sleeper = int(marker.read_text())
    gone = subprocess.run(["ps", "-p", str(sleeper)], capture_output=True, check=False)
    assert gone.returncode != 0, "the sleeper outlived the stall"


# --- one name ------------------------------------------------------------------------

PATH = "src/archy/m.py"
UNIT = {"path": PATH, "module": "archy.m", "name": "shown", "kind": "definition", "line": 11}
WHO = {"commit": "abc"}


@pytest.fixture
def tree(tmp_path) -> Path:
    """A checkout with the four files committed."""
    root = tmp_path / "tree"
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    git_in(root, "init", "-q")
    git_in(root, "add", "-A")
    git_in(root, "commit", "-q", "-m", "files")
    return root


def test_the_sources_are_the_tracked_python_files(tree):
    (tree / "untracked.py").write_text("x = 1\n")
    (tree / "notes.txt").write_text("shown\n")
    assert ib.sources(tree) == FILES
    assert ib.commit_of(tree) == {"commit": git_in(tree, "rev-parse", "HEAD")}


def test_a_row_is_marked_with_the_commit_and_with_the_harness_that_wrote_it(tree, monkeypatch):
    """The mark changes when the harness or the lister does, so rows written by
    two versions of either are never pooled."""
    first = ib.identity(tree)
    assert first == {**ib.commit_of(tree), "harness": first["harness"]}
    assert len(first["harness"]) == 12
    real = Path.read_bytes
    for changed in ("importers_by_name.py", "importers_lister.py"):
        monkeypatch.setattr(
            Path, "read_bytes", lambda self, c=changed: real(self) + b"#" * (self.name == c)
        )
        assert ib.identity(tree)["harness"] != first["harness"], changed


def test_a_file_git_does_not_track_is_a_change_too(tree):
    ib._clean(tree)
    (tree / "untracked.py").write_text("x = 1\n")
    with pytest.raises(RuntimeError, match="has changed files"):
        ib._clean(tree)


def test_a_directory_that_is_no_checkout_is_an_error_that_names_git(tmp_path):
    with pytest.raises(RuntimeError, match="git rev-parse HEAD failed in"):
        ib.commit_of(tmp_path)


def test_places_are_given_as_the_statements_they_belong_to():
    """Lines 2 and 3 of a call are the call. A file that does not parse, and one
    that is not among the files, keep their lines."""
    files = {"a.py": "x = f(\n    1,\n)\n", "bad.py": "def broken(:\n    pass\n"}
    places = [["a.py", 2], ["a.py", 3], ["bad.py", 2], ["gone.py", 4]]
    assert ib._statements(files, places) == [["a.py", 1], ["bad.py", 2], ["gone.py", 4]]


@pytest.fixture
def broken(tree, monkeypatch) -> dict:
    """Stands in for the checker and the tests, and keeps what the module's file
    said when each ran. The checker reports the import in `n.py`; the tests reach
    the name on the last line of `n.py`'s function and count two failures."""
    seen = {}

    def typed(root: Path) -> list[list]:
        seen["typed"] = (root / PATH).read_text()
        return [["src/archy/n.py", 1], [PATH, UNIT["line"]]]

    def tested(root: Path, name: str) -> dict:
        seen["tested"] = ((root / PATH).read_text(), name)
        places = [["src/archy/n.py", 5], ["src/archy/n.py", 1], [PATH, UNIT["line"]]]
        return {
            "places": places,
            "aborted": False,
            "failures": 2,
            "about_the_name": 2,
            "unplaced": 0,
        }

    monkeypatch.setattr(ib, "typed", typed)
    monkeypatch.setattr(ib, "tested", tested)
    return seen


def test_a_row_has_both_listers_on_the_files_as_they_were_and_what_broke(tree, broken):
    """The listers run before the name is taken away; the checker and the tests
    after. `n.py` line 5 is inside the function, a statement of its own. Both
    also report the definition itself: that is the edit, and no place a list of users could give."""
    row = ib.measure(tree, UNIT, WHO)
    assert row == {
        "archy": WHO,
        "listed": [
            ["src/archy/m.py", 7, "bare string", "likely"],
            ["src/archy/n.py", 1, "import", "certain"],
        ],
        "grepped": [
            ["bench/tool.py", 1],
            ["src/archy/m.py", 7],
            ["src/archy/n.py", 1],
            ["src/archy/n.py", 5],
        ],
        "typed": [["src/archy/n.py", 1]],
        "tested": [["src/archy/n.py", 1], ["src/archy/n.py", 5]],
        "tests": {"aborted": False, "failures": 2, "about_the_name": 2, "unplaced": 0},
    }
    assert "def shown__moved():" in broken["typed"]
    assert broken["tested"] == (broken["typed"], "shown")


def test_the_checkout_is_put_back_after_a_row_and_after_a_crash(tree, broken, monkeypatch):
    stale = [tree / "src" / "__pycache__", tree / "src" / "archy" / "__pycache__"]
    for cache in stale:
        cache.mkdir()
    ib.measure(tree, UNIT, WHO)
    assert (tree / PATH).read_text() == MODULE
    assert not any(cache.exists() for cache in stale), "a stale .pyc could outlive the restore"

    def crash(root: Path, name: str) -> dict:
        raise RuntimeError("the tests stalled")

    monkeypatch.setattr(ib, "tested", crash)
    with pytest.raises(RuntimeError, match="stalled"):
        ib.measure(tree, UNIT, WHO)
    assert (tree / PATH).read_text() == MODULE


def test_a_checkout_with_a_changed_file_is_refused_before_anything_runs(tree, broken):
    (tree / "src/archy/n.py").write_text("changed = 1\n")
    with pytest.raises(RuntimeError, match="has changed files"):
        ib.measure(tree, UNIT, WHO)
    assert broken == {}
    assert (tree / "src/archy/n.py").read_text() == "changed = 1\n", "not put back by a refusal"


# --- reading the rows ----------------------------------------------------------------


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
        "complete": False,
        "archy": [WHO],
        "reading": "withheld",
    }


def test_a_name_whose_tests_left_no_report_is_named_and_is_in_no_number():
    lost = _row(both=5, noise=5)
    lost["tests"]["aborted"] = True
    result = ib.report(*_study(_row(both=2, noise=2), lost))
    assert result["tests_aborted"] == ["archy.m:n1"]
    assert (result["rows"], result["broken"], len(result["lines"])) == (2, 2, 1)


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
        "complete": True,
        "archy": [WHO, other],
        "reading": "withheld",
    }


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


# --- stages --------------------------------------------------------------------------


@pytest.fixture
def staged(tree, tmp_path, monkeypatch) -> list[str]:
    """The stages on the committed tree, with a sample file of their own and the
    checker and the tests standing in: nothing breaks until a name is gone."""
    monkeypatch.setattr(ib, "STATE", tmp_path / "state")
    monkeypatch.setattr(ib, "SAMPLE", tmp_path / "sample.json")
    monkeypatch.setattr(ib, "SIZES", {"study": 1, "pilot": 1})
    names: list[str] = []

    def typed(root: Path) -> list[list]:
        gone = "__moved" in (root / PATH).read_text()
        return [["src/archy/n.py", 1]] if gone else []

    def tested(root: Path, name: str) -> dict:
        names.append(name)
        return {"places": [], "aborted": False, "failures": 0, "about_the_name": 0, "unplaced": 0}

    monkeypatch.setattr(ib, "typed", typed)
    monkeypatch.setattr(ib, "tested", tested)
    return names


def _args(tree: Path | None, group: str = "study") -> argparse.Namespace:
    return argparse.Namespace(tree=None if tree is None else str(tree), group=group)


def test_the_sample_stage_writes_the_draw_with_the_commit_it_was_drawn_at(tree, staged, capsys):
    ib._sample_stage(_args(tree))
    written = json.loads(ib.SAMPLE.read_text())
    assert written["archy"] == ib.commit_of(tree)
    assert sorted(ib.key(unit) for group in ("study", "pilot") for unit in written[group]) == [
        "archy.m:Kept",
        "archy.m:shown",
    ]
    assert capsys.readouterr().out == "1 study and 1 pilot names written\n"


def test_the_sample_stage_refuses_a_checkout_with_a_changed_file(tree, staged):
    (tree / PATH).write_text("changed = 1\n")
    with pytest.raises(RuntimeError, match="has changed files"):
        ib._sample_stage(_args(tree))
    assert not ib.SAMPLE.exists()


def test_the_run_stage_measures_each_name_of_its_group_once(tree, staged, capsys):
    ib._sample_stage(_args(tree))
    ib._run_stage(_args(tree))
    name = ib.units("study")[0]["name"]
    assert staged == ["", name], "the checkout as it is, then the name"
    rows = ib._rows(ib.units("study"))
    assert list(rows) == [ib.key(ib.units("study")[0])]
    assert ib._rows(ib.units("pilot")) == {}
    ib._run_stage(_args(tree))
    assert staged == ["", name, ""], "a name with a row is not measured again"


def test_the_run_stage_refuses_a_checkout_at_another_commit(tree, staged):
    ib._sample_stage(_args(tree))
    git_in(tree, "commit", "-q", "--allow-empty", "-m", "later")
    with pytest.raises(SystemExit, match="is not at"):
        ib._run_stage(_args(tree))
    assert staged == []


@pytest.mark.parametrize("fault", ["typed", "failures", "aborted"])
def test_the_run_stage_refuses_a_checkout_that_is_broken_before_any_name_is_gone(
    tree, staged, monkeypatch, fault
):
    ib._sample_stage(_args(tree))
    before = {"typed": [], "failures": 0, "aborted": False}
    before[fault] = [["src/archy/n.py", 1]] if fault == "typed" else 1
    monkeypatch.setattr(ib, "baseline", lambda root: before)
    with pytest.raises(SystemExit, match="is not clean before"):
        ib._run_stage(_args(tree))
    assert ib._rows(ib.units("study")) == {}


def test_the_baseline_is_what_the_checker_and_the_tests_say_of_the_checkout_as_it_is(tree, staged):
    assert ib.baseline(tree) == {"typed": [], "failures": 0, "aborted": False}
    (tree / "src/archy/n.py").write_text("changed = 1\n")
    with pytest.raises(RuntimeError, match="has changed files"):
        ib.baseline(tree)


def test_the_baseline_says_when_the_tests_left_no_report(tree, staged, monkeypatch):
    lost = {"places": [], "aborted": True, "failures": 0, "about_the_name": 0, "unplaced": 0}
    monkeypatch.setattr(ib, "tested", lambda root, name: lost)
    assert ib.baseline(tree) == {"typed": [], "failures": 0, "aborted": True}


def test_the_report_stage_prints_the_report_of_its_group(tree, staged, capsys):
    ib._sample_stage(_args(tree))
    ib._run_stage(_args(tree, "pilot"))
    capsys.readouterr()
    ib._report_stage(_args(None, "pilot"))
    assert json.loads(capsys.readouterr().out)["complete"] is True
    ib._report_stage(_args(None))
    assert json.loads(capsys.readouterr().out)["reading"] == "withheld"


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["report"], ("report", None, "study")),
        (["run", "--tree", "t", "--group", "pilot"], ("run", "t", "pilot")),
        (["sample", "--tree", "t"], ("sample", "t", "study")),
    ],
)
def test_main_runs_the_stage_it_is_given(monkeypatch, argv, expected):
    ran = []
    stages = {name: lambda a, name=name: ran.append((name, a.tree, a.group)) for name in ib.STAGES}
    monkeypatch.setattr(ib, "STAGES", stages)
    monkeypatch.setattr(sys, "argv", ["importers_by_name.py", *argv])
    ib.main()
    assert ran == [expected]


@pytest.mark.parametrize("stage", ["run", "sample"])
def test_main_refuses_a_stage_that_changes_a_checkout_without_one(monkeypatch, capsys, stage):
    monkeypatch.setattr(ib, "STAGES", dict.fromkeys(ib.STAGES, lambda a: pytest.fail("ran")))
    monkeypatch.setattr(sys, "argv", ["importers_by_name.py", stage])
    with pytest.raises(SystemExit):
        ib.main()
    assert f"`{stage}` needs --tree" in capsys.readouterr().err
