"""`archy diff` reports function smells gained and cleared (#872 phase 1), and fails nothing.

`wide(a, b, c, d, e)` has five parameters, so it is exactly one Excess Number of
Function Arguments finding (flagged at 5 or more) and nothing else. Every
expectation below is counted by hand from the sources written here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import Snapshot, compute_diff, read_snapshot, snapshot_to_dict
from archy.health import Thresholds
from archy.mcp import create_server
from archy.smell_diff import (
    FINDINGS_ONLY_NO_SMELLS,
    NO_SMELL_DATA,
    OTHER_THRESHOLDS,
    SmellDiff,
    SmellInventory,
    collect_smells,
    compare_smells,
)
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

ARGS = "Excess Number of Function Arguments"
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
        pytest.param({"other.py": wide("f")}, id="moved"),
        pytest.param({"m.py": wide("renamed")}, id="renamed"),
        pytest.param({"other.py": wide("renamed")}, id="moved-and-renamed"),
        pytest.param({"m.py": "class C:\n    " + wide("f").replace("\n    ", "\n        ")},
                     id="into-a-class"),
        pytest.param({"m.py": wide("f", "return b  # edited")}, id="body-edited-in-place"),
    ],
)  # fmt: skip
def test_the_same_function_is_not_a_new_finding(tmp_path: Path, after: dict[str, str]):
    diff = _compare(tmp_path, {"m.py": wide("f")}, after)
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
        {"m.py": wide("f", "return a")},
        {"m.py": wide("f", "return e") + wide("was_f", "return a")},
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
    record = inventory.records[0].model_copy(update={"fingerprint": ""})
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
        (compare_smells(other, current), OTHER_THRESHOLDS),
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

    target.write_text(json.dumps({**snapshot_to_dict(snap), "smells": {"records": 1}}))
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
        "# smells: +0 gained, -1 cleared (report only, never fails the diff; "
        "Complex Method is not covered)" in lines
    )
    assert f"  - pkg/m.py:1 f: {REASON}  cleared" in lines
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
