"""The live runner and CLI of `bench/agent_footprint.py`, with every process stubbed."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

# bench/ is not a package; append it, mirroring tests/test_agent_footprint.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import agent_footprint as af  # ty: ignore[unresolved-import]  (added to sys.path above)

# One assistant message with one Read: 3 input tokens, 4 output tokens.
_TRANSCRIPT = json.dumps(
    {
        "type": "assistant",
        "message": {
            "id": "m1",
            "usage": {"input_tokens": 3, "output_tokens": 4},
            "content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/r/a.py"}}],
        },
    }
)


def _stub_agent(monkeypatch, home: Path, *, red_gate: bool = False) -> list[list[str]]:
    """Replace every process the runner starts; no agent can launch from here."""
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "claude":
            sid = f"s{sum(c[0] == 'claude' for c in calls)}"
            project = home / ".claude" / "projects" / af._project_slug(Path(kwargs["cwd"]))
            project.mkdir(parents=True, exist_ok=True)
            (project / f"{sid}.jsonl").write_text(_TRANSCRIPT, encoding="utf-8")
            result = {"session_id": sid, "subtype": "success", "total_cost_usd": 0.5}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(result), "")
        return subprocess.CompletedProcess(cmd, 1 if red_gate and cmd[0] == "gate" else 0, "", "")

    monkeypatch.setattr(af.subprocess, "run", fake_run)
    monkeypatch.setattr(af.shutil, "which", lambda name: "/stub/claude")
    monkeypatch.setattr(af.Path, "home", classmethod(lambda cls: home))
    return calls


def test_run_variant_builds_the_row_and_appends_it_to_the_ledger(monkeypatch, tmp_path: Path):
    calls = _stub_agent(monkeypatch, tmp_path / "home", red_gate=True)
    (tmp_path / "repo").mkdir()
    study = af.Study(
        task_prompt="task", n=1, model="m", artifact_dir=tmp_path / "art", test_cmd=["gate"]
    )
    cell = af.Cell(
        variant="C", run_index=3, repo_dir=tmp_path / "repo", prompt_prefix="BRIEF", brief_tokens=9
    )

    record = af.run_variant(cell, study)

    assert calls[2][:3] == ["claude", "-p", "BRIEF\n\ntask"]
    assert (record.variant, record.run_index, record.model, record.brief_tokens) == ("C", 3, "m", 9)
    assert (record.input_tokens, record.output_tokens, record.pre_edit_reads) == (3, 4, 1)
    # No num_turns in the result, so the transcript's one message stands in.
    assert (record.num_turns, record.duration_ms, record.total_cost_usd) == (1, 0, 0.5)
    assert record.task_completed and record.test_regression and not record.baseline_failed
    assert af.load_records(tmp_path / "art" / "records.jsonl") == [record]


def _live_argv(tmp_path: Path, *extra: str) -> list[str]:
    (tmp_path / "task.md").write_text("task", encoding="utf-8")
    (tmp_path / "repo").mkdir(exist_ok=True)
    return [
        *("--repo-a", str(tmp_path / "repo"), "--task-file", str(tmp_path / "task.md")),
        *("--model", "m", "--out", str(tmp_path / "out"), "--n", "2", *extra),
    ]


@pytest.mark.parametrize(
    "case",
    [((), "--mode ab requires --repo-b"), (("--mode", "ac"), "requires --brief-file")],
)
def test_main_refuses_a_study_missing_its_input(monkeypatch, tmp_path, capsys, case):
    extra, reason = case
    calls = _stub_agent(monkeypatch, tmp_path / "home")

    assert af._main(_live_argv(tmp_path, *extra)) == 2
    assert reason in capsys.readouterr().err
    assert calls == []


def test_main_refuses_without_required_options_or_a_cli(monkeypatch, tmp_path, capsys):
    calls = _stub_agent(monkeypatch, tmp_path / "home")

    assert af._main(["--model", "m"]) == 2
    assert "['repo_a', 'task_file']" in capsys.readouterr().err
    monkeypatch.setattr(af.shutil, "which", lambda name: None)
    assert af._main(_live_argv(tmp_path)) == 2
    assert "not found on PATH" in capsys.readouterr().err
    assert calls == []


def test_main_arm_c_rerun_rolls_the_old_ledger_aside(monkeypatch, tmp_path: Path):
    _stub_agent(monkeypatch, tmp_path / "home")
    (tmp_path / "brief.txt").write_text("x" * 41, encoding="utf-8")
    argv = _live_argv(tmp_path, "--mode", "ac", "--brief-file", str(tmp_path / "brief.txt"))
    out = tmp_path / "out"

    assert af._main(argv) == 0
    first = (out / "records.jsonl").read_text()
    (out / "provenance.json").write_text("old verdict")
    assert af._main(argv) == 0

    assert (out / "records.jsonl.prev1").read_text() == first
    assert (out / "provenance.json.prev1").read_text() == "old verdict"
    rows = af.load_records(out / "records.jsonl")
    assert [(r.variant, r.brief_tokens) for r in rows] == [("A", 0), ("C", 10), ("C", 10), ("A", 0)]
    assert json.loads((out / "summary.json").read_text())["treatment"] == "C"


def test_run_variant_records_a_red_baseline_and_disables_the_gate(monkeypatch, tmp_path: Path):
    calls = _stub_agent(monkeypatch, tmp_path / "home", red_gate=True)
    (tmp_path / "repo").mkdir()
    study = af.Study(
        task_prompt="task",
        n=1,
        model="m",
        artifact_dir=tmp_path / "art",
        test_cmd=["gate"],
        reset_repo=False,
    )

    record = af.run_variant(
        af.Cell(variant="A", run_index=0, repo_dir=tmp_path / "repo", baseline_failed=True), study
    )

    assert record.baseline_failed and not record.test_regression
    assert [c[0] for c in calls] == ["claude"]


@pytest.mark.parametrize(
    "extra",
    [
        (),
        ("--mode", "ac"),
        ("--mode", "ac", "--brief-file", "no-such-brief.txt"),
        ("--repo-b", "repo", "--file-map", "no-such-map.json"),
        ("--mode", "ac", "--brief-file", "brief.txt", "--task-file", "no-such-task.md"),
    ],
)
def test_main_leaves_the_old_ledger_alone_when_it_cannot_start(monkeypatch, tmp_path, extra):
    calls = _stub_agent(monkeypatch, tmp_path / "home")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "brief.txt").write_text("brief", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    (out / "records.jsonl").write_text("old\n", encoding="utf-8")

    try:
        code = af._main(_live_argv(tmp_path, *extra))
    except FileNotFoundError:
        code = None

    assert code != 0
    assert [p.name for p in out.iterdir()] == ["records.jsonl"]
    assert (out / "records.jsonl").read_text(encoding="utf-8") == "old\n"
    assert calls == []
