"""`snapshot --findings-only --with-smells` (#1468): a committed baseline that compares smells."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import read_snapshot, snapshot_to_dict
from archy.mcp import create_server
from archy.smell_compare import FINDINGS_ONLY_NO_SMELLS
from archy.smell_thresholds import SMELL_ARGUMENTS
from tests.mcp_helpers import call_tool

WIDE = "def {name}(a, b, c, d, e):\n    return a\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "m.py").write_text(WIDE.format(name="f"))
    (tmp_path / "archy.yaml").write_text("layers: {}\nforbid: []\n")
    return tmp_path


def _run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == code, result.output
    return result.output


def _snapshot(project: Path, *flags: str) -> Path:
    out = project / "committed.json"
    _run("snapshot", str(project), "--findings-only", "--out", str(out), *flags)
    return out


def _add_smell(project: Path) -> None:
    (project / "pkg" / "n.py").write_text(WIDE.format(name="g"))


def test_a_findings_only_file_without_the_flag_records_no_smells(project: Path):
    payload = json.loads(_snapshot(project).read_text())
    assert payload["findings_only"] is True
    assert "smells" not in payload


def test_the_flag_records_the_smells_in_a_stable_order(project: Path):
    _add_smell(project)
    first = _snapshot(project, "--with-smells").read_text()
    second = _snapshot(project, "--with-smells").read_text()
    assert first == second
    smells = json.loads(first)["smells"]
    assert [r["finding"]["function"] for r in smells["records"]] == ["f", "g"]
    assert json.loads(first)["findings_only"] is True


def test_the_flag_without_findings_only_is_refused(project: Path):
    output = _run("snapshot", str(project), "--with-smells", code=2)
    assert "--with-smells applies to --findings-only" in output


def test_a_committed_baseline_with_smells_compares_them_on_the_cli(project: Path):
    committed = _snapshot(project, "--with-smells")
    _add_smell(project)
    payload = json.loads(
        _run("diff", str(project), "--baseline", str(committed), "--format", "json")
    )
    smells = payload["smells"]
    assert smells["compared"] is True
    assert [(f["path"], f["function"]) for f in smells["gained"]] == [("pkg/n.py", "g")]
    assert smells["cleared"] == []
    text = _run("diff", str(project), "--baseline", str(committed))
    assert "# smells: +1 gained, -0 cleared" in text


def test_a_committed_baseline_with_smells_compares_them_over_mcp(project: Path):
    committed = _snapshot(project, "--with-smells")
    _add_smell(project)
    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(project), "baseline": str(committed)}
    )
    assert structured is not None
    smells = structured["result"]["smells"]
    assert smells["compared"] is True
    assert [f["function"] for f in smells["gained"]] == ["g"]


def test_a_baseline_without_the_flag_still_says_it_was_not_compared(project: Path):
    committed = _snapshot(project)
    _add_smell(project)
    text = _run("diff", str(project), "--baseline", str(committed))
    assert f"# smells: not compared, {FINDINGS_ONLY_NO_SMELLS}" in text


def test_smells_recorded_under_other_thresholds_are_refused(project: Path):
    committed = _snapshot(project, "--with-smells")
    (project / "archy.yaml").write_text(
        f"layers: {{}}\nforbid: []\nhealth:\n  smells:\n    {SMELL_ARGUMENTS}: {{threshold: 6}}\n"
    )
    smells = json.loads(
        _run("diff", str(project), "--baseline", str(committed), "--format", "json")
    )["smells"]
    assert smells["compared"] is False
    assert SMELL_ARGUMENTS in smells["not_compared"]
    assert "flagged from 5 parameters in the baseline" in smells["not_compared"]


def _full_snapshot(project: Path):
    _add_smell(project)
    _run("snapshot", str(project))
    snap = read_snapshot(project / ".archy" / "baseline.json")
    assert snap is not None and snap.smells is not None
    assert len(snap.smells.records) == 2
    return snap


def test_smells_in_memory_stay_out_of_a_findings_only_dump_without_the_flag(project: Path):
    snap = _full_snapshot(project)
    assert "smells" not in snapshot_to_dict(snap, findings_only=True)
    assert "smells" in snapshot_to_dict(snap, findings_only=True, with_smells=True)


def test_the_stored_records_are_sorted_whatever_order_they_were_found_in(project: Path):
    snap = _full_snapshot(project)
    assert snap.smells is not None
    flipped = snap.smells.model_copy(update={"records": tuple(reversed(snap.smells.records))})
    dumped = snapshot_to_dict(
        snap.model_copy(update={"smells": flipped}), findings_only=True, with_smells=True
    )
    records = json.loads(json.dumps(dumped))["smells"]["records"]
    assert [r["finding"]["function"] for r in records] == ["f", "g"]
