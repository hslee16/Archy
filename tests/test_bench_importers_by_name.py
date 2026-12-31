"""The importers-by-name study's harness (#1722): the sample, taking a name away,
reading what the type checker and the tests say broke, and the stages."""

from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
import time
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
        assert how["timeout"] == ib.TEST_LIMIT_SECONDS, "a checker that hangs must not hang the run"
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


MISSING = "ImportError: cannot import name 'shown' from 'archy.m' (/x/src/archy/m.py)"
# A test that ran archy in another process and compared what came back, as pytest
# reports it: the phrase is in the value compared, on indented lines, and inside
# the AssertionError's own line. Copied in shape from a run with a name taken away.
QUOTED = f"""assert {{'reason': 'I...s': 'crashed'}} == {{'status': 'ok'}}
Traceback (most recent call last):
  File "/x/tests/test_scan.py", line 263, in test_a_scan
    assert done == {{"status": "ok"}}
AssertionError: assert {{'reason': "{MISSING}"}} == {{'status': 'ok'}}
  Left contains 1 more item:
  {{'reason': "ImportError: cannot import name 'shown' from "
             "'archy.m' (/x/src/archy/m.py)"}}
  {MISSING}
"""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (QUOTED, False),
        (
            f"collection failure\nsrc/archy/n.py:3: in <module>\nE   {MISSING}",
            True,
        ),
        (
            f'Traceback (most recent call last):\n  File "/x/n.py", line 3, in f\n{MISSING}\n',
            True,
        ),
        ("builtins.NameError: name 'shown' is not defined", True),
        (f"RuntimeError: the scan crashed: {MISSING}", False),
        (f"AttributeError: no such option\n  note: {MISSING}", False),
    ],
)
def test_only_the_failure_s_own_exception_makes_it_about_the_name(text, expected):
    """A failure that quotes another process's missing-name error is collateral:
    no line of the test uses the name. Counting it gave five places "only the
    tests saw" for one name in a pilot, none of them a use."""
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


def test_a_frame_of_generated_code_is_no_place(tmp_path):
    """A failure that ends in exec'd code: the place is the last real file."""
    text = _trace(tmp_path, ("src/archy/n.py", 4)) + '\n  File "<string>", line 3, in made\n'
    assert ib._deepest(text, tmp_path) == ["src/archy/n.py", 4]
    assert ib._deepest('  File "<frozen importlib._bootstrap>", line 9, in x\n', tmp_path) is None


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

    def run(where: Path, report: Path) -> int:
        assert where == tree
        report.write_text(REPORT.format(**{name: escape(text) for name, text in texts.items()}))
        return 1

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


def test_a_suite_that_could_not_start_is_aborted_and_not_a_run_with_no_failure(
    tmp_path, monkeypatch
):
    """pytest exits 4 and writes no report when `tests/conftest.py` cannot be imported."""
    monkeypatch.setattr(ib, "_run_tests", lambda tree, report: 4)
    assert ib.tested(tmp_path, "shown") == {
        "places": [],
        "aborted": True,
        "failures": 0,
        "about_the_name": 0,
        "unplaced": 0,
    }


WHOLE = "<testsuites><testsuite><testcase/></testsuite></testsuites>"


@pytest.mark.parametrize(
    ("code", "written"),
    [
        (-9, None),
        (137, None),
        (2, WHOLE),
        (3, WHOLE),
        (1, None),
        (0, None),
        (1, "<testsuites"),
        (4, WHOLE),
    ],
    ids=[
        "killed",
        "killed in a shell",
        "interrupted",
        "internal",
        "failed, no report",
        "passed, no report",
        "cut short",
        "could not start, yet a report",
    ],
)
def test_a_run_that_did_not_end_as_a_whole_run_is_an_error_and_never_a_row(
    tmp_path, monkeypatch, code, written
):
    """A killed suite leaves no report, and an interrupted one a part of one. Read
    as `aborted` or as a whole run, the name would be dropped or undercounted and
    never tried again."""

    def run(tree: Path, report: Path) -> int:
        if written is not None:
            report.write_text(written)
        return code

    monkeypatch.setattr(ib, "_run_tests", run)
    with pytest.raises(RuntimeError, match=f"exit {code}"):
        ib.tested(tmp_path, "shown")


def test_a_whole_run_with_no_failure_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(ib, "_run_tests", lambda tree, report: report.write_text(WHOLE) and 0)
    assert ib.tested(tmp_path, "shown")["aborted"] is False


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
        assert "--continue-on-collection-errors" in command, "one broken import ends the suite"
        assert "--tb=native" in command, "pytest's own frames are not the ones read"
        assert how["cwd"] == tmp_path
        return real(["sh", "-c", script], **how)

    monkeypatch.setattr(ib.subprocess, "Popen", popen)
    monkeypatch.setattr(ib, "TEST_LIMIT_SECONDS", 1)
    with pytest.raises(subprocess.TimeoutExpired):
        ib._run_tests(tmp_path, tmp_path / "report.xml")
    assert _gone(marker), "the sleeper outlived the stall"


def _gone(marker: Path) -> bool:
    sleeper = int(marker.read_text())
    return (
        subprocess.run(["ps", "-p", str(sleeper)], capture_output=True, check=False).returncode != 0
    )


def test_an_interrupted_test_run_is_killed_with_everything_under_it(tmp_path, monkeypatch):
    """Ctrl-C reaches the harness while it waits. The suite is in a session of its
    own, so it would go on running in the checkout unless the harness kills it."""
    marker = tmp_path / "pid"
    real = subprocess.Popen

    def popen(command, **how):
        if command[:3] != ["uv", "run", "pytest"]:
            return real(command, **how)
        running = real(["sh", "-c", f"sleep 60 & echo $! > {marker}; wait"], **how)
        waits = iter([KeyboardInterrupt()])
        wait = running.wait

        def interrupted(timeout=None):
            while not marker.exists() or not marker.read_text().strip():
                time.sleep(0.01)
            for stop in waits:
                raise stop
            return wait()

        monkeypatch.setattr(running, "wait", interrupted)
        return running

    monkeypatch.setattr(ib.subprocess, "Popen", popen)
    with pytest.raises(KeyboardInterrupt):
        ib._run_tests(tmp_path, tmp_path / "report.xml")
    assert _gone(marker), "the sleeper outlived the interrupt"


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
    for changed in ("importers_by_name.py", "importers_lister.py", "_supervise.py"):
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
    where = None if tree is None else str(tree)
    return argparse.Namespace(tree=where, group=group, gave_up=[])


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
    assert [row["archy"] for row in rows.values()] == [ib.identity(tree)]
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


def test_the_suite_s_exit_code_is_handed_back(tmp_path, monkeypatch):
    real = subprocess.Popen
    monkeypatch.setattr(
        ib.subprocess, "Popen", lambda command, **how: real(["sh", "-c", "exit 3"], **how)
    )
    assert ib._run_tests(tmp_path, tmp_path / "report.xml") == 3


def _failed(name: str, times: int) -> None:
    ib.STATE.mkdir(parents=True, exist_ok=True)
    with (ib.STATE / "ledger.jsonl").open("a") as ledger:
        for attempt in range(times):
            row = {"key": name, "status": "error", "error": f"crash {attempt}"}
            ledger.write(json.dumps(row) + "\n")


def test_the_report_stage_gives_up_a_name_with_three_errors_and_says_the_last(
    tree, staged, capsys, monkeypatch
):
    ib._sample_stage(_args(tree))
    capsys.readouterr()
    lost = ib.key(ib.units("pilot")[0])
    _failed(lost, 3)
    monkeypatch.setattr(sys, "argv", ["importers_by_name.py", "report", "--group", "pilot"])
    sys.argv += ["--gave-up", lost]
    ib.main()
    said = json.loads(capsys.readouterr().out)
    assert (said["gave_up"], said["rows"]) == ([lost], 0)
    assert said["gave_up_errors"] == {lost: "crash 2"}


@pytest.mark.parametrize("times", [0, 2])
def test_a_name_is_not_given_up_before_the_ledger_shows_three_errors(tree, staged, times):
    ib._sample_stage(_args(tree))
    lost = ib.key(ib.units("pilot")[0])
    _failed(lost, times)
    with (ib.STATE / "ledger.jsonl").open("a") as ledger:
        ledger.write(json.dumps({"key": lost, "status": "stalled"}) + "\n")
    with pytest.raises(SystemExit, match="fewer than 3 error rows"):
        ib._report_stage(argparse.Namespace(group="pilot", gave_up=[lost]))
