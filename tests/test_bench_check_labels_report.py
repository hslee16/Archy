"""The `archy check` against human labels study (#1265): the readings its report
makes from the rows, the stages, and the files it commits."""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from pathlib import Path

import pytest

from tests.affected_recall_helpers import IDENTITY

cl = importlib.import_module("check_labels")


# --- readings ------------------------------------------------------------------------

SCANS = {
    "broken": {"status": "ok", "violations": [{"source": "a", "target": "b", "lines": [3]}]},
    "holds": {"status": "ok", "violations": []},
    "dead": {"status": "ok", "violations": []},
    "unmeasured": {"status": "refused", "reason": "Error: x"},
}


def _row(said: str) -> dict:
    """A ledger row whose verdict is `said`."""
    row = {"archy": IDENTITY, "translation": "0" * 12}
    if said == "inexpressible":
        return {**row, "translated": False, "shape": "other"}
    fired = "dead" if said == "dead" else "fired"
    return {**row, "translated": True, "scan": dict(SCANS[said]), "canary": fired}


@pytest.mark.parametrize("said", cl.VERDICTS)
def test_each_verdict_is_read_from_its_row(said):
    assert cl.verdict(_row(said)) == said


def test_a_scan_that_gave_no_verdict_is_unmeasured_whatever_its_canary_did():
    row = {**_row("unmeasured"), "canary": "dead"}
    assert cl.verdict(row) == "unmeasured"


def test_a_canary_that_gave_no_verdict_leaves_the_rule_unmeasured_and_not_dead():
    for said in ("holds", "broken"):
        row = {**_row(said), "canary": "unmeasured", "canary_reason": "refused: Error: x"}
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


NAMES = {
    "broken": "CONFIRMED_BROKEN",
    "missed": "MISSED_VIOLATION",
    "holds": "HOLDS",
    "mapping": "FALSE_MAPPING",
}


def _study(**counts: int) -> tuple[list[dict], dict[str, dict], dict[str, str]]:
    """Rules, rows and labels from counts named `<label>_<verdict>`, where the label
    is `broken`, `missed`, `holds` or `mapping`. Each kind of rule is in a repository of its
    own."""
    listed, rows, known = [], {}, {}
    for name, count in counts.items():
        label, said = name.split("_", 1)
        for number in range(count):
            rule = {"id": f"{name}{number}", "repo": f"own/{name}"}
            listed.append(rule)
            rows[rule["id"]] = _row(said)
            known[rule["id"]] = NAMES[label]
    return listed, rows, known


def test_coverage_counts_the_rules_with_a_verdict_among_those_whose_label_speaks():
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
    assert at["coverage"] == {
        "judged": 24,
        "covered": 18,
        "share": 0.75,
        "not_covered": {"dead": 1, "inexpressible": 4, "unmeasured": 1},
        "reading": "covers",
    }
    under = cl.report(*_study(broken_broken=12, holds_holds=5, broken_inexpressible=7))
    assert (under["coverage"]["covered"], under["coverage"]["share"]) == (17, 0.7083)
    assert under["coverage"]["reading"] == "falls_short"


def test_agreement_is_read_on_the_covered_rules_and_names_each_disagreement():
    """20 covered, 18 of them agreeing: 0.9, at the bar. One broken rule read as held
    is a miss, and one held rule read as broken is a false alarm. Of the 13 labelled
    broken (2 of them as a violation the checker missed) 12 agree, and of the 7
    labelled held 6. Saying "broken" of all 20 would score 13 of 20."""
    at = cl.report(
        *_study(broken_broken=10, missed_broken=2, holds_holds=6, broken_holds=1, holds_broken=1)
    )
    assert at["agreement"] == {
        "covered": 20,
        "agreed": 18,
        "share": 0.9,
        "reading": "agrees",
        "always_broken": 0.65,
        "labelled_broken": {"covered": 13, "agreed": 12},
        "labelled_held": {"covered": 7, "agreed": 6},
        "missed": ["broken_holds0"],
        "false_alarms": ["holds_broken0"],
    }
    under = cl.report(*_study(broken_broken=12, holds_holds=5, broken_holds=2, holds_broken=1))
    assert (under["agreement"]["share"], under["agreement"]["reading"]) == (0.85, "disagrees")
    assert under["agreement"]["missed"] == ["broken_holds0", "broken_holds1"]


def test_sixteen_of_eighteen_is_under_the_agreement_bar():
    """18 of 24 covered, 16 agreeing: 0.8889, which is not 0.90."""
    near = cl.report(*_study(broken_broken=11, holds_holds=5, broken_holds=2, broken_dead=6))
    assert near["coverage"]["reading"] == "covers"
    assert (near["agreement"]["share"], near["agreement"]["reading"]) == (0.8889, "disagrees")


def test_agreement_is_not_read_with_fewer_than_four_held_rules_covered():
    """17 broken and 3 held covered, all agreeing, of 24: coverage passes at 20, and
    saying "broken" of every rule would score 17 of 20. So nothing is read. With a
    fourth held rule covered it is."""
    few = cl.report(*_study(broken_broken=17, holds_holds=3, holds_dead=4))
    assert few["coverage"]["reading"] == "covers"
    assert few["agreement"] == {"covered": 20, "reading": "not_read", "why": "held_rules"}
    four = cl.report(*_study(broken_broken=17, holds_holds=4, holds_dead=3))
    assert (four["agreement"]["reading"], four["agreement"]["always_broken"]) == ("agrees", 0.8095)


def test_agreement_is_not_read_when_coverage_falls_short():
    """17 of 24 covered, every one agreeing: no figure, because it would be about
    the rules archy happened to be able to state. At 18 of 24 it is read."""
    short = cl.report(*_study(broken_broken=17, broken_dead=7))
    assert short["coverage"]["reading"] == "falls_short"
    assert short["agreement"] == {"covered": 17, "reading": "not_read", "why": "coverage"}
    enough = cl.report(*_study(broken_broken=14, holds_holds=4, broken_dead=6))
    assert (enough["agreement"]["reading"], enough["agreement"]["share"]) == ("agrees", 1.0)


def test_the_judged_rules_are_counted_by_repository():
    """Two kinds of rule, so two repositories; the FALSE_MAPPING rules are in none."""
    result = cl.report(*_study(broken_broken=3, holds_broken=2, holds_dead=1, mapping_holds=4))
    assert result["by_repo"] == {
        "own/broken_broken": {"judged": 3, "covered": 3, "agreed": 3},
        "own/holds_broken": {"judged": 2, "covered": 2, "agreed": 0},
        "own/holds_dead": {"judged": 1, "covered": 0, "agreed": 0},
    }


def test_until_every_listed_rule_has_a_row_only_the_counts_are_given():
    """No reading, and no rule beside its label: a partial report cannot show the
    one who freezes the translations how archy is doing."""
    listed, rows, known = _study(broken_broken=20)
    del rows["broken_broken0"]
    result = cl.report(listed, rows, known)
    assert (result["listed"], result["rows"], result["complete"]) == (20, 19, False)
    assert result["reading"] == "withheld"
    assert result["verdicts"] == {"broken": 19}, "the counts are still printed"
    assert not {"rules", "coverage", "agreement", "by_repo", "suspect"} & set(result)


def test_the_report_says_which_package_archy_and_translations_it_was_made_from():
    listed, rows, known = _study(broken_broken=3)
    other = {**IDENTITY, "commit": "another"}
    rows["broken_broken1"] = {**rows["broken_broken1"], "archy": other, "translation": "f" * 12}
    result = cl.report(listed, rows, known)
    assert result["package"] == cl.PACKAGE_PIN
    assert result["archy"] == [IDENTITY, other], "each archy once, though two rows share one"
    assert (result["complete"], result["reading"]) == (True, "withheld")
    assert "rules" not in result, "rows of two archys are not read as one result"
    assert result["translations"] == {
        "broken_broken0": "0" * 12,
        "broken_broken1": "f" * 12,
        "broken_broken2": "0" * 12,
    }


def _lines(result: dict) -> dict[str, dict]:
    return {line["id"]: line for line in result["rules"]}


def test_the_report_lists_every_rule_with_its_label_verdict_and_violations():
    listed, rows, known = _study(broken_broken=1, mapping_holds=1, holds_inexpressible=1)
    result = cl.report(listed, rows, known)
    assert result["verdicts"] == {"broken": 1, "holds": 1, "inexpressible": 1}
    assert result["shapes"] == {"other": 1}
    assert _lines(result)["broken_broken0"] == {
        "id": "broken_broken0",
        "repo": "own/broken_broken",
        "label": "CONFIRMED_BROKEN",
        "verdict": "broken",
        "shape": None,
        "agrees": True,
        "by_use_only": False,
        "suspect": False,
        "violations": [{"source": "a", "target": "b", "lines": [3]}],
    }
    quiet = _lines(result)["holds_inexpressible0"]
    assert (quiet["label"], quiet["verdict"], quiet["shape"]) == ("HOLDS", "inexpressible", "other")
    assert (quiet["agrees"], quiet["violations"]) == (None, [])
    assert _lines(result)["mapping_holds0"]["agrees"] is None


def test_a_rule_that_is_dead_or_unmeasured_shows_no_violations():
    """Its scan may list some, and they are not a verdict."""
    listed, rows, known = _study(broken_dead=1)
    rows["broken_dead0"]["scan"] = dict(SCANS["broken"])
    assert _lines(cl.report(listed, rows, known))["broken_dead0"]["violations"] == []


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


@pytest.mark.parametrize("found", [{"empty_layers": ["harbour"]}, {"unparsed_files": 2}])
def test_a_verdict_from_a_scan_with_an_empty_layer_or_an_unparsed_file_is_suspect(found):
    listed, rows, known = _study(holds_holds=2)
    rows["holds_holds1"]["scan"] |= {"empty_layers": [], "unparsed_files": 0} | found
    assert cl.report(listed, rows, known)["suspect"] == ["holds_holds1"]


def test_a_rule_the_reviewers_ruled_out_that_archy_calls_broken_is_named():
    """FALSE_MAPPING: the reviewers found the flagged imports were no break. archy
    flagging the rule is listed, and counts in no figure."""
    result = cl.report(
        *_study(mapping_broken=2, mapping_holds=1, mapping_dead=1, mapping_inexpressible=1)
    )
    assert result["ruled_out_and_broken"] == ["mapping_broken0", "mapping_broken1"]
    result = cl.report(*_study(mapping_broken=2, mapping_holds=1, broken_broken=1))
    assert result["agreement"]["covered"] == 1


def test_a_pilot_rule_has_no_label_and_so_no_agreement():
    listed, rows, _ = _study(broken_broken=2)
    result = cl.report(listed, rows, {})
    assert [(line["label"], line["agrees"]) for line in result["rules"]] == [(None, None)] * 2
    assert result["coverage"]["judged"] == 0
    assert result["coverage"]["reading"] == "falls_short"


def test_the_translator_is_told_whether_each_canary_fired_and_nothing_of_the_project():
    """Five rules with a row and one without. The broken rule and the held rule are
    told the same word."""
    listed, rows, _ = _study(broken_broken=1, holds_holds=1, holds_dead=1, holds_unmeasured=1)
    listed += [{"id": "none"}, {"id": "stuck"}, {"id": "gone"}, {"id": "pending"}]
    rows["none"] = _row("inexpressible")
    rows["stuck"] = {**_row("holds"), "canary": "unmeasured", "canary_reason": "timed_out: slow"}
    lost = {"status": "unavailable", "reason": "own/name at abc was not fetched"}
    rows["gone"] = {**_row("holds"), "scan": lost, "canary": "unmeasured"}
    assert cl.told(listed, rows) == [
        "broken_broken0 fired",
        "holds_holds0 fired",
        "holds_dead0 dead",
        "holds_unmeasured0 unmeasured refused: Error: x",
        "none inexpressible",
        "stuck unmeasured timed_out: slow",
        "gone unmeasured unavailable: own/name at abc was not fetched",
    ]


# --- stages --------------------------------------------------------------------------


NONE = {"status": "inexpressible", "shape": "other"}


class Staged:
    """What the stand-in `measure` was asked, and the translations as they stand."""

    def __init__(self) -> None:
        self.measured: list[tuple[str, bool]] = []
        self.translations = dict.fromkeys(["R-1", "R-2", "P-1"], NONE)

    def measure(self, rule: dict, identity: dict, *, give_up: bool) -> dict:
        self.measured.append((rule["id"], give_up))
        return {**_row("broken"), "archy": identity, "translation": cl.digest(self.said(rule))}

    def said(self, rule: dict) -> dict:
        return self.translations[rule["id"]]


@pytest.fixture
def staged(tmp_path: Path, monkeypatch) -> Staged:
    """The stages on two listed rules a group, with `measure` standing in and every
    rule translated the same way."""
    monkeypatch.setattr(cl, "STATE", tmp_path / "state")
    listed = {
        "reviewed": [{"id": "R-1", "repo": "own/name"}, {"id": "R-2", "repo": "own/name"}],
        "pilot": [{"id": "P-1", "repo": "own/pilot"}],
    }
    said = Staged()
    monkeypatch.setattr(cl, "rules", lambda: listed)
    monkeypatch.setattr(cl, "translations", lambda: said.translations)
    monkeypatch.setattr(cl, "archy_identity", lambda: IDENTITY)
    monkeypatch.setattr(cl, "measure", said.measure)
    return said


def _args(
    group: str = "reviewed", *, give_up: bool = False, draft: str | None = None
) -> argparse.Namespace:
    return argparse.Namespace(group=group, give_up_on_fetch=give_up, draft=draft)


@pytest.mark.parametrize(("group", "ids"), [("reviewed", ["R-1", "R-2"]), ("pilot", ["P-1"])])
def test_the_run_stage_measures_the_rules_of_its_group(staged, group, ids):
    cl._run_stage(_args(group))
    assert staged.measured == [(name, False) for name in ids]
    rows = cl._rows([{"id": name} for name in ("R-1", "R-2", "P-1")])
    assert sorted(rows) == sorted(ids)
    cl._run_stage(_args(group))
    assert len(staged.measured) == len(ids), "a rule with a row is not measured again"


def test_a_rule_whose_translation_changed_is_measured_again_and_its_old_row_is_not_read(staged):
    cl._run_stage(_args())
    staged.translations = {**staged.translations, "R-2": {**NONE, "shape": "imported_name"}}
    assert sorted(cl._rows([{"id": "R-1"}, {"id": "R-2"}])) == ["R-1"]
    cl._run_stage(_args())
    assert [name for name, _ in staged.measured] == ["R-1", "R-2", "R-2"]


def test_the_run_stage_passes_on_whether_to_give_up_on_a_fetch(staged):
    cl._run_stage(_args(give_up=True))
    assert staged.measured == [("R-1", True), ("R-2", True)]


def test_the_run_stage_refuses_an_archy_that_is_not_a_clean_commit_on_main(staged, monkeypatch):
    monkeypatch.setattr(cl, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    with pytest.raises(SystemExit, match="clean checkout"):
        cl._run_stage(_args())


def test_the_canary_stage_prints_what_the_translator_is_told(staged, capsys):
    cl._run_stage(_args())
    capsys.readouterr()
    cl._canary_stage(_args())
    assert capsys.readouterr().out == "R-1 fired\nR-2 fired\n"
    cl._canary_stage(_args("pilot"))
    assert capsys.readouterr().out == "\n", "the pilot's rule has no row yet"


@pytest.fixture
def drafted(staged, tmp_path: Path, monkeypatch) -> Staged:
    """The stages with a draft file: `translations()` reads whatever file the
    harness now points at, and the stand-in `measure` is an archy that is dirty."""
    monkeypatch.setattr(cl, "TRANSLATIONS", tmp_path / "committed.json")
    cl.TRANSLATIONS.write_text(json.dumps(staged.translations))
    monkeypatch.setattr(cl, "translations", lambda: json.loads(cl.TRANSLATIONS.read_text()))
    monkeypatch.setattr(staged, "said", lambda rule: cl.translations()[rule["id"]])
    monkeypatch.setattr(cl, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    return staged


def _draft(tmp_path: Path, **shapes: str) -> str:
    """A draft file that gives each named rule a shape of its own."""
    said = {name: {**NONE, "shape": shape} for name, shape in shapes.items()}
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(dict.fromkeys(["R-1", "R-2", "P-1"], NONE) | said))
    return str(path)


def test_a_draft_runs_from_any_checkout_into_a_ledger_of_its_own(drafted, tmp_path, capsys):
    """The draft is read from its file, an archy that is not clean is accepted, the
    result ledger gets no row, and a draft row keeps only what the translator is
    told: no scan, so nothing `archy check` found in the project."""
    cl._run_stage(_args(draft=_draft(tmp_path, **{"R-2": "imported_name"})))
    assert [name for name, _ in drafted.measured] == ["R-1", "R-2"]
    listed = [{"id": "R-1"}, {"id": "R-2"}]
    assert cl._rows(listed) == {}, "nothing in the result ledger"
    rows = cl._rows(listed, drafting=True)
    assert rows["R-2"]["translation"] == cl.digest({**NONE, "shape": "imported_name"})
    assert set(rows["R-1"]) - {"key", "status"} == {"archy", "translation", "told"}
    capsys.readouterr()
    cl._canary_stage(_args(draft=str(cl.TRANSLATIONS)))
    assert capsys.readouterr().out == "R-1 fired\nR-2 fired\n"


def test_a_second_draft_runs_though_archy_changed_since_the_first(drafted, tmp_path, monkeypatch):
    """A draft row is tied to no archy, so a pull between the two draft runs does
    not stop the second, and the history of drafts need not be deleted for it."""
    cl._run_stage(_args(draft=_draft(tmp_path)))
    monkeypatch.setattr(cl, "archy_identity", lambda: {**IDENTITY, "commit": "later"})
    cl._run_stage(_args(draft=_draft(tmp_path, **{"R-2": "imported_name"})))
    assert [name for name, _ in drafted.measured] == ["R-1", "R-2", "R-2"]
    assert cl._rows([{"id": "R-2"}], drafting=True)["R-2"]["archy"] == cl.DRAFT


@pytest.mark.parametrize("stage", ["_run_stage", "_canary_stage"])
def test_a_draft_with_no_translation_of_a_listed_rule_is_refused_by_name(drafted, tmp_path, stage):
    path = tmp_path / "short.json"
    path.write_text(json.dumps({"R-1": NONE}))
    with pytest.raises(SystemExit, match=r"short\.json has no translation of R-2$"):
        getattr(cl, stage)(_args(draft=str(path)))
    assert drafted.measured == []


def test_a_report_before_the_translations_are_committed_is_incomplete(drafted, capsys):
    """The committed file has the pilot's translations only: no row is read for a
    reviewed rule, and nothing fails."""
    cl.TRANSLATIONS.write_text(json.dumps({"P-1": NONE}))
    assert cl._rows(cl.rules()["reviewed"]) == {}
    result = cl.report(cl.rules()["reviewed"], cl._rows(cl.rules()["reviewed"]), {})
    assert (result["complete"], result["reading"]) == (False, "withheld")


def test_the_two_ledgers_are_the_files_the_brief_names(staged):
    assert cl._ledger().path == cl.STATE / "ledger.jsonl"
    assert cl._ledger(drafting=True).path == cl.STATE / "drafts.jsonl"


def test_the_committed_translations_still_need_a_clean_archy_after_a_draft_ran(
    drafted, tmp_path, monkeypatch
):
    cl._run_stage(_args(draft=_draft(tmp_path)))
    monkeypatch.setattr(cl, "TRANSLATIONS", tmp_path / "committed.json")
    with pytest.raises(SystemExit, match="clean checkout"):
        cl._run_stage(_args())


def _draft_row(key: str, said: str, status: str = "ok") -> dict:
    return {"key": key, "status": status, "told": said}


def test_a_rule_whose_draft_changed_is_listed_with_what_was_told_each_time():
    """R-1 was dead, then fired: listed, in that order, and a second row of its first
    draft does not change what was told of it. R-0 changed too, and comes first by
    id though it ran last. R-2 ran twice under one draft and R-3 is not in this
    group: neither is listed."""
    drafts = [
        _draft_row("R-1@aaa", "dead"),
        _draft_row("R-2@bbb", "fired"),
        _draft_row("R-1@ccc", "fired"),
        _draft_row("R-1@aaa", "fired"),
        _draft_row("R-2@bbb", "fired"),
        _draft_row("R-3@ddd", "dead"),
        _draft_row("R-3@eee", "fired"),
        _draft_row("R-0@fff", "unmeasured refused: x"),
        _draft_row("R-0@ggg", "dead"),
    ]
    found = cl.revised([{"id": "R-0"}, {"id": "R-1"}, {"id": "R-2"}], drafts)
    assert list(found.items()) == [
        ("R-0", ["unmeasured refused: x", "dead"]),
        ("R-1", ["dead", "fired"]),
    ]


def _key(name: str, shape: str = "other") -> str:
    return f"{name}@{cl.digest({**NONE, 'shape': shape})}"


def test_a_committed_translation_that_is_not_the_last_draft_is_named(staged):
    """Committed: every rule with the shape `other`. R-1's last draft is that one;
    R-2's last draft was another, though an earlier one matches; P-1 had no draft
    at all; and X-9 is not listed. In the result ledger R-1 has rows under two
    translations, and R-2 two rows under one."""
    listed = [{"id": "R-1"}, {"id": "R-2"}, {"id": "P-1"}]
    drafts = [
        _draft_row(_key("R-1", "imported_name"), "dead"),
        _draft_row(_key("R-1"), "fired"),
        _draft_row(_key("R-2"), "fired"),
        _draft_row(_key("R-2", "imported_name"), "fired"),
        _draft_row(_key("X-9", "imported_name"), "fired"),
    ]
    results = [
        _draft_row(_key("R-1"), ""),
        _draft_row(_key("R-2"), ""),
        _draft_row(_key("R-1", "imported_name"), ""),
        _draft_row(_key("R-2"), ""),
        _draft_row(_key("X-9"), ""),
        _draft_row(_key("X-9", "imported_name"), ""),
    ]
    assert cl.frozen(listed, drafts, results) == {
        "not_the_last_draft": ["P-1", "R-2"],
        "measured_under_two": ["R-1"],
    }
    assert cl.frozen(listed[:1], drafts[:2], results[:2]) == {
        "not_the_last_draft": [],
        "measured_under_two": [],
    }


def test_a_listed_rule_with_no_committed_translation_is_not_named_as_departing(staged):
    """Before the freeze the reviewed rules have drafts and nothing committed."""
    staged.translations = {"P-1": NONE}
    found = cl.frozen([{"id": "R-1"}], [_draft_row(_key("R-1"), "fired")], [])
    assert found["not_the_last_draft"] == []


def test_the_report_stage_says_where_the_committed_file_departs(
    drafted, tmp_path, monkeypatch, capsys
):
    """P-1 was drafted with another shape than the one committed, and then with the
    committed one. The report is a process of its own, so it reads the committed
    file again each time."""
    committed = cl.TRANSLATIONS

    def departs() -> list[str]:
        monkeypatch.setattr(cl, "TRANSLATIONS", committed)
        capsys.readouterr()
        cl._report_stage(_args("pilot"))
        return json.loads(capsys.readouterr().out)["frozen"]["not_the_last_draft"]

    cl._run_stage(_args("pilot", draft=_draft(tmp_path, **{"P-1": "imported_name"})))
    assert departs() == ["P-1"]
    cl._run_stage(_args("pilot", draft=_draft(tmp_path)))
    assert departs() == []


def test_the_report_stage_reads_the_result_ledger_for_rules_measured_twice(staged, capsys):
    cl._run_stage(_args("pilot"))
    staged.translations = {**staged.translations, "P-1": {**NONE, "shape": "imported_name"}}
    cl._run_stage(_args("pilot"))
    capsys.readouterr()
    cl._report_stage(_args("pilot"))
    assert json.loads(capsys.readouterr().out)["frozen"]["measured_under_two"] == ["P-1"]


def test_the_report_stage_lists_the_revised_drafts(drafted, tmp_path, monkeypatch, capsys):
    """Draft rows are read in the order written, and a row that ended in an error
    is not a draft that ran."""
    cl._run_stage(_args("pilot", draft=_draft(tmp_path)))
    cl._run_stage(_args("pilot", draft=_draft(tmp_path, **{"P-1": "imported_name"})))
    ledger = cl._ledger(drafting=True).path
    ledger.write_text(
        ledger.read_text() + json.dumps(_draft_row("P-1@zzz", "dead", "error")) + "\n\n"
    )
    capsys.readouterr()
    cl._report_stage(_args("pilot"))
    assert json.loads(capsys.readouterr().out)["revised"] == {"P-1": ["fired", "fired"]}


def test_a_report_with_no_draft_ledger_lists_no_revision(staged, capsys):
    cl._report_stage(_args("pilot"))
    assert json.loads(capsys.readouterr().out)["revised"] == {}


@pytest.mark.parametrize(
    ("listed_by_package", "known"),
    [
        ([{"id": "R-1", "repo": "own/name"}], {"R-1": "HOLDS", "R-2": "HOLDS"}),
        (None, {"R-1": "HOLDS"}),
    ],
)
def test_the_report_stage_refuses_a_list_that_is_not_the_packages_or_lacks_a_label(
    staged, monkeypatch, listed_by_package, known
):
    """Either would change what the shares are out of: 24 in the pre-registration."""
    monkeypatch.setattr(cl, "package", lambda: "the package")
    listed = cl.rules()["reviewed"] if listed_by_package is None else listed_by_package
    monkeypatch.setattr(cl, "build_rules", lambda where: listed)
    monkeypatch.setattr(cl, "labels", lambda where: known)
    with pytest.raises(SystemExit, match="not the package's"):
        cl._report_stage(_args())


def test_the_report_stage_reads_the_labels_for_the_reviewed_rules_only(staged, monkeypatch, capsys):
    monkeypatch.setattr(cl, "package", lambda: "the package")
    monkeypatch.setattr(cl, "build_rules", lambda where: cl.rules()["reviewed"])
    asked = []
    known = {"R-1": "HOLDS", "R-2": "FALSE_MAPPING"}
    monkeypatch.setattr(cl, "labels", lambda where: asked.append(where) or known)
    cl._run_stage(_args())
    cl._run_stage(_args("pilot"))
    capsys.readouterr()

    cl._report_stage(_args())
    reviewed = json.loads(capsys.readouterr().out)
    assert [(line["id"], line["label"]) for line in reviewed["rules"]] == [
        ("R-1", "HOLDS"),
        ("R-2", "FALSE_MAPPING"),
    ]
    assert asked == ["the package"]

    cl._report_stage(_args("pilot"))
    pilot = json.loads(capsys.readouterr().out)
    assert [(line["id"], line["label"]) for line in pilot["rules"]] == [("P-1", None)]
    assert asked == ["the package"], "a pilot report never opens the labels"


@pytest.mark.parametrize("stage", ["rules", "run", "canary", "report"])
def test_main_runs_the_stage_it_is_given_with_its_group(monkeypatch, stage):
    ran = []
    stages = {name: lambda args, name=name: ran.append((name, args.group)) for name in cl.STAGES}
    monkeypatch.setattr(cl, "STAGES", stages)
    monkeypatch.setattr(sys, "argv", ["check_labels.py", stage, "--group", "pilot"])
    cl.main()
    assert ran == [(stage, "pilot")]


@pytest.mark.parametrize(
    ("stage", "taken"), [("run", True), ("canary", True), ("report", False), ("rules", False)]
)
def test_main_takes_a_draft_only_where_one_is_tried(monkeypatch, capsys, stage, taken):
    seen = []
    monkeypatch.setattr(cl, "STAGES", dict.fromkeys(cl.STAGES, seen.append))
    monkeypatch.setattr(sys, "argv", ["check_labels.py", stage, "--draft", "d.json"])
    if taken:
        cl.main()
        assert [args.draft for args in seen] == ["d.json"]
    else:
        with pytest.raises(SystemExit):
            cl.main()
        assert seen == []
        assert "--draft goes with" in capsys.readouterr().err


def test_main_reads_the_reviewed_rules_and_retries_a_fetch_unless_told_otherwise(monkeypatch):
    seen = []
    monkeypatch.setattr(cl, "STAGES", {**cl.STAGES, "run": seen.append})
    monkeypatch.setattr(sys, "argv", ["check_labels.py", "run"])
    cl.main()
    monkeypatch.setattr(sys, "argv", ["check_labels.py", "run", "--give-up-on-fetch"])
    cl.main()
    assert [(args.group, args.give_up_on_fetch, args.draft) for args in seen] == [
        ("reviewed", False, None),
        ("reviewed", True, None),
    ]


# --- the committed files -------------------------------------------------------------


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(cl.RULES.read_text())


def _repos(listed: list[dict]) -> set[str]:
    return {rule["repo"] for rule in listed}


def test_the_committed_list_has_the_reviewed_rules_the_pre_registration_counts(committed):
    """29 reviewed rules of 20 repositories."""
    reviewed = committed["reviewed"]
    assert committed["package"] == cl.PACKAGE_PIN
    assert (len(reviewed), len(_repos(reviewed))) == (29, 20)
    assert {len(rule["commit"]) for rule in reviewed} == {40}
    assert len({rule["id"] for rule in reviewed}) == 29


def test_the_committed_pilot_rules_are_in_repositories_with_no_reviewed_rule(committed):
    """6 pilot rules of 3 repositories, none of which has a reviewed rule."""
    pilot = committed["pilot"]
    assert (len({rule["id"] for rule in pilot}), len(_repos(pilot))) == (6, 3)
    assert _repos(pilot).isdisjoint(_repos(committed["reviewed"]))
    assert {len(rule["commit"]) for rule in pilot} == {40}


def test_the_committed_list_carries_no_label_and_nothing_that_stands_for_one(committed):
    """No label word, no sheet, and ids that are hashes in their own order."""
    text = json.dumps(committed)
    assert not any(word in text for word in (*cl.BROKEN, *cl.HOLDS, "FALSE_MAPPING", "final_label"))
    keys = {"id", "repo", "commit", "context_file", "rule_text", "part"}
    listed = committed["reviewed"] + committed["pilot"]
    assert all(set(rule) == keys for rule in listed)
    assert all(re.fullmatch(r"[RP]-[0-9a-f]{8}", rule["id"]) for rule in listed)
    ids = [rule["id"] for rule in committed["reviewed"]]
    assert ids == sorted(ids)


def test_the_committed_translations_cover_the_pilot_and_each_is_one_the_harness_accepts(committed):
    """Every pilot rule has one, and none is of a rule that is not listed. The
    reviewed rules get theirs when the translations are frozen."""
    translations = json.loads(cl.TRANSLATIONS.read_text())
    listed = {rule["id"] for group in ("reviewed", "pilot") for rule in committed[group]}
    assert {rule["id"] for rule in committed["pilot"]} <= set(translations) <= listed
    assert all(cl._valid(name, said) == said for name, said in translations.items())
