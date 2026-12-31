"""The harness of the `archy check` against human labels study (#1265): what it
reads from the replication package, how it checks a translated rule can fire, and
the readings it makes."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import subprocess
from pathlib import Path

import pytest

from tests.affected_recall_helpers import IDENTITY, answer, git_in

cl = importlib.import_module("check_labels")

SHA = "a" * 40
SNAP = "b" * 40


def _csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _reviewed(review_id: str, text: str, label: str, **more: str) -> dict:
    """A row of a review sheet; `repo` and the sheet's own columns come in `more`."""
    base = {"review_id": review_id, "context_file": "AGENTS.md", "rule_text": text}
    return {**base, "applies_to": "pkg/", "final_label": label, **more}


LANGUAGES = {"py/one": "Python", "py/two": "Python", "py/three": "Python", "go/x": "Go"}
# rule id, repository, the rule's own language, its sentence
LISTED = [
    ("py/one#1", "py/one", "Python", "ports never import adapters"),
    ("py/two#2", "py/two", "Python", "a and b never import each other"),
    ("py/three#3", "py/three", "Python", "core never imports cli"),
    ("py/three#4", "py/three", "TypeScript", "web never imports api"),
    ("py/one#5", "py/one", "Python", "an unreviewed rule beside reviewed ones"),
    ("go/x#6", "go/x", "Go", "cmd never imports internal"),
]
SPLIT = "a and b never import each other"
BROKEN_SHEET = [
    _reviewed("R3-001", LISTED[0][3], "CONFIRMED_BROKEN", repo="py/one", rule_id="py/one#1"),
    _reviewed("R3-002", SPLIT, "FALSE_MAPPING", repo="py/two", rule_id="py/two#2")
    | {"applies_to": "pkg/a/"},
    _reviewed("R3-003", SPLIT, "CONFIRMED_BROKEN", repo="py/two", rule_id="py/two#2")
    | {"applies_to": "pkg/b/"},
    _reviewed("R3-004", LISTED[5][3], "CONFIRMED_BROKEN", repo="go/x", rule_id="go/x#6"),
]
HELD_SHEET = [
    _reviewed(
        "R4-001",
        "domain imports nothing",
        "HOLDS",
        repo="py/one",
        code_at_snapshot=f"https://github.com/py/one/tree/{SNAP}",
    )
]


def _rule(rule_id: str, repo: str, language: str, text: str) -> dict:
    row = {"rule_id": rule_id, "repo": repo, "language": language, "context_file": "CLAUDE.md"}
    return {**row, "rule_text": text, "written_commit": SHA}


@pytest.fixture
def package(tmp_path: Path) -> Path:
    """A package with three Python projects and one Go project. `py/one` has a
    broken rule and a held one; `py/two` has one sentence reviewed as two rows;
    `py/three` has no reviewed rule, and one rule nobody reviewed; `go/x` has a
    reviewed rule and an unreviewed one."""
    where = tmp_path / "package"
    projects = [{"repo": repo, "main_language": language} for repo, language in LANGUAGES.items()]
    _csv(where / "data/processed/projects.csv", projects)
    _csv(where / "data/processed/dependency_rules.csv", [_rule(*listed) for listed in LISTED])
    _csv(where / cl.SHEETS["R3"], BROKEN_SHEET)
    _csv(where / cl.SHEETS["R4"], HELD_SHEET)
    return where


def _id(prefix: str, *said: str) -> str:
    """The id the pre-registration defines, worked here from its words: the first
    eight hex digits of the SHA-256 of repository, file, sentence and part."""
    return f"{prefix}-{hashlib.sha256(chr(10).join(said).encode()).hexdigest()[:8]}"


ONE = _id("R", "py/one", "AGENTS.md", LISTED[0][3], "")
TWO_A = _id("R", "py/two", "AGENTS.md", SPLIT, "pkg/a/")
TWO_B = _id("R", "py/two", "AGENTS.md", SPLIT, "pkg/b/")
HELD = _id("R", "py/one", "AGENTS.md", "domain imports nothing", "")


def test_a_reviewed_rule_is_listed_for_the_translator_without_its_label(package):
    """Four reviewed rules of Python projects; the Go project's is left out. Nothing
    of the label or of the package's structured fields is in the list, except the
    subject of a row whose sentence was split over two rows."""
    listed = cl.build_rules(package)
    assert sorted(rule["id"] for rule in listed) == sorted([ONE, TWO_A, TWO_B, HELD])
    keys = {"id", "repo", "commit", "context_file", "rule_text", "part"}
    assert all(set(rule) == keys for rule in listed)
    parts = {rule["id"]: rule["part"] for rule in listed}
    assert parts == {ONE: None, TWO_A: "pkg/a/", TWO_B: "pkg/b/", HELD: None}
    assert not any(word in json.dumps(listed) for word in ("BROKEN", "HOLDS", "R3", "R4"))


def test_neither_an_id_nor_the_order_of_the_list_tells_which_sheet_a_rule_is_on(package):
    """The list is in the order of its ids, which are hashes. Moving the broken rule
    of `py/one` to the sheet of held rules, read at the same commit, changes
    nothing a translator is given."""
    before = cl.build_rules(package)
    assert [rule["id"] for rule in before] == sorted(rule["id"] for rule in before)
    moved = {**BROKEN_SHEET[0], "code_at_snapshot": f"https://github.com/py/one/tree/{SHA}"}
    _csv(package / cl.SHEETS["R3"], BROKEN_SHEET[1:])
    _csv(package / cl.SHEETS["R4"], [{**HELD_SHEET[0], "rule_id": ""}, moved])
    assert cl.build_rules(package) == before


def test_a_broken_rule_is_read_where_it_was_written_and_a_held_one_at_the_snapshot(package):
    commits = {rule["id"]: rule["commit"] for rule in cl.build_rules(package)}
    assert (commits[ONE], commits[HELD]) == (SHA, SNAP)


def test_a_held_rule_with_no_snapshot_commit_stops_the_listing(package):
    _csv(
        package / cl.SHEETS["R4"],
        [
            _reviewed(
                "R4-001", "x", "HOLDS", repo="py/one", code_at_snapshot="https://github.com/py/one"
            )
        ],
    )
    with pytest.raises(SystemExit, match="R4-001 names no snapshot commit"):
        cl.build_rules(package)


def test_two_rows_that_would_share_an_id_stop_the_listing(package):
    """The same sentence of the same file, reviewed twice with the same subject."""
    twice = [BROKEN_SHEET[0], {**BROKEN_SHEET[0], "review_id": "R3-009"}]
    _csv(package / cl.SHEETS["R3"], twice)
    with pytest.raises(SystemExit, match="the same sentence, file and part"):
        cl.build_rules(package)


def test_the_pilot_is_the_unreviewed_python_rules_of_repositories_with_no_reviewed_rule(package):
    """`py/three#3` only: `#4` is a TypeScript rule of the same project, `py/one#5`
    sits beside reviewed rules, and `go/x` is not a Python project."""
    pilot = cl.build_pilot(package)
    assert [(rule["id"], rule["repo"], rule["commit"], rule["part"]) for rule in pilot] == [
        (_id("P", "py/three", "CLAUDE.md", "core never imports cli", ""), "py/three", SHA, None)
    ]


def test_the_labels_are_those_of_the_reviewed_python_rules_by_the_ids_of_the_list(package):
    assert cl.labels(package) == {
        ONE: "CONFIRMED_BROKEN",
        TWO_A: "FALSE_MAPPING",
        TWO_B: "CONFIRMED_BROKEN",
        HELD: "HOLDS",
    }


@pytest.fixture
def pinned(tmp_path: Path, monkeypatch) -> dict[str, str]:
    """A local repository standing in for the package, already cloned into the
    state directory, with two commits."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "state")
    where = tmp_path / "state" / "package"
    where.mkdir(parents=True)
    git_in(where, "init", "-q")
    (where / "README.md").write_text("one\n")
    git_in(where, "add", "-A")
    git_in(where, "commit", "-q", "-m", "one")
    first = git_in(where, "rev-parse", "HEAD")
    git_in(where, "commit", "-q", "--allow-empty", "-m", "two")
    return {"first": first, "second": git_in(where, "rev-parse", "HEAD"), "where": str(where)}


def test_the_package_is_used_only_at_its_pinned_commit_and_unedited(pinned, monkeypatch):
    monkeypatch.setattr(cl, "PACKAGE_PIN", pinned["second"])
    assert str(cl.package()) == pinned["where"]
    Path(pinned["where"], "README.md").write_text("edited\n")
    with pytest.raises(SystemExit, match="unedited"):
        cl.package()
    git_in(Path(pinned["where"]), "checkout", "-q", "README.md")
    monkeypatch.setattr(cl, "PACKAGE_PIN", pinned["first"])
    with pytest.raises(SystemExit, match="is not the package"):
        cl.package()


def test_a_package_that_is_not_there_yet_is_cloned_and_put_at_its_pin(
    pinned, tmp_path, monkeypatch
):
    """The clone goes under a state directory that does not exist yet, and ends at
    the pinned commit, which is not the newest."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "fresh" / "state")
    monkeypatch.setattr(cl, "PACKAGE_URL", pinned["where"])
    monkeypatch.setattr(cl, "PACKAGE_PIN", pinned["first"])
    where = cl.package()
    assert where == tmp_path / "fresh" / "state" / "package"
    assert git_in(where, "rev-parse", "HEAD") == pinned["first"] != pinned["second"]


# --- one rule, on a real project and a real archy ------------------------------------

CONFIG = """\
layers:
  ports:
    modules: ["pkg.ports.**"]
  adapters:
    modules: ["pkg.adapters.**"]
forbid:
  - from: ports
    to: adapters
"""
DEAD = CONFIG.replace("pkg.ports.**", "pkg.harbour.**")
PLANT = {"path": "pkg/ports/_canary.py", "source": "from pkg.adapters import db\n"}


def _translation(config: str = CONFIG) -> dict:
    return {"status": "translated", "scan": ".", "config": config, "canary": PLANT}


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    """`pkg.ports.clean` imports nothing; `pkg.ports.leaky` imports an adapter."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "state")
    root = tmp_path / "project"
    files = {
        "pkg/__init__.py": "",
        "pkg/ports/__init__.py": "",
        "pkg/ports/clean.py": "X = 1\n",
        "pkg/adapters/__init__.py": "",
        "pkg/adapters/db.py": "Y = 1\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _leak(project: Path) -> None:
    (project / "pkg/ports/leaky.py").write_text("import os\nfrom pkg.adapters import db\n")


CLEAN = {
    "status": "ok",
    "passed": True,
    "violations": [],
    "empty_layers": [],
    "unparsed_files": 0,
}


def test_a_rule_the_project_keeps_passes_and_one_it_breaks_names_the_import(project):
    assert cl.check(project, "r", _translation()) == CLEAN
    _leak(project)
    broken = cl.check(project, "r", _translation())
    assert (broken["status"], broken["passed"]) == ("ok", False)
    assert broken["violations"] == [
        {
            "source": "pkg.ports.leaky",
            "target": "pkg.adapters.db",
            "path": "pkg/ports/leaky.py",
            "lines": [2],
            "rule": "ports",
        }
    ]


HALF = CONFIG.replace("forbid:", '  harbour:\n    modules: ["pkg.harbour.**"]\nforbid:')


def test_a_scan_keeps_what_would_show_a_rule_that_is_half_dead(project):
    """A layer that matches no module, and a file that does not parse."""
    (project / "pkg/ports/torn.py").write_text("def broken(:\n")
    done = cl.check(project, "r", _translation(HALF))
    assert done["status"] == "ok"
    assert (done["empty_layers"], done["unparsed_files"]) == (["harbour"], 1)


def test_the_configuration_is_written_outside_the_project_with_the_size_limit_lifted(project):
    cl.check(project, "R-00000001", _translation())
    written = (cl.STATE / "configs" / "R-00000001.yaml").read_text()
    assert written == CONFIG + "max_modules: 0\n"
    assert not list(project.rglob("*.yaml"))


def test_a_canary_fires_on_a_live_rule_and_leaves_no_file_behind(project):
    assert cl.canary(project, "r", _translation()) == {"canary": "fired"}
    assert not (project / PLANT["path"]).exists()


def test_a_canary_fires_on_a_rule_the_project_already_breaks(project):
    _leak(project)
    assert cl.canary(project, "r", _translation()) == {"canary": "fired"}


def _harmless() -> dict:
    return {**_translation(), "canary": {**PLANT, "source": "import os\n"}}


def test_only_a_violation_in_the_canary_file_counts(project):
    """The project breaks the rule in `leaky.py`, and that is still reported with
    the canary in place. A canary that imports nothing forbidden has not fired."""
    _leak(project)
    assert cl.check(project, "r", _harmless())["violations"]
    assert cl.canary(project, "r", _harmless()) == {"canary": "dead"}


def test_a_rule_whose_layer_matches_nothing_is_dead(project):
    """`pkg.harbour.**` matches no module, so nothing the canary imports is forbidden.
    Without the canary this rule would read as one the project keeps."""
    assert cl.canary(project, "r", _translation(DEAD)) == {"canary": "dead"}
    assert not (project / PLANT["path"]).exists()


def test_a_canary_never_overwrites_a_file_of_the_project(project):
    (project / PLANT["path"]).write_text("KEEP = 1\n")
    with pytest.raises(ValueError, match="would overwrite"):
        cl.canary(project, "r", _translation())
    assert (project / PLANT["path"]).read_text() == "KEEP = 1\n"


def test_a_canary_outside_the_scanned_directory_is_refused_before_anything_is_written(project):
    outside = {**_translation(), "scan": "pkg", "canary": {**PLANT, "path": "tools/_canary.py"}}
    with pytest.raises(ValueError):
        cl.canary(project, "r", outside)
    assert not (project / "tools").exists()


def test_the_canary_file_is_removed_when_the_check_fails(project, monkeypatch):
    def boom(*args):
        raise RuntimeError("archy fell over")

    monkeypatch.setattr(cl, "check", boom)
    with pytest.raises(RuntimeError):
        cl.canary(project, "r", _translation())
    assert not (project / PLANT["path"]).exists()


def test_the_directories_made_for_a_canary_are_removed_and_the_projects_own_are_kept(project):
    deep = {**_translation(), "canary": {**PLANT, "path": "pkg/ports/new/deep/_canary.py"}}
    before = sorted(path for path in project.rglob("*"))
    cl.canary(project, "r", deep)
    assert sorted(path for path in project.rglob("*")) == before
    assert (project / "pkg/ports").is_dir()


def test_a_canary_whose_own_check_gave_no_verdict_is_unmeasured_and_says_why(project, monkeypatch):
    """A refusal with the file in place is not a rule that cannot fire."""
    monkeypatch.setattr(cl, "_archy", lambda *args: answer(2, err="Error: two files, one name"))
    assert cl.canary(project, "r", _translation()) == {
        "canary": "unmeasured",
        "canary_reason": "refused: Error: two files, one name",
    }
    assert not (project / PLANT["path"]).exists()


HELD_OUT = json.dumps({"passed": True, "violations": [], "coverage": {"empty_layers": []}})
FAILED_OUT = json.dumps({"passed": False, "violations": [], "coverage": {"empty_layers": []}})


@pytest.mark.parametrize(
    ("done", "expected"),
    [
        (
            (2, "", "note\nError: bad layer\nhint"),
            {"status": "refused", "reason": "Error: bad layer"},
        ),
        ((2, "", "first\nlast line\n"), {"status": "refused", "reason": "last line"}),
        ((2, HELD_OUT, "Error: x"), {"status": "refused", "reason": "Error: x"}),
        ((3, "", "Traceback\nKeyError: 'x'"), {"status": "crashed", "reason": "KeyError: 'x'"}),
        ((3, HELD_OUT, "odd"), {"status": "crashed", "reason": "odd"}),
        ((1, "", "Traceback\nKeyError: 'x'"), {"status": "crashed", "reason": "KeyError: 'x'"}),
        ((0, "not json", ""), {"status": "crashed", "reason": ""}),
        ((-9, "", ""), {"status": "crashed", "reason": ""}),
        (
            (1, FAILED_OUT, ""),
            {"status": "failed_without_violation", "reason": "exit 1 and no layer violation"},
        ),
    ],
)
def test_a_check_that_printed_no_verdict_is_told_apart_and_keeps_its_reason(
    project, monkeypatch, done, expected
):
    """An uncaught exception in archy exits 1 with nothing on stdout: a crash, not a
    verdict. A check that fails with no layer violation is not a rule that holds."""
    code, out, err = done
    monkeypatch.setattr(cl, "_archy", lambda *args: answer(code, out, err))
    assert cl.check(project, "r", _translation()) == expected


def test_a_check_that_outlasts_its_limit_is_a_result_of_its_own(project, monkeypatch):
    def slow(*args):
        raise subprocess.TimeoutExpired("archy", 1)

    monkeypatch.setattr(cl, "_archy", slow)
    assert cl.check(project, "r", _translation())["status"] == "timed_out"
    assert cl.canary(project, "r", _translation())["canary"] == "unmeasured"


def test_archy_is_asked_for_the_scan_path_under_the_checkout(project, monkeypatch):
    asked = []
    monkeypatch.setattr(cl, "_archy", lambda *args: asked.append(args) or answer(2, err="Error: x"))
    cl.check(project, "r", {**_translation(), "scan": "pkg"})
    config = str(cl.STATE / "configs" / "r.yaml")
    assert asked == [("check", str(project / "pkg"), "--config", config, "--format", "json")]


# --- checkout ------------------------------------------------------------------------


@pytest.fixture
def remote(tmp_path: Path, monkeypatch) -> dict:
    """A repository to fetch from, and the rule that names its newest commit."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "state")
    origin = tmp_path / "origin"
    origin.mkdir()
    git_in(origin, "init", "-q")
    (origin / "a.py").write_text("X = 1\n")
    (origin / ".gitignore").write_text("*.tmp\n")
    git_in(origin, "add", "-A")
    git_in(origin, "commit", "-q", "-m", "one")
    monkeypatch.setattr(cl, "_url", lambda repo: str(origin))
    return {"repo": "own/name", "commit": git_in(origin, "rev-parse", "HEAD")}


def test_a_checkout_is_the_repository_at_the_rules_commit(remote):
    where = cl.checkout(remote)
    assert where == cl.STATE / "repos" / f"own__name@{remote['commit'][:12]}"
    assert (where / "a.py").read_text() == "X = 1\n"
    assert git_in(where, "rev-parse", "HEAD") == remote["commit"]
    assert cl.checkout(remote) == where, "the second call reuses it"


@pytest.mark.parametrize("left", ["left.py", "ignored.tmp"])
def test_a_checkout_with_something_left_in_it_is_refused(remote, left):
    """Also a file the project's own `.gitignore` would hide."""
    where = cl.checkout(remote)
    (where / left).write_text("X = 2\n")
    with pytest.raises(RuntimeError, match="unedited"):
        cl.checkout(remote)


def test_a_checkout_at_another_commit_is_refused(remote):
    where = cl.checkout(remote)
    git_in(where, "commit", "-q", "--allow-empty", "-m", "moved")
    with pytest.raises(RuntimeError, match="is not own/name at"):
        cl.checkout(remote)


def test_a_fetch_that_fails_leaves_nothing_behind_and_can_be_tried_again(remote, monkeypatch):
    origin = cl._url("own/name")
    monkeypatch.setattr(cl, "_url", lambda repo: origin + "-gone")
    with pytest.raises(cl.NotFetched, match=r"own/name at \w+ was not fetched"):
        cl.checkout(remote)
    assert not list((cl.STATE / "repos").iterdir())
    monkeypatch.setattr(cl, "_url", lambda repo: origin)
    assert (cl.checkout(remote) / "a.py").is_file()


def test_a_commit_the_repository_does_not_have_is_unavailable(remote):
    with pytest.raises(cl.NotFetched):
        cl.checkout({**remote, "commit": "c" * 40})
    assert not list((cl.STATE / "repos").iterdir())


# --- measure -------------------------------------------------------------------------


@pytest.fixture
def translated(project, monkeypatch):
    """`measure` on the toy project, with the translations given by the test."""

    def run(translation: dict, **how: bool) -> dict:
        monkeypatch.setattr(cl, "translations", lambda: {"R-1": translation})
        monkeypatch.setattr(cl, "checkout", lambda rule: project)
        return cl.measure({"id": "R-1"}, IDENTITY, **how)

    return run


def test_a_translated_rule_is_checked_and_then_given_its_canary(project, translated):
    _leak(project)
    row = translated(_translation())
    assert (row["archy"], row["translated"], row["canary"]) == (IDENTITY, True, "fired")
    assert row["translation"] == cl.digest(_translation())
    assert [found["source"] for found in row["scan"]["violations"]] == ["pkg.ports.leaky"]
    assert cl.verdict(row) == "broken"


def test_a_rule_the_project_breaks_whose_canary_does_not_fire_is_dead(project, translated):
    _leak(project)
    row = translated(_harmless())
    assert row["scan"]["violations"]
    assert (row["canary"], cl.verdict(row)) == ("dead", "dead")


def test_a_sentence_with_no_translation_has_a_row_with_its_shape(translated):
    said = {"status": "inexpressible", "shape": "imported_name"}
    row = translated(said)
    assert row == {
        "archy": IDENTITY,
        "translation": cl.digest(said),
        "translated": False,
        "shape": "imported_name",
    }
    assert cl.verdict(row) == "inexpressible"


@pytest.mark.parametrize(
    ("translation", "message"),
    [
        ({"status": "inexpressible", "shape": "whatever"}, "R-1 has the shape 'whatever'"),
        ({"status": "inexpressible"}, "R-1 has the shape None"),
        ({"status": "translatd"}, "R-1 has the status 'translatd'"),
        ({}, "R-1 has the status None"),
        (
            {"status": "translated", "config": CONFIG + "min_layers_present: 2\n"},
            "R-1 sets \\['min_layers_present'\\]",
        ),
        ({"status": "translated", "config": "- layers\n"}, "R-1 has a `config` that is not"),
        ({"status": "translated", "config": ""}, "R-1 has a `config` that is not"),
        ({"status": "translated", "config": {"layers": {}}}, "R-1 has a `config` that is not"),
        ({"status": "translated", "config": CONFIG, "canary": PLANT}, "R-1 needs a `scan`"),
        ({"status": "translated", "config": CONFIG, "scan": "."}, "R-1 needs a `scan`"),
        (
            {"status": "translated", "config": CONFIG, "scan": ".", "canary": {"path": "a.py"}},
            "R-1 needs a `scan`",
        ),
        (
            {"status": "translated", "config": CONFIG, "scan": ".", "canary": ["a.py", "x"]},
            "R-1 needs a `scan`",
        ),
        (
            {"status": "translated", "config": CONFIG, "scan": 1, "canary": PLANT},
            "R-1 needs a `scan`",
        ),
    ],
)
def test_a_translation_that_is_not_one_is_an_error_and_not_a_row(translated, translation, message):
    """A key such as `min_layers_present` can fail a check with no violation."""
    with pytest.raises(ValueError, match=message):
        translated(translation)


def test_a_repository_that_cannot_be_fetched_is_an_error_until_the_run_gives_up(
    translated, monkeypatch
):
    def gone(rule):
        raise cl.NotFetched("own/name at abc was not fetched: not found")

    def run(**how: bool) -> dict:
        monkeypatch.setattr(cl, "translations", lambda: {"R-1": _translation()})
        monkeypatch.setattr(cl, "checkout", gone)
        return cl.measure({"id": "R-1"}, IDENTITY, **how)

    with pytest.raises(cl.NotFetched):
        run()
    row = run(give_up=True)
    assert row["scan"] == {
        "status": "unavailable",
        "reason": "own/name at abc was not fetched: not found",
    }
    assert cl.verdict(row) == "unmeasured"
    assert row["canary"] == "unmeasured", "no clone, so no canary was ever planted"


def test_a_translation_that_changes_has_another_digest_and_another_ledger_key(monkeypatch):
    first, second = _translation(), _translation(DEAD)
    assert cl.digest(first) != cl.digest(second)
    assert cl.digest(first) == cl.digest(dict(reversed(first.items()))), "not the order of keys"
    monkeypatch.setattr(cl, "translations", lambda: {"R-1": first})
    assert cl.unit({"id": "R-1"}) == f"R-1@{cl.digest(first)}"
    with pytest.raises(KeyError):
        cl.unit({"id": "R-2"})


# --- the rule list on disk -------------------------------------------------------------


def test_the_rules_stage_writes_both_groups_and_the_pin(package, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cl, "package", lambda: package)
    monkeypatch.setattr(cl, "RULES", tmp_path / "rules.json")
    cl._rules_stage(argparse.Namespace(group="reviewed"))
    written = json.loads((tmp_path / "rules.json").read_text())
    assert written["package"] == cl.PACKAGE_PIN
    assert written["reviewed"] == cl.build_rules(package)
    assert written["pilot"] == cl.build_pilot(package)
    assert (len(written["reviewed"]), len(written["pilot"])) == (4, 1)
    assert "4 reviewed and 1 pilot rules written" in capsys.readouterr().out


def test_a_translation_is_the_same_one_whatever_its_notes_say():
    """The notes are for a reader. Any other field makes it another translation."""
    said = _translation()
    assert cl.digest({**said, "notes": "first"}) == cl.digest({**said, "notes": "second"})
    assert cl.digest({**said, "notes": "first"}) == cl.digest(said)
    assert cl.digest({**said, "scan": "src"}) != cl.digest(said)
