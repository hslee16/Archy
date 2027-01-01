"""What an MCP answer tells the caller to do is something the caller can do (#1963)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

_PERSON = "a CLI step for a person"


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("")
    (root / "pkg" / "b.py").write_text("import pkg.a\n")
    return root


def _cli(*words: str) -> None:
    result = CliRunner().invoke(main, list(words))
    assert result.exit_code == 0, result.output


def _call(tool: str, args: dict) -> dict:
    _content, wire = call_tool(create_server(), tool, args)
    assert wire is not None
    return wire.get("result", wire)


@pytest.mark.parametrize("wrapped", [True, False], ids=["structuredContent", "text block"])
def test_either_form_of_a_dsm_answer_loads_as_a_baseline(tmp_path: Path, wrapped: bool):
    root = _project(tmp_path)
    content, structured = call_tool(
        create_server(), "archy_dsm", {"path": str(root), "response_format": "full"}
    )
    saved = json.dumps(structured) if wrapped else content[0].text
    assert (set(json.loads(saved)) == {"result"}) is wrapped
    (root / "before.json").write_text(saved)

    answer = _call("archy_dsm", {"path": str(root), "baseline_path": "before.json"})

    assert "error" not in answer, answer
    assert answer["new_back_edges"] == []


@pytest.mark.parametrize(
    "args",
    [{"strict": True}, {"strict": True, "baseline": ".archy/baseline.json"}],
    ids=["no baseline", "the snapshot file"],
)
def test_a_strict_refusal_says_a_person_makes_the_baseline(tmp_path: Path, args: dict):
    root = _project(tmp_path)

    with pytest.raises(ToolError) as caught:
        call_tool(create_server(), "archy_diff", {"path": str(root), **args})

    assert _PERSON in str(caught.value)
    assert "`since`" in str(caught.value)


def test_a_missing_baseline_file_says_the_same(tmp_path: Path):
    root = _project(tmp_path)

    answer = _call("archy_diff", {"path": str(root), "baseline": "none.json"})

    assert _PERSON in answer["error"]


def test_a_stale_baseline_note_says_the_same(tmp_path: Path):
    root = _project(tmp_path)
    (root / "pkg" / "a.py").write_text("import pkg.b\n")
    call_tool(create_server(), "archy_snapshot", {"path": str(root)})
    full = json.loads((root / ".archy" / "baseline.json").read_text())
    assert full["cycles"], "the fixture needs a cycle to go stale"
    from click.testing import CliRunner

    from archy.cli import main

    out = root / "committed.json"
    taken = CliRunner().invoke(main, ["snapshot", str(root), "--findings-only", "--out", str(out)])
    assert taken.exit_code == 0, taken.output
    (root / "pkg" / "a.py").write_text("")

    answer = _call("archy_diff", {"path": str(root), "baseline": "committed.json"})

    assert _PERSON in answer["stale_baseline"]["note"]


def test_a_score_gate_with_no_history_names_the_mcp_call(tmp_path: Path):
    root = _project(tmp_path)
    call_tool(create_server(), "archy_score", {"path": str(root), "record": True})
    # A row of the other scope only, so the gate has nothing of its own to compare.
    answer = _call("archy_score", {"path": str(root), "strict": True, "internal_only": False})

    assert "record=true" in answer["gate"]["reason"]
    assert "archy score" not in answer["gate"]["reason"]


def test_a_refused_baseline_file_says_a_person_remakes_it(tmp_path: Path):
    root = _project(tmp_path)
    committed = root / "committed.json"
    _cli("snapshot", str(root), "--findings-only", "--out", str(committed))
    held = json.loads(committed.read_text())
    assert held["modules"], "the fixture needs modules to lose"
    committed.write_text(json.dumps({**held, "modules": []}))

    answer = _call("archy_diff", {"path": str(root), "strict": True, "baseline": "committed.json"})

    assert _PERSON in answer["strict"]["reason"]


def test_a_refused_ref_names_the_mcp_call(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("x\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "no python yet")
    _project(root)

    answer = _call("archy_diff", {"path": str(root), "since": "HEAD", "strict": True})

    assert "archy_diff(strict=true, since=<another ref>)" in answer["strict"]["reason"]
    assert "archy diff " not in answer["strict"]["reason"]


def test_an_unreadable_committed_baseline_says_a_person_remakes_it(tmp_path: Path):
    root = _project(tmp_path)
    (root / "committed.json").write_text("not json")

    answer = _call("archy_diff", {"path": str(root), "baseline": "committed.json"})

    assert _PERSON in answer["error"]


def test_an_unreadable_snapshot_names_the_mcp_tool(tmp_path: Path):
    root = _project(tmp_path)
    (root / ".archy").mkdir()
    (root / ".archy" / "baseline.json").write_text("not json")

    answer = _call("archy_diff", {"path": str(root)})

    assert "re-run `archy_snapshot`" in answer["error"]
    assert _PERSON not in answer["error"]


def test_a_baseline_with_no_rules_fingerprint_says_a_person_remakes_it(tmp_path: Path):
    root = _project(tmp_path)
    (root / "archy.yaml").write_text(
        "layers:\n  low: {modules: [pkg.a]}\n  high: {modules: [pkg.b]}\n"
        "forbid:\n  - {from: low, to: high}\n"
    )
    committed = root / "committed.json"
    _cli("snapshot", str(root), "--findings-only", "--with-smells", "--out", str(committed))
    held = json.loads(committed.read_text())
    assert "rules" in held, "the fixture needs a fingerprint to drop"
    committed.write_text(json.dumps({k: v for k, v in held.items() if k != "rules"}))

    answer = _call("archy_diff", {"path": str(root), "strict": True, "baseline": "committed.json"})

    assert "archy snapshot" in answer["strict"]["rules_hint"]
    assert _PERSON in answer["strict"]["rules_hint"]


def test_a_baseline_from_another_smell_detector_says_a_person_remakes_it(tmp_path: Path):
    root = _project(tmp_path)
    committed = root / "committed.json"
    _cli("snapshot", str(root), "--findings-only", "--with-smells", "--out", str(committed))
    held = json.loads(committed.read_text())
    assert held["smells"]["detector"], "the fixture needs a detector version to change"
    held["smells"]["detector"] = 0
    committed.write_text(json.dumps(held))

    answer = _call(
        "archy_diff",
        {"path": str(root), "strict": True, "strict_smells": True, "baseline": "committed.json"},
    )

    assert _PERSON in answer["smells"]["not_compared"]
    assert answer["strict"]["smells_unchecked"].count(_PERSON) == 1


@pytest.mark.parametrize("saved", ["[]", "5", '"x"', "null", '{"result": 5}'])
def test_a_baseline_that_is_no_object_is_refused_not_crashed_on(tmp_path: Path, saved: str):
    root = _project(tmp_path)
    (root / "before.json").write_text(saved)

    answer = _call("archy_dsm", {"path": str(root), "baseline_path": "before.json"})

    assert "is not a DSM snapshot" in answer["error"]


@pytest.mark.parametrize("spelling", ["hard link", "nested"])
def test_every_spelling_of_the_default_snapshot_names_the_mcp_tool(tmp_path: Path, spelling: str):
    root = _project(tmp_path)
    default = root / ".archy" / "baseline.json"
    if spelling == "nested":
        other = root / "pkg" / ".archy" / "baseline.json"
        other.parent.mkdir(parents=True)
        other.write_text("not json")
    else:
        default.parent.mkdir()
        default.write_text("not json")
        other = root / "linked.json"
        other.hardlink_to(default)

    answer = _call("archy_diff", {"path": str(root), "baseline": str(other)})

    assert "`archy_snapshot`" in answer["error"]
    assert _PERSON not in answer["error"]


@pytest.mark.parametrize("explicit", [False, True])
def test_a_stale_default_snapshot_is_not_a_persons_step(tmp_path: Path, explicit: bool):
    root = _project(tmp_path)
    (root / "pkg" / "b.py").write_text("from pkg import a\n")
    (root / "pkg" / "a.py").write_text("from pkg import b\n")
    default = root / ".archy" / "baseline.json"
    _cli("snapshot", str(root), "--findings-only", "--out", str(default))
    (root / "pkg" / "b.py").write_text("")
    args = {"path": str(root)} | ({"baseline": ".archy/baseline.json"} if explicit else {})

    note = _call("archy_diff", args)["stale_baseline"]["note"]

    assert "`archy_snapshot`" in note
    assert _PERSON not in note


def test_strict_reason_says_the_persons_note_once(tmp_path: Path):
    root = _project(tmp_path)
    (root / "archy.yaml").write_text(
        "layers:\n  low: {modules: [pkg.a]}\n  high: {modules: [pkg.b]}\n"
        "forbid:\n  - {from: low, to: high}\n"
    )
    committed = root / "committed.json"
    _cli("snapshot", str(root), "--findings-only", "--with-smells", "--out", str(committed))
    held = json.loads(committed.read_text())
    held["smells"]["detector"] = 0
    committed.write_text(json.dumps({k: v for k, v in held.items() if k != "rules"}))

    answer = _call(
        "archy_diff",
        {"path": str(root), "strict": True, "strict_smells": True, "baseline": "committed.json"},
    )

    assert answer["strict"]["smells_unchecked"], "the fixture needs an unchecked smell gate"
    assert _PERSON in answer["strict"]["rules_hint"]
    assert answer["strict"]["reason"].count(_PERSON) == 1
