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
