"""The harness of the `archy check` against human labels study (#1265): what it
reads from the replication package, how it checks a translated rule can fire, and
the readings it makes."""

from __future__ import annotations

import csv
import importlib
import json
import subprocess
import sys
from collections import Counter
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


def test_a_reviewed_rule_is_listed_for_the_translator_without_its_label(package):
    """Four reviewed rules of Python projects; the Go project's is left out. Nothing
    of the label or of the package's structured fields is in the list, except the
    subject of a row whose sentence was split over two rows."""
    listed = cl.build_rules(package)
    assert [rule["id"] for rule in listed] == ["R3-001", "R3-002", "R3-003", "R4-001"]
    assert all(
        set(rule) == {"id", "sheet", "repo", "commit", "context_file", "rule_text", "part"}
        for rule in listed
    )
    assert [rule["part"] for rule in listed] == [None, "pkg/a/", "pkg/b/", None]
    assert "BROKEN" not in json.dumps(listed)
    assert "HOLDS" not in json.dumps(listed)


def test_a_broken_rule_is_read_where_it_was_written_and_a_held_one_at_the_snapshot(package):
    by_id = {rule["id"]: rule for rule in cl.build_rules(package)}
    assert (by_id["R3-001"]["sheet"], by_id["R3-001"]["commit"]) == ("R3", SHA)
    assert (by_id["R4-001"]["sheet"], by_id["R4-001"]["commit"]) == ("R4", SNAP)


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


def test_the_pilot_is_the_unreviewed_python_rules_of_repositories_with_no_reviewed_rule(package):
    """`py/three#3` only: `#4` is a TypeScript rule of the same project, `py/one#5`
    sits beside reviewed rules, and `go/x` is not a Python project."""
    pilot = cl.build_pilot(package)
    assert [(rule["id"], rule["sheet"], rule["commit"]) for rule in pilot] == [
        ("P-py/three#3", "pilot", SHA)
    ]


def test_the_labels_are_those_of_the_reviewed_python_rules(package):
    assert cl.labels(package) == {
        "R3-001": "CONFIRMED_BROKEN",
        "R3-002": "FALSE_MAPPING",
        "R3-003": "CONFIRMED_BROKEN",
        "R4-001": "HOLDS",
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


def test_a_rule_the_project_keeps_passes_and_one_it_breaks_names_the_import(project):
    held = cl.check(project, "r", _translation())
    assert held == {"status": "ok", "passed": True, "violations": []}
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


def test_the_configuration_is_written_outside_the_project(project):
    cl.check(project, "R3-001", _translation())
    assert (cl.STATE / "configs" / "R3-001.yaml").read_text() == CONFIG
    assert not list(project.rglob("*.yaml"))


def test_a_canary_fires_on_a_live_rule_and_leaves_no_file_behind(project):
    before = cl.check(project, "r", _translation())
    assert cl.canary(project, "r", _translation(), before) == "fired"
    assert not (project / PLANT["path"]).exists()


def test_a_canary_fires_on_a_rule_the_project_already_breaks(project):
    """The violation from before does not count: the canary's own must be new."""
    _leak(project)
    before = cl.check(project, "r", _translation())
    assert before["violations"]
    assert cl.canary(project, "r", _translation(), before) == "fired"


def test_a_canary_that_adds_no_violation_is_dead_on_a_rule_already_broken(project):
    """The project's own violation is still reported after the plant, and it is not
    the canary's: a canary that imports nothing forbidden has not fired."""
    _leak(project)
    harmless = {**_translation(), "canary": {**PLANT, "source": "import os\n"}}
    before = cl.check(project, "r", harmless)
    assert before["violations"]
    assert cl.canary(project, "r", harmless, before) == "dead"


def test_a_rule_whose_layer_matches_nothing_is_dead(project):
    """`pkg.harbour.**` matches no module, so nothing the canary imports is forbidden.
    Without the canary this rule would read as one the project keeps."""
    before = cl.check(project, "r", _translation(DEAD))
    assert cl.canary(project, "r", _translation(DEAD), before) == "dead"
    assert not (project / PLANT["path"]).exists()


def test_a_canary_never_overwrites_a_file_of_the_project(project):
    (project / PLANT["path"]).write_text("KEEP = 1\n")
    with pytest.raises(ValueError, match="would overwrite"):
        cl.canary(project, "r", _translation(), {"violations": []})
    assert (project / PLANT["path"]).read_text() == "KEEP = 1\n"


def test_the_canary_file_is_removed_when_the_check_fails(project, monkeypatch):
    def boom(*args):
        raise RuntimeError("archy fell over")

    monkeypatch.setattr(cl, "check", boom)
    with pytest.raises(RuntimeError):
        cl.canary(project, "r", _translation(), {"violations": []})
    assert not (project / PLANT["path"]).exists()


@pytest.mark.parametrize(
    ("done", "expected"),
    [
        ((2, "note\nError: bad layer\nhint"), {"status": "refused", "reason": "Error: bad layer"}),
        ((2, "first\nlast line\n"), {"status": "refused", "reason": "last line"}),
        ((3, "Traceback\nKeyError: 'x'"), {"status": "crashed", "reason": "KeyError: 'x'"}),
        ((-9, ""), {"status": "crashed", "reason": ""}),
    ],
)
def test_a_refusal_and_a_crash_are_told_apart_and_keep_their_reason(
    project, monkeypatch, done, expected
):
    code, err = done
    monkeypatch.setattr(cl, "_archy", lambda *args: answer(code, err=err))
    assert cl.check(project, "r", _translation()) == expected


def test_a_check_that_outlasts_its_limit_is_a_result_of_its_own(project, monkeypatch):
    def slow(*args):
        raise subprocess.TimeoutExpired("archy", 1)

    monkeypatch.setattr(cl, "_archy", slow)
    assert cl.check(project, "r", _translation()) == {"status": "timed_out"}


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


def test_a_checkout_with_something_left_in_it_is_refused(remote):
    where = cl.checkout(remote)
    (where / "left.py").write_text("X = 2\n")
    with pytest.raises(SystemExit, match="unedited"):
        cl.checkout(remote)


def test_a_checkout_at_another_commit_is_refused(remote):
    where = cl.checkout(remote)
    git_in(where, "commit", "-q", "--allow-empty", "-m", "moved")
    with pytest.raises(SystemExit, match="is not own/name at"):
        cl.checkout(remote)


# --- measure -------------------------------------------------------------------------


@pytest.fixture
def translated(project, monkeypatch):
    """`measure` on the toy project, with the translations given by the test."""

    def run(translation: dict) -> dict:
        monkeypatch.setattr(cl, "translations", lambda: {"R3-001": translation})
        monkeypatch.setattr(cl, "checkout", lambda rule: project)
        return cl.measure({"id": "R3-001"}, IDENTITY)

    return run


def test_a_translated_rule_is_checked_and_then_given_its_canary(project, translated):
    _leak(project)
    row = translated(_translation())
    assert (row["archy"], row["translated"], row["canary"]) == (IDENTITY, True, "fired")
    assert [found["source"] for found in row["scan"]["violations"]] == ["pkg.ports.leaky"]
    assert cl.verdict(row) == "broken"


def test_the_canary_is_read_against_the_scan_of_the_same_rule(project, translated):
    """`measure` hands the canary the scan it has just made. Given an empty one, the
    project's own violation would pass for the canary's and a dead rule read as live."""
    _leak(project)
    row = translated({**_translation(), "canary": {**PLANT, "source": "import os\n"}})
    assert row["scan"]["violations"]
    assert row["canary"] == "dead"
    assert cl.verdict(row) == "dead"


def test_a_sentence_with_no_translation_has_a_row_with_its_shape(translated):
    row = translated({"status": "inexpressible", "shape": "imported_name"})
    assert row == {"archy": IDENTITY, "translated": False, "shape": "imported_name"}
    assert cl.verdict(row) == "inexpressible"


def test_a_shape_outside_the_known_ones_is_an_error_not_a_row(translated):
    with pytest.raises(ValueError, match="R3-001 has the shape 'whatever'"):
        translated({"status": "inexpressible", "shape": "whatever"})


# --- readings ------------------------------------------------------------------------


def _row(said: str) -> dict:
    """A ledger row whose verdict is `said`."""
    if said == "inexpressible":
        return {"translated": False, "shape": "other"}
    scans = {
        "broken": {"status": "ok", "violations": [{"source": "a", "target": "b", "lines": [3]}]},
        "holds": {"status": "ok", "violations": []},
        "dead": {"status": "ok", "violations": []},
        "unmeasured": {"status": "refused", "reason": "Error: x"},
    }
    return {
        "translated": True,
        "scan": scans[said],
        "canary": "dead" if said == "dead" else "fired",
    }


@pytest.mark.parametrize("said", cl.VERDICTS)
def test_each_verdict_is_read_from_its_row(said):
    assert cl.verdict(_row(said)) == said


def test_a_scan_that_gave_no_verdict_is_unmeasured_whatever_its_canary_did():
    row = {**_row("unmeasured"), "canary": "dead"}
    assert cl.verdict(row) == "unmeasured"


@pytest.mark.parametrize(
    ("label", "said", "expected"),
    [
        ("CONFIRMED_BROKEN", "broken", True),
        ("MISSED_VIOLATION", "broken", True),
        ("MISSED_VIOLATION", "holds", False),
        ("HOLDS", "holds", True),
        ("HOLDS", "broken", False),
        ("FALSE_MAPPING", "broken", None),
        ("FALSE_MAPPING", "holds", None),
        ("HOLDS", "dead", None),
        ("CONFIRMED_BROKEN", "inexpressible", None),
        ("CONFIRMED_BROKEN", "unmeasured", None),
    ],
)
def test_a_verdict_agrees_only_with_a_label_that_speaks_about_the_code(label, said, expected):
    assert cl.agrees(label, said) is expected


def _study(**counts: int) -> tuple[list[dict], dict[str, dict], dict[str, str]]:
    """Rules, rows and labels from counts named `<label>_<verdict>`, where the label
    is `broken`, `holds` or `mapping`."""
    names = {"broken": "CONFIRMED_BROKEN", "holds": "HOLDS", "mapping": "FALSE_MAPPING"}
    listed, rows, known = [], {}, {}
    for name, count in counts.items():
        label, said = name.split("_", 1)
        for number in range(count):
            rule = {"id": f"{name}{number}", "repo": "own/name"}
            listed.append(rule)
            rows[rule["id"]] = _row(said)
            known[rule["id"]] = names[label]
    return listed, rows, known


def test_coverage_counts_the_rules_with_a_verdict_among_those_whose_label_speaks(tmp_path):
    """24 rules with a label about the code, 18 with a verdict: 0.75, at the bar. The
    five FALSE_MAPPING rules have verdicts and are not counted either way."""
    at = cl.report(
        *_study(
            broken_broken=12,
            holds_holds=6,
            broken_inexpressible=4,
            holds_dead=1,
            broken_unmeasured=1,
            mapping_broken=5,
        )
    )
    assert at["coverage"] == {"judged": 24, "covered": 18, "share": 0.75, "reading": "covers"}
    under = cl.report(*_study(broken_broken=12, holds_holds=5, broken_inexpressible=7))
    assert under["coverage"] == {
        "judged": 24,
        "covered": 17,
        "share": 0.7083,
        "reading": "falls_short",
    }


def test_agreement_is_read_on_the_covered_rules_and_names_each_disagreement():
    """20 covered, 18 of them agreeing: 0.9, at the bar. One broken rule read as held
    is a miss, and one held rule read as broken is a false alarm."""
    at = cl.report(*_study(broken_broken=12, holds_holds=6, broken_holds=1, holds_broken=1))
    assert at["agreement"] == {
        "covered": 20,
        "agreed": 18,
        "share": 0.9,
        "reading": "agrees",
        "missed": ["broken_holds0"],
        "false_alarms": ["holds_broken0"],
    }
    under = cl.report(*_study(broken_broken=12, holds_holds=5, broken_holds=2, holds_broken=1))
    assert (under["agreement"]["share"], under["agreement"]["reading"]) == (0.85, "disagrees")
    assert under["agreement"]["missed"] == ["broken_holds0", "broken_holds1"]


def test_under_fifteen_covered_rules_agreement_is_inconclusive():
    assert cl.report(*_study(broken_broken=14, broken_dead=3))["agreement"] == {
        "covered": 14,
        "reading": "inconclusive",
    }
    assert cl.report(*_study(broken_broken=15))["agreement"]["reading"] == "agrees"


def test_the_readings_are_withheld_until_every_listed_rule_has_a_row():
    listed, rows, known = _study(broken_broken=20)
    del rows["broken_broken0"]
    result = cl.report(listed, rows, known)
    assert (result["listed"], result["rows"], result["complete"]) == (20, 19, False)
    assert result["coverage"] == result["agreement"] == {"reading": "withheld"}
    assert result["verdicts"] == {"broken": 19}, "the counts are still printed"


def test_the_report_lists_every_rule_with_its_label_verdict_and_violations():
    listed, rows, known = _study(broken_broken=1, mapping_holds=1, holds_inexpressible=1)
    result = cl.report(listed, rows, known)
    assert result["verdicts"] == {"broken": 1, "holds": 1, "inexpressible": 1}
    assert result["shapes"] == {"other": 1}
    assert result["rules"] == [
        {
            "id": "broken_broken0",
            "repo": "own/name",
            "label": "CONFIRMED_BROKEN",
            "verdict": "broken",
            "shape": None,
            "agrees": True,
            "by_use_only": False,
            "violations": [{"source": "a", "target": "b", "lines": [3]}],
        },
        {
            "id": "mapping_holds0",
            "repo": "own/name",
            "label": "FALSE_MAPPING",
            "verdict": "holds",
            "shape": None,
            "agrees": None,
            "by_use_only": False,
            "violations": [],
        },
        {
            "id": "holds_inexpressible0",
            "repo": "own/name",
            "label": "HOLDS",
            "verdict": "inexpressible",
            "shape": "other",
            "agrees": None,
            "by_use_only": False,
            "violations": [],
        },
    ]


def _found(*lines: int) -> dict:
    return {"source": "a", "target": "b", "lines": list(lines)}


@pytest.mark.parametrize(
    ("violations", "expected"),
    [
        ([_found(), _found()], ["broken_broken0"]),
        ([_found(), _found(7)], []),
        ([_found(7)], []),
    ],
)
def test_a_rule_broken_only_by_violations_with_no_line_is_named(violations, expected):
    """A violation with no line is a dotted use (`pkg.sub.f()` under `import
    pkg.other`), which a linter of import statements does not report. One import
    statement among the violations is enough for the rule not to be named."""
    listed, rows, known = _study(broken_broken=1, holds_holds=1)
    rows["broken_broken0"]["scan"]["violations"] = violations
    result = cl.report(listed, rows, known)
    assert result["broken_by_use_only"] == expected
    assert [line["by_use_only"] for line in result["rules"]] == [bool(expected), False]


def test_a_pilot_rule_has_no_label_and_so_no_agreement():
    listed, rows, _ = _study(broken_broken=2)
    result = cl.report(listed, rows, {})
    assert [(line["label"], line["agrees"]) for line in result["rules"]] == [(None, None)] * 2
    assert result["coverage"]["judged"] == 0
    assert result["coverage"]["reading"] == "falls_short"


# --- stages --------------------------------------------------------------------------


@pytest.fixture
def staged(tmp_path: Path, monkeypatch) -> dict:
    """The stages on two listed rules a group, with `measure` standing in."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "state")
    listed = {
        "reviewed": [{"id": "R3-001", "repo": "own/name"}, {"id": "R4-001", "repo": "own/name"}],
        "pilot": [{"id": "P-1", "repo": "own/pilot"}],
    }
    monkeypatch.setattr(cl, "rules", lambda: listed)
    monkeypatch.setattr(cl, "archy_identity", lambda: IDENTITY)
    monkeypatch.setattr(cl, "measure", lambda rule, identity: {**_row("broken"), "archy": identity})
    return listed


@pytest.mark.parametrize(("group", "ids"), [("reviewed", ["R3-001", "R4-001"]), ("pilot", ["P-1"])])
def test_the_run_stage_measures_the_rules_of_its_group(staged, group, ids):
    cl._run_stage(group)
    assert [cl._ledger().get(name)["archy"] for name in ids] == [IDENTITY] * len(ids)
    others = {rule["id"] for rules in staged.values() for rule in rules} - set(ids)
    assert all(cl._ledger().get(name) is None for name in others)


def test_the_run_stage_refuses_an_archy_that_is_not_a_clean_commit_on_main(staged, monkeypatch):
    monkeypatch.setattr(cl, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    with pytest.raises(SystemExit, match="clean checkout"):
        cl._run_stage("reviewed")


def test_the_report_stage_reads_the_labels_for_the_reviewed_rules_only(staged, monkeypatch, capsys):
    monkeypatch.setattr(cl, "package", lambda: "the package")
    asked = []
    monkeypatch.setattr(
        cl, "labels", lambda where: asked.append(where) or {"R3-001": "CONFIRMED_BROKEN"}
    )
    cl._run_stage("reviewed")
    cl._run_stage("pilot")
    capsys.readouterr()

    cl._report_stage("reviewed")
    reviewed = json.loads(capsys.readouterr().out)
    assert [(line["id"], line["label"]) for line in reviewed["rules"]] == [
        ("R3-001", "CONFIRMED_BROKEN"),
        ("R4-001", None),
    ]
    assert asked == ["the package"]

    cl._report_stage("pilot")
    pilot = json.loads(capsys.readouterr().out)
    assert [(line["id"], line["label"]) for line in pilot["rules"]] == [("P-1", None)]
    assert asked == ["the package"], "a pilot report never opens the labels"


def test_the_rules_stage_writes_both_groups_and_the_pin(package, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cl, "package", lambda: package)
    monkeypatch.setattr(cl, "RULES", tmp_path / "rules.json")
    cl._rules_stage("reviewed")
    written = json.loads((tmp_path / "rules.json").read_text())
    assert written["package"] == cl.PACKAGE_PIN
    assert [rule["id"] for rule in written["reviewed"]] == ["R3-001", "R3-002", "R3-003", "R4-001"]
    assert [rule["id"] for rule in written["pilot"]] == ["P-py/three#3"]
    assert "4 reviewed and 1 pilot rules written" in capsys.readouterr().out


@pytest.mark.parametrize("stage", ["rules", "run", "report"])
def test_main_runs_the_stage_it_is_given_with_its_group(monkeypatch, stage):
    ran = []
    for name in ("rules", "run", "report"):
        monkeypatch.setattr(
            cl, f"_{name}_stage", lambda group, name=name: ran.append((name, group))
        )
    monkeypatch.setattr(sys, "argv", ["check_labels.py", stage, "--group", "pilot"])
    cl.main()
    assert ran == [(stage, "pilot")]


# --- the committed rule list ---------------------------------------------------------


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(cl.RULES.read_text())


def _repos(listed: list[dict]) -> set[str]:
    return {rule["repo"] for rule in listed}


def test_the_committed_list_has_the_reviewed_rules_the_pre_registration_counts(committed):
    """29 reviewed rules of 20 repositories: 20 on the broken sheet, 9 on the held."""
    reviewed = committed["reviewed"]
    assert committed["package"] == cl.PACKAGE_PIN
    assert Counter(rule["sheet"] for rule in reviewed) == {"R3": 20, "R4": 9}
    assert len(_repos(reviewed)) == 20
    assert {len(rule["commit"]) for rule in reviewed} == {40}
    assert len({rule["id"] for rule in reviewed}) == 29


def test_the_committed_pilot_rules_are_in_repositories_with_no_reviewed_rule(committed):
    """6 pilot rules of 3 repositories, none of which has a reviewed rule."""
    pilot = committed["pilot"]
    assert (len({rule["id"] for rule in pilot}), len(_repos(pilot))) == (6, 3)
    assert _repos(pilot).isdisjoint(_repos(committed["reviewed"]))
    assert {len(rule["commit"]) for rule in pilot} == {40}


def test_the_committed_list_carries_no_label(committed):
    text = json.dumps(committed)
    assert not any(word in text for word in (*cl.BROKEN, *cl.HOLDS, "FALSE_MAPPING", "final_label"))
