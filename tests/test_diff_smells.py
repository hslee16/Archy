"""`archy diff` reports function smells gained and cleared (#872 phase 1), and fails nothing.

`wide(a, b, c, d, e)` has five parameters, so it is exactly one Excess Number of
Function Arguments finding (flagged at 5 or more) and nothing else. Every
expectation below is counted by hand from the sources written here.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import smell_diff
from archy.cli import main
from archy.diff import Snapshot, compute_diff, read_snapshot, snapshot_to_dict
from archy.graph import DEFAULT_IGNORED_DIRS
from archy.health import COMPLEX_METHOD_NOTE, Thresholds, compute_health
from archy.mcp import create_server
from archy.smell_compare import (
    DETECTOR_VERSION,
    FINDINGS_ONLY_NO_SMELLS,
    NO_SMELL_DATA,
    OTHER_DETECTOR,
    SmellDiff,
    SmellInventory,
    compare_smells,
    smells_from_raw,
)
from archy.smell_diff import collect_smells
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

ARGS = "Excess Number of Function Arguments"
# A call makes a body non-trivial, so the function can be recognised under a new name.
WORK = "return g(a)"
CONDITION = "Complex Conditional"


def wide(name: str, body: str = "return a", *, above: str = "") -> str:
    return f"{above}def {name}(a, b, c, d, e):\n    {body}\n"


def _tree(root: Path, files: dict[str, str]) -> SmellInventory:
    root.mkdir(parents=True)
    for rel, source in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(source)
    return collect_smells(root)


def _compare(tmp_path: Path, before: dict[str, str], after: dict[str, str]) -> SmellDiff:
    old = _tree(tmp_path / "before", before)
    new = _tree(tmp_path / "after", after)
    return compare_smells(old, new)


def _named(findings) -> list[tuple[str, str, str]]:
    return [(f.path, f.function, f.smell) for f in findings]


def _outcome(diff: SmellDiff) -> tuple[list, list]:
    assert diff.compared
    return _named(diff.gained), _named(diff.cleared)


def test_a_new_smell_is_gained_and_the_one_already_there_is_carried(tmp_path: Path):
    diff = _compare(
        tmp_path,
        {"m.py": wide("old")},
        {"m.py": wide("old") + wide("new", "return b")},
    )
    assert _outcome(diff) == ([("m.py", "new", ARGS)], [])


@pytest.mark.parametrize(
    "after",
    [
        pytest.param({"other.py": wide("f", WORK)}, id="moved"),
        pytest.param({"m.py": wide("renamed", WORK)}, id="renamed"),
        pytest.param({"other.py": wide("renamed", WORK)}, id="moved-and-renamed"),
        pytest.param({"m.py": "class C:\n    " + wide("f", WORK).replace("\n    ", "\n        ")},
                     id="into-a-class"),
        pytest.param({"m.py": wide("f", "return b  # edited")}, id="body-edited-in-place"),
    ],
)  # fmt: skip
def test_the_same_function_is_not_a_new_finding(tmp_path: Path, after: dict[str, str]):
    diff = _compare(tmp_path, {"m.py": wide("f", WORK)}, after)
    assert len(collect_smells(tmp_path / "after").records) == 1  # the finding is still there
    assert _outcome(diff) == ([], [])


def test_moved_and_edited_in_one_change_is_one_cleared_and_one_gained(tmp_path: Path):
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"other.py": wide("f", "return b")})
    assert _outcome(diff) == ([("other.py", "f", ARGS)], [("m.py", "f", ARGS)])


def test_a_copy_of_a_flagged_function_is_one_new_finding(tmp_path: Path):
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"m.py": wide("f") + wide("g")})
    assert _outcome(diff) == ([("m.py", "g", ARGS)], [])


def test_one_old_finding_excuses_only_one_of_two_new_copies(tmp_path: Path):
    # Both copies share the old function's name and body, so they compete for it
    # in the same pass.
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"a.py": wide("f"), "b.py": wide("f")})
    assert _outcome(diff) == ([("b.py", "f", ARGS)], [])


def test_a_new_function_taking_the_old_name_does_not_claim_the_renamed_ones_finding(
    tmp_path: Path,
):
    diff = _compare(
        tmp_path,
        {"m.py": wide("f", WORK)},
        {"m.py": wide("f", "return e") + wide("was_f", WORK)},
    )
    # `f` is the new code; `was_f` is the old body under a new name.
    assert [f.function for f in diff.gained] == ["f"]
    assert diff.cleared == ()


def test_a_moved_function_keeps_its_finding_over_an_earlier_sorting_copy(tmp_path: Path):
    # The same body now sits in `a.py` as `g` and in `z.py` as `f`. `f` is the
    # moved one; `a.py` sorting first must not make the copy look carried.
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"a.py": wide("g"), "z.py": wide("f")})
    assert _outcome(diff) == ([("a.py", "g", ARGS)], [])


def test_a_swap_of_one_smell_for_another_lists_both_and_nets_nothing(tmp_path: Path):
    condition = "def f(a, b, c):\n    if a and b and c:\n        return 1\n"
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"m.py": condition})
    assert _outcome(diff) == ([("m.py", "f", CONDITION)], [("m.py", "f", ARGS)])
    assert (
        diff.gained[0].reason == "Complex Conditional (2 boolean operators, flagged at 2 or more)"
    )
    assert diff.cleared[0].value == 5


DISABLE = f"# archy: disable={ARGS}\n"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        pytest.param(wide("f"), wide("f", above=DISABLE), (["f"], []), id="directive-added"),
        pytest.param(wide("f", above=DISABLE), wide("f"), ([], []), id="directive-removed"),
        pytest.param(wide("f", above=DISABLE), wide("f", above=DISABLE), ([], []), id="still"),
        pytest.param("", wide("f", above=DISABLE), (["f"], []), id="new-and-hidden"),
        pytest.param(wide("f", above=DISABLE), "", ([], []), id="hidden-then-deleted"),
        pytest.param(wide("f"), "", ([], ["f"]), id="deleted"),
    ],
)
def test_a_disable_comment_is_reported_as_hidden_never_as_cleared(
    tmp_path: Path, before: str, after: str, expected: tuple[list[str], list[str]]
):
    diff = _compare(tmp_path, {"m.py": before}, {"m.py": after})
    assert diff.gained == ()
    hidden, cleared = expected
    assert [f.function for f in diff.newly_suppressed] == hidden
    assert [f.function for f in diff.cleared] == cleared


@pytest.mark.parametrize(
    "unreadable",
    [
        pytest.param("def (:\n", id="syntax-error"),
        pytest.param("# archy: disable=No Such Smell\ndef f():\n    pass\n", id="bad-directive"),
        pytest.param("x = " + " + ".join(["1"] * 5000) + "\ndef f(a, b, c, d, e):\n    return "
                     + " + ".join(["a"] * 5000) + "\n", id="too-deep"),
    ],
)  # fmt: skip
def test_a_file_unreadable_on_either_side_is_named_not_called_gained_or_cleared(
    tmp_path: Path, unreadable: str
):
    broke = _compare(tmp_path / "broke", {"m.py": wide("f")}, {"m.py": unreadable})
    fixed = _compare(tmp_path / "fixed", {"m.py": unreadable}, {"m.py": wide("f")})
    for diff in (broke, fixed):
        assert _outcome(diff) == ([], [])
        assert [s.path for s in diff.skipped] == ["m.py"]


def test_a_record_without_a_fingerprint_matches_by_name_only(tmp_path: Path):
    inventory = _tree(tmp_path / "p", {"m.py": wide("f")})
    record = inventory.records[0].model_copy(update={"fingerprint": "", "trivial": False})
    other = record.model_copy(
        update={"finding": record.finding.model_copy(update={"function": "g"})}
    )
    diff = compare_smells(
        inventory.model_copy(update={"records": (record,)}),
        inventory.model_copy(update={"records": (other,)}),
    )
    assert [f.function for f in diff.gained] == ["g"]
    assert [f.function for f in diff.cleared] == ["f"]


def test_snapshots_without_comparable_smell_data_say_so_and_report_nothing(tmp_path: Path):
    current = _tree(tmp_path / "p", {"m.py": wide("f")})
    other = current.model_copy(update={"thresholds": Thresholds(min_arguments=9)})
    cases = [
        (compare_smells(None, current), NO_SMELL_DATA),
        (compare_smells(None, current, findings_only=True), FINDINGS_ONLY_NO_SMELLS),
        (
            compare_smells(other, current),
            f"the baseline used different smell thresholds than `archy.yaml` sets now ({ARGS}: "
            "flagged from 5 parameters now, flagged from 9 parameters in the baseline); "
            "re-run `archy snapshot`",
        ),
    ]
    for diff, reason in cases:
        dumped = diff.model_dump()
        assert dumped["compared"] is False
        assert dumped["not_compared"] == reason
        assert (dumped["gained"], dumped["cleared"]) == ((), ())


def test_a_snapshot_round_trips_smells_and_a_findings_only_one_leaves_them_out(tmp_path: Path):
    inventory = _tree(tmp_path / "p", {"m.py": wide("f")})
    snap = Snapshot(score=None, cycles=(), violations=(), smells=inventory)
    target = tmp_path / "snap.json"
    target.write_text(json.dumps(snapshot_to_dict(snap)))
    loaded = read_snapshot(target)
    assert loaded is not None and loaded.smells == inventory
    assert "smells" not in snapshot_to_dict(snap, findings_only=True)

    bad = {"detector": DETECTOR_VERSION, "records": 1}
    target.write_text(json.dumps({**snapshot_to_dict(snap), "smells": bad}))
    with pytest.raises(ValueError, match="smell data does not match a snapshot"):
        read_snapshot(target)


def test_a_current_side_without_smells_reports_no_smell_block(tmp_path: Path):
    # `simulate` takes both snapshots without smells; that must not read as "+0".
    bare = Snapshot(score=None, cycles=(), violations=())
    assert compute_diff(bare, bare).smells is None


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """`pkg.m.f` has one smell, snapshotted and committed; then `g` gains one and `f` moves."""
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text(wide("f"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _edit(root: Path) -> None:
    (root / "pkg" / "m.py").write_text("")
    (root / "pkg" / "moved.py").write_text(wide("f"))
    # A test file: scanned too.
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text(wide("g", "return b"))


def _invoke(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


GAINED = ("tests/test_x.py", "g", ARGS)
REASON = f"{ARGS} (5 parameters, flagged at 5 or more)"


@pytest.mark.parametrize("source", ["snapshot", "since"])
def test_cli_text_and_json_report_the_gain_and_exit_zero_even_under_strict(
    project: Path, source: str
):
    if source == "snapshot":
        _invoke("snapshot", str(project))
        _edit(project)
        args = []
    else:
        _edit(project)
        args = ["--since", "HEAD", "--strict"]
    payload = json.loads(_invoke("diff", str(project), "--format", "json", *args))
    smells = payload["smells"]
    assert smells["compared"] is True
    assert [(f["path"], f["function"], f["smell"]) for f in smells["gained"]] == [GAINED]
    assert smells["gained"][0]["reason"] == REASON
    assert smells["cleared"] == []
    assert "smells +1/-0" in payload["summary"]["headline"]
    if source == "since":
        assert payload["strict"]["passed"] is True
    text = _invoke("diff", str(project), *args)
    assert "# smells: +1 gained, -0 cleared (report only" in text
    assert f"  + tests/test_x.py:1 g: {REASON}" in text.splitlines()


def test_cli_text_lists_cleared_hidden_and_skipped(project: Path):
    (project / "pkg" / "hidden.py").write_text(wide("h"))
    _invoke("snapshot", str(project))
    (project / "pkg" / "hidden.py").write_text(wide("h", above=DISABLE))
    (project / "pkg" / "m.py").write_text("")
    (project / "pkg" / "bad.py").write_text("def (:\n")
    lines = _invoke("diff", str(project)).splitlines()
    assert (
        "# smells: +0 gained, -1 cleared, 1 newly suppressed (report only, never fails the diff)"
        in lines
    )
    assert f"  - pkg/m.py:1 f: {REASON}  cleared" in lines
    headline = "smells +0/-1; smells newly suppressed 1"
    assert any(x.startswith("# summary: ") and headline in x for x in lines)
    assert f"  ~ pkg/hidden.py:2 h: {REASON}  now hidden by `# archy: disable`" in lines
    assert any(line.startswith("  ! not compared: pkg/bad.py: SyntaxError") for line in lines)


def test_cli_says_when_the_baseline_cannot_be_compared(project: Path):
    _invoke("snapshot", str(project))
    baseline = project / ".archy" / "baseline.json"
    old = json.loads(baseline.read_text())
    del old["smells"]
    baseline.write_text(json.dumps(old))
    _edit(project)
    assert f"# smells: not compared, {NO_SMELL_DATA}" in _invoke("diff", str(project))

    committed = project / "archy-baseline.json"
    _invoke("snapshot", str(project), "--findings-only", "--out", str(committed))
    text = _invoke("diff", str(project), "--baseline", str(committed), "--strict")
    assert f"# smells: not compared, {FINDINGS_ONLY_NO_SMELLS}" in text


@pytest.mark.parametrize("source", ["snapshot", "since"])
def test_mcp_diff_carries_the_smells_in_its_structured_payload(project: Path, source: str):
    server = create_server()
    args: dict = {"path": str(project)}
    if source == "snapshot":
        call_tool(server, "archy_snapshot", args)
    else:
        args |= {"since": "HEAD", "strict": True}
    _edit(project)
    _, structured = call_tool(server, "archy_diff", args)
    assert structured is not None
    payload = structured["result"]
    smells = payload["smells"]
    assert smells["compared"] is True
    assert [(f["path"], f["function"], f["smell"]) for f in smells["gained"]] == [GAINED]
    assert smells["gained"][0]["reason"] == REASON
    assert smells["cleared"] == []
    if source == "since":
        assert payload["strict"]["passed"] is True


@pytest.mark.parametrize("source", ["snapshot", "since"])
def test_a_change_that_only_adds_suppressions_says_so_on_every_surface(project: Path, source: str):
    # Two existing findings, each then hidden: nothing is gained or cleared and two
    # are newly suppressed, so a count of 2 tells it apart from a yes/no flag.
    pair = project / "pkg" / "pair.py"
    pair.write_text(wide("one") + wide("two", "return b"))
    git(project, "add", ".")
    git(project, "commit", "-qm", "two findings")
    server = create_server()
    args: dict = {"path": str(project)}
    cli: list[str] = []
    if source == "snapshot":
        _invoke("snapshot", str(project))
    else:
        args["since"] = "HEAD"
        cli = ["--since", "HEAD"]
    pair.write_text(wide("one", above=DISABLE) + wide("two", "return b", above=DISABLE))

    payload = json.loads(_invoke("diff", str(project), "--format", "json", *cli))
    smells = payload["smells"]
    assert (smells["gained"], smells["cleared"]) == ([], [])
    assert [f["function"] for f in smells["newly_suppressed"]] == ["one", "two"]
    headline = payload["summary"]["headline"]
    assert "smells newly suppressed 2" in headline.split("; ")
    assert "smells +" not in headline

    lines = _invoke("diff", str(project), *cli).splitlines()
    assert f"# summary: {headline}" in lines
    assert (
        "# smells: +0 gained, -0 cleared, 2 newly suppressed (report only, never fails the diff)"
        in lines
    )

    _, structured = call_tool(server, "archy_diff", args)
    assert structured is not None
    assert "smells newly suppressed 2" in structured["result"]["summary"]["headline"]
    assert len(structured["result"]["smells"]["newly_suppressed"]) == 2


def test_a_change_that_adds_no_suppression_does_not_mention_one(project: Path):
    _invoke("snapshot", str(project))
    _edit(project)
    payload = json.loads(_invoke("diff", str(project), "--format", "json"))
    assert "suppressed" not in payload["summary"]["headline"]
    assert "newly suppressed" not in _invoke("diff", str(project))


@pytest.mark.parametrize("surface", ["cli", "mcp"])
def test_the_ref_side_and_the_current_side_follow_archy_yaml_excludes(project: Path, surface: str):
    # An excluded smell on both sides: scanned on only one, it would show as
    # cleared (ref side) or gained (current side).
    (project / "vendor").mkdir()
    (project / "vendor" / "v.py").write_text(wide("v", "return c"))
    (project / "archy.yaml").write_text("layers: {}\nexclude: [vendor]\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "vendor")
    if surface == "cli":
        smells = json.loads(_invoke("diff", str(project), "--since", "HEAD", "--format", "json"))[
            "smells"
        ]
    else:
        _, structured = call_tool(
            create_server(), "archy_diff", {"path": str(project), "since": "HEAD"}
        )
        assert structured is not None
        smells = structured["result"]["smells"]
    assert smells["compared"] is True
    assert (smells["gained"], smells["cleared"]) == ([], [])


@pytest.mark.parametrize("surface", ["cli", "mcp"])
def test_since_ignores_files_a_ref_can_never_hold(project: Path, surface: str):
    # Ignored output and a nested repository are not in any checkout of a ref, so
    # their smells would all read as gained. A new untracked file still counts.
    (project / ".gitignore").write_text("generated/\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "ignore")
    (project / "generated").mkdir()
    (project / "generated" / "g.py").write_text(wide("g", "return b"))
    (project / "nested").mkdir()
    init_git_repo(project / "nested")
    (project / "nested" / "n.py").write_text(wide("n", "return c"))
    (project / "pkg" / "new.py").write_text(wide("new", "return d"))
    if surface == "cli":
        out = _invoke("diff", str(project), "--since", "HEAD", "--format", "json")
        smells = json.loads(out)["smells"]
    else:
        args = {"path": str(project), "since": "HEAD"}
        _, structured = call_tool(create_server(), "archy_diff", args)
        assert structured is not None
        smells = structured["result"]["smells"]
    assert [f["path"] for f in smells["gained"]] == ["pkg/new.py"]
    assert smells["cleared"] == []


STUBS = ["pass", "...", "return None", "raise NotImplementedError"]


@pytest.mark.parametrize("body", [*STUBS, "return self._run(a)"])
def test_a_new_function_with_a_removed_ones_body_is_not_taken_for_it(tmp_path: Path, body: str):
    new = f"def send(a, b, c, d, e, f, g, h):\n    {body}\n"
    diff = _compare(tmp_path, {"a.py": wide("load", body)}, {"b.py": new})
    assert _outcome(diff) == ([("b.py", "send", ARGS)], [("a.py", "load", ARGS)])


@pytest.mark.parametrize("body", STUBS)
def test_a_trivial_body_is_not_recognised_under_another_name(tmp_path: Path, body: str):
    diff = _compare(tmp_path, {"a.py": wide("load", body)}, {"b.py": wide("send", body)})
    assert _outcome(diff) == ([("b.py", "send", ARGS)], [("a.py", "load", ARGS)])


@pytest.mark.parametrize("name", ["load", "send"])
def test_other_parameter_names_make_a_different_function(tmp_path: Path, name: str):
    other = f"def {name}(v, w, x, y, z):\n    return a\n"
    diff = _compare(tmp_path, {"a.py": wide("load")}, {"b.py": other})
    assert _outcome(diff) == ([("b.py", name, ARGS)], [("a.py", "load", ARGS)])


@pytest.mark.parametrize("body", [*STUBS, "return a"])
def test_a_function_moved_under_its_own_name_is_carried(tmp_path: Path, body: str):
    diff = _compare(tmp_path, {"a.py": wide("load", body)}, {"b.py": wide("load", body)})
    assert _outcome(diff) == ([], [])


@pytest.mark.parametrize("receiver", ["self", "cls"])
def test_a_method_that_becomes_a_function_keeps_its_finding(tmp_path: Path, receiver: str):
    method = f"class C:\n    def f({receiver}, a, b, c, d, e):\n        return g(a)\n"
    function = "def moved(a, b, c, d, e):\n    return g(a)\n"
    diff = _compare(tmp_path, {"m.py": method}, {"m.py": function})
    assert _outcome(diff) == ([], [])


@pytest.mark.parametrize(
    "params",
    [
        pytest.param("a, b, c, d, *e", id="star"),
        pytest.param("a, b, c, d, **e", id="double-star"),
        pytest.param("a, b, c, d, *, z", id="keyword-only"),
    ],
)
def test_every_kind_of_parameter_is_part_of_the_signature(tmp_path: Path, params: str):
    changed = f"def g({params}):\n    return a\n"
    diff = _compare(tmp_path, {"m.py": wide("f")}, {"m.py": changed})
    assert _outcome(diff) == ([("m.py", "g", ARGS)], [("m.py", "f", ARGS)])


def test_a_positional_only_parameter_is_part_of_the_signature(tmp_path: Path):
    # The two differ only in a name before the `/`, so a signature that left those
    # out would carry the finding as a move.
    diff = _compare(
        tmp_path,
        {"a.py": "def f(v, /, b, c, d, e):\n    return b\n"},
        {"b.py": "def f(w, /, b, c, d, e):\n    return b\n"},
    )
    assert _outcome(diff) == ([("b.py", "f", ARGS)], [("a.py", "f", ARGS)])


def test_the_unmoved_original_keeps_its_finding_when_a_copy_sorts_first(tmp_path: Path):
    diff = _compare(tmp_path, {"z.py": wide("f")}, {"a.py": wide("f"), "z.py": wide("f")})
    assert _outcome(diff) == ([("a.py", "f", ARGS)], [])


TWO = "def f(a, b, c, d, e):\n    if a and b and c:\n        return 1\n"


def test_a_moved_functions_two_smells_pair_with_themselves(tmp_path: Path):
    # `args` hidden before, `condition` hidden after. Pairing across smells would
    # lose that `condition` is newly hidden.
    diff = _compare(
        tmp_path,
        {"a.py": f"# archy: disable={ARGS}\n{TWO}"},
        {"b.py": f"# archy: disable={CONDITION}\n{TWO}"},
    )
    assert [f.smell for f in diff.newly_suppressed] == [CONDITION]
    assert _outcome(diff) == ([], [])
    renamed = _compare(
        tmp_path / "renamed",
        {"a.py": f"# archy: disable={ARGS}\n{TWO}"},
        {"b.py": f"# archy: disable={CONDITION}\n" + TWO.replace("def f(", "def g(")},
    )
    assert [f.smell for f in renamed.newly_suppressed] == [CONDITION]
    assert _outcome(renamed) == ([], [])


def test_a_suppressed_function_moved_and_edited_is_not_newly_suppressed(tmp_path: Path):
    # #1316: a move plus an edit matched no pass, so a finding hidden before and
    # after was listed as newly suppressed although the change added no directive.
    hidden = f"# archy: disable={ARGS}\n"
    diff = _compare(
        tmp_path,
        {"a.py": wide("f", above=hidden)},
        {"b.py": wide("f", "return b", above=hidden)},
    )
    assert diff.newly_suppressed == ()
    assert _outcome(diff) == ([], [])


def test_a_suppressed_function_moved_and_edited_under_a_new_name_is_still_listed(tmp_path: Path):
    # The pair needs the name and parameter names: a rename plus an edit is the
    # same evidence a `(possibly moved)` hint needs, and it has none of it.
    hidden = f"# archy: disable={ARGS}\n"
    diff = _compare(
        tmp_path,
        {"a.py": wide("f", above=hidden)},
        {"b.py": wide("g", "return b", above=hidden)},
    )
    assert [(f.path, f.function) for f in diff.newly_suppressed] == [("b.py", "g")]
    assert _outcome(diff) == ([], [])


def test_without_a_fingerprint_a_move_is_not_assumed(tmp_path: Path):
    inventory = _tree(tmp_path / "p", {"m.py": wide("f")})
    record = inventory.records[0].model_copy(update={"fingerprint": ""})
    elsewhere = record.model_copy(
        update={"finding": record.finding.model_copy(update={"path": "n.py"})}
    )
    diff = compare_smells(
        inventory.model_copy(update={"records": (record,)}),
        inventory.model_copy(update={"records": (elsewhere,)}),
    )
    assert _outcome(diff) == ([("n.py", "f", ARGS)], [("m.py", "f", ARGS)])


def test_a_file_that_cannot_be_read_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    read = Path.read_text

    def refuse(self: Path, *args, **kwargs):
        if self.name == "locked.py":
            raise PermissionError("no")
        return read(self, *args, **kwargs)

    (tmp_path / "locked.py").write_text(wide("f"))
    (tmp_path / "open.py").write_text(wide("g"))
    monkeypatch.setattr(Path, "read_text", refuse)
    inventory = collect_smells(tmp_path)
    assert [(s.path, s.reason) for s in inventory.skipped] == [("locked.py", "PermissionError: no")]
    assert [r.finding.path for r in inventory.records] == ["open.py"]


def test_the_current_reason_wins_for_a_file_unreadable_on_both_sides(tmp_path: Path):
    diff = _compare(
        tmp_path,
        {"z.py": "def (:\n", "a.py": "def (:\n"},
        {"z.py": "# archy: disable=No Such Smell\ndef f():\n    pass\n", "a.py": "def (:\n"},
    )
    assert [s.path for s in diff.skipped] == ["a.py", "z.py"]
    assert diff.skipped[1].reason.startswith("DirectiveError")
    assert diff.notes == (COMPLEX_METHOD_NOTE,)


def test_findings_are_listed_by_path_line_smell_and_name(tmp_path: Path):
    # Records arrive per function in detector order (arguments before condition),
    # kept before hidden, so neither list is sorted as it arrives.
    hidden = f"# archy: disable={ARGS}\n"
    after = {"b.py": TWO, "a.py": wide("late") + TWO.replace("def f(", "def other(")}
    diff = _compare(tmp_path / "gained", {}, after)
    assert [(f.path, f.line, f.smell) for f in diff.gained] == [
        ("a.py", 1, ARGS),
        ("a.py", 3, CONDITION),
        ("a.py", 3, ARGS),
        ("b.py", 1, CONDITION),
        ("b.py", 1, ARGS),
    ]
    both = _compare(
        tmp_path / "hidden",
        {"z.py": wide("old")},
        {"z.py": wide("old", above=hidden), "a.py": wide("new", "return b", above=hidden)},
    )
    assert [f.path for f in both.newly_suppressed] == ["a.py", "z.py"]


def test_findings_that_tie_on_path_line_and_smell_are_listed_by_name(tmp_path: Path):
    inventory = _tree(tmp_path / "p", {"m.py": wide("f")})
    record = inventory.records[0]
    records = tuple(
        record.model_copy(
            update={
                "finding": record.finding.model_copy(update={"function": name}),
                "fingerprint": name,
            }
        )
        for name in ("zed", "abe")
    )
    diff = compare_smells(
        inventory.model_copy(update={"records": ()}),
        inventory.model_copy(update={"records": records}),
    )
    assert [f.function for f in diff.gained] == ["abe", "zed"]


SAMPLE = (
    "class C:\n    def m(self, a, b, c, d, *e, f, **g):\n        pass\n\n\n"
    "def n(a, b):\n    if a and b and a:\n        if a:\n            for x in b:\n"
    "                while x:\n                    return x\n"
    # 72 code lines (the `def`, 70 assignments, the `return`) around a blank line
    # and a comment line that must not be counted.
    "\n\ndef big(p):\n"
    + "    y = p\n" * 35
    + "\n    # not code\n"
    + "    y = p\n" * 35
    + "    return y\n"
    # if > for > if/elif/elif > while is 4 levels; counting `elif` would give 6.
    "\n\ndef chain(a):\n    if a:\n        for x in a:\n            if x == 1:\n"
    "                pass\n            elif x == 2:\n                pass\n"
    "            elif x == 3:\n                while x:\n                    pass\n"
    "\n\ndef exc(a):\n    for x in a:\n        for y in x:\n            for z in y:\n"
    "                try:\n                    pass\n                except Exception:\n"
    "                    pass\n"
    # One function at each threshold and one just under it (#1364), so moving a default
    # in either direction changes the records. `five` has 5 parameters (the limit),
    # `four` 4; `edge70` has 70 code lines (the limit), `edge69` 69.
    "\n\ndef five(a, b, c, d, e):\n    pass\n"
    "\n\ndef four(a, b, c, d):\n    pass\n"
    "\n\ndef edge70():\n"
    + "    y = 1\n" * 69
    + "\n\ndef edge69():\n"
    + "    y = 1\n" * 68
    + "\n\ndef three(a):\n    if a:\n        for x in a:\n            while x:\n"
    "                pass\n"
    "\n\ndef with_(a):\n    if a:\n        for x in a:\n            while x:\n"
    "                with x:\n                    pass\n"
    "\n\ndef fin(a):\n    if a:\n        for x in a:\n            while x:\n"
    "                try:\n                    pass\n                finally:\n"
    "                    pass\n"
    "\n\ndef comp(a):\n    if a:\n        for x in a:\n            while x:\n"
    "                y = [z for z in x if z]\n"
    "\n\ndef one_op(a, b):\n    if a and b:\n        pass\n"
    # An `except` handler counts as a level (#1337) but does not deepen what is inside it:
    # after 3 loops it is the fourth, and an `if` inside it is the fourth too. A ternary
    # assigned inside 3 loops is the fourth level too, and a ternary inside a ternary adds none.
    "\n\ndef handler(a):\n    for x in a:\n        for y in x:\n            for z in y:\n"
    "                try:\n                    pass\n                except Exception:\n"
    "                    if z:\n                        pass\n"
    "\n\ndef tern(a):\n    for x in a:\n        for y in x:\n            for z in y:\n"
    "                v = 1 if z else (2 if a else 3)\n"
)


PINNED = [
    (
        "C.m",
        "Excess Number of Function Arguments",
        7,
        "a,b,c,d,*e,f,**g",
        True,
        "33f5f79c4d972e62e01eca000e6230e9",
    ),
    ("n", "Deep, Nested Complexity", 4, "a,b", False, "aaa7db4833af670105ebb8e1c0d71d7b"),
    ("n", "Complex Conditional", 2, "a,b", False, "aaa7db4833af670105ebb8e1c0d71d7b"),
    ("big", "Large Method", 72, "p", True, "c975d00dacb2a2e6133f7138189cadf7"),
    ("chain", "Deep, Nested Complexity", 4, "a", False, "4f628ca2aff95a84703841e20a03b233"),
    ("exc", "Deep, Nested Complexity", 4, "a", False, "a243e14d58cf1db2a18b1f1a32b830ab"),
    (
        "five",
        "Excess Number of Function Arguments",
        5,
        "a,b,c,d,e",
        True,
        "33f5f79c4d972e62e01eca000e6230e9",
    ),
    ("edge70", "Large Method", 70, "", True, "0390531ccda49fb102c4c2e2e9d271ca"),
    ("handler", "Deep, Nested Complexity", 4, "a", False, "d4e98488369c05de43d311201c2993b3"),
    ("tern", "Deep, Nested Complexity", 4, "a", False, "cdfd09c561ed4038b96d54ac55aef745"),
]


def test_what_a_snapshot_records_cannot_change_without_a_new_detector_version(tmp_path: Path):
    # If this goes red, stored baselines would compare wrongly: bump
    # DETECTOR_VERSION and re-pin both.
    inventory = _tree(tmp_path / "p", {"m.py": SAMPLE})
    pinned = [
        (
            r.finding.function,
            r.finding.smell,
            r.finding.value,
            r.signature,
            r.trivial,
            r.fingerprint,
        )
        for r in inventory.records
    ]
    assert DETECTOR_VERSION == 3
    assert pinned == PINNED


def test_version_two_large_method_baseline_is_not_compared(tmp_path: Path):
    source = "def f():\n" + "    x = 1\n" * 69  # 70 code lines, missed by version 2.
    root = tmp_path / "p"
    current = _tree(root, {"m.py": source})
    old = collect_smells(root, thresholds=Thresholds(min_code_lines=71))
    assert old.records == ()
    assert [(r.finding.value, r.finding.threshold) for r in current.records] == [(70, 70)]
    raw = old.model_dump(mode="json")
    raw["detector"] = 2
    baseline = smells_from_raw(raw)
    diff = compare_smells(baseline, current).model_dump()
    assert diff["compared"] is False
    assert diff["not_compared"] == OTHER_DETECTOR
    assert diff["gained"] == diff["cleared"] == ()


def test_another_detector_version_is_not_compared(tmp_path: Path):
    current = _tree(tmp_path / "p", {"m.py": wide("f")})
    old = current.model_copy(update={"detector": DETECTOR_VERSION + 1})
    diff = compare_smells(old, current)
    assert (diff.compared, diff.not_compared, diff.gained) == (False, OTHER_DETECTOR, ())


def test_the_headline_says_when_smells_were_not_compared(project: Path):
    _invoke("snapshot", str(project))
    baseline = project / ".archy" / "baseline.json"
    old = json.loads(baseline.read_text())
    del old["smells"]
    baseline.write_text(json.dumps(old))
    payload = json.loads(_invoke("diff", str(project), "--format", "json"))
    assert "smells not compared" in payload["summary"]["headline"]


def test_a_findings_only_snapshot_does_not_look_for_smells(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    def never(*args, **kwargs):
        raise AssertionError("smells collected for a file that cannot hold them")

    monkeypatch.setattr("archy.smell_diff.collect_smells", never)
    _invoke("snapshot", str(project), "--findings-only", "--out", str(project / "base.json"))


def test_the_walk_does_not_enter_ignored_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for rel in ("kept.py", ".venv/lib/v.py", "vendor/v.py", ".hidden/h.py", ".w/src/s.py",
                ".w/other/o.py", "build/b.py", "pkg/build/__init__.py"):  # fmt: skip
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n")
    entered: list[str] = []
    walk = os.walk

    def spy(top, **kwargs):
        for folder, subfolders, files in walk(top, **kwargs):
            entered.append(Path(folder).relative_to(tmp_path).as_posix())
            yield folder, subfolders, files

    monkeypatch.setattr(os, "walk", spy)
    report = compute_health(
        tmp_path, ignored_dirs=DEFAULT_IGNORED_DIRS | {"vendor"}, extra_roots=(".w/src",)
    )
    assert [f.path for f in report.files] == [".w/src/s.py", "kept.py", "pkg/build/__init__.py"]
    # The unreadable-directory check walks the tree as well (#1253), so a folder repeats.
    assert sorted(set(entered)) == [".", ".w", ".w/src", "pkg", "pkg/build"]


def test_skipped_files_from_either_side_are_listed_in_path_order(tmp_path: Path):
    diff = _compare(tmp_path, {"z.py": "def (:\n"}, {"a.py": "def (:\n"})
    assert [s.path for s in diff.skipped] == ["a.py", "z.py"]


def test_a_link_into_an_ignored_directory_is_still_left_out(tmp_path: Path):
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "v.py").write_text("x = 1\n")
    (tmp_path / "kept.py").write_text("x = 1\n")
    try:
        (tmp_path / "link.py").symlink_to(tmp_path / ".venv" / "v.py")
    except OSError:
        pytest.skip("this machine cannot create symlinks")
    assert [f.path for f in compute_health(tmp_path).files] == ["kept.py"]


def test_a_file_unchanged_between_two_collections_is_measured_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    measured: list[str] = []
    real = smell_diff.file_findings

    def spy(source: str, path: str, thresholds: Thresholds):
        measured.append(path)
        return real(source, path, thresholds)

    monkeypatch.setattr(smell_diff, "file_findings", spy)
    # Content no other test writes, so the cache cannot already hold it.
    for side in ("before", "after"):
        (tmp_path / side).mkdir()
        (tmp_path / side / "same.py").write_text(wide("measured_once"))
        (tmp_path / side / "changed.py").write_text(wide(f"only_{side}"))
    before = collect_smells(tmp_path / "before")
    after = collect_smells(tmp_path / "after")
    assert measured == ["changed.py", "same.py", "changed.py"]
    assert [r.finding.function for r in before.records] == ["only_before", "measured_once"]
    assert [r.finding.function for r in after.records] == ["only_after", "measured_once"]
