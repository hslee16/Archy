from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _artifacts  # ty: ignore[unresolved-import]  (added to sys.path above)
import coupling_sweep  # ty: ignore[unresolved-import]
import diff_duplicates_run  # ty: ignore[unresolved-import]
import duplicates_cochange_sweep  # ty: ignore[unresolved-import]
import duplicates_sweep  # ty: ignore[unresolved-import]
import hotspots_sweep  # ty: ignore[unresolved-import]
import mirror_precision  # ty: ignore[unresolved-import]
import near_duplicates_sweep  # ty: ignore[unresolved-import]
import orphan_modules_precision  # ty: ignore[unresolved-import]
import reach_asymmetry_precision  # ty: ignore[unresolved-import]
from _artifacts import refuse_artifacts  # ty: ignore[unresolved-import]

PROJECTS = [{"name": f"p{i}", "sha": f"s{i}"} for i in range(4)]


def test_a_zero_canary_is_refused() -> None:
    with pytest.raises(SystemExit, match="canary fired zero times"):
        refuse_artifacts(units=5, canary_fired=0, per_project={})


def test_a_metric_identical_in_four_projects_is_refused() -> None:
    with pytest.raises(SystemExit, match=r"precision is 0\.0 in all 4 projects"):
        refuse_artifacts(units=4, canary_fired=1, per_project={"precision": [0.0] * 4})


def test_zero_units_is_refused_and_every_reason_is_named() -> None:
    with pytest.raises(SystemExit) as refusal:
        refuse_artifacts(units=0, canary_fired=0, per_project={"m": [7] * 4})
    for reason in ("unit count is zero", "canary fired zero times", "m is 7 in all 4"):
        assert reason in str(refusal.value)


def test_three_identical_projects_or_one_different_value_passes() -> None:
    refuse_artifacts(
        units=1,
        canary_fired=None,
        per_project={"three": [0, 0, 0], "varied": [0, 0, 0, 0, 1]},
    )


def _calls_the_helper(path: Path) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "refuse_artifacts"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
    )


def test_every_harness_calls_the_helper_or_is_exempt() -> None:
    harnesses = {
        p.name: _calls_the_helper(p)
        for pattern in ("*_precision.py", "*_sweep.py", "*_run.py")
        for p in Path(_artifacts.__file__).parent.glob(pattern)
    }
    assert {name for name, calls in harnesses.items() if not calls} == set(_artifacts.EXEMPT)


def _hotspot_row(i: int, same: bool) -> dict:
    j = 1.0 if same else i / 10
    return {
        "name": f"p{i}",
        "sha": "s",
        "top_full": 20,
        "top_12mo": 20,
        "top_6mo": 20,
        "j_full_12mo": j,
        "j_full_6mo": j,
        "j_12mo_6mo": 1.0,
        "stale_full_count": 0,
        "stale_full_frac": 0.0,
    }


def _coupling_row(i: int, same: bool) -> dict:
    total = 0 if same else i
    cell = {"total": total, "src_src": 0, "src_test": 0, "test_test": 0}
    return {"name": f"p{i}", "sha": "s", "cells": dict.fromkeys(coupling_sweep.GRID, cell)}


def _cochange_row(i: int, same: bool) -> dict:
    demoted = 0 if same else i
    return {
        "name": f"p{i}",
        "primary_before": 10 + i,
        "primary_after": 10 + i - demoted,
        "demoted": demoted,
        "demoted_source": 0,
    }


def _duplicates_row(i: int, same: bool) -> dict:
    value = 0 if same else i
    cells = {
        f"{kind}_{t}": value for kind in ("groups", "dupfns") for t in duplicates_sweep.THRESHOLDS
    }
    return {"name": f"p{i}", "sha": "s", **cells}


def _near_row(i: int, same: bool) -> dict:
    cell = {"count": 0 if same else i, "secs": 0.0}
    return {
        "name": f"p{i}",
        "modules": 5 + i,
        **dict.fromkeys(near_duplicates_sweep.THRESHOLDS, cell),
    }


@pytest.mark.parametrize(
    ("module", "step", "make_row"),
    [
        (coupling_sweep, "_sweep_project", _coupling_row),
        (duplicates_cochange_sweep, "_sweep_project", _cochange_row),
        (duplicates_sweep, "_sweep_project", _duplicates_row),
        (hotspots_sweep, "_sweep_project", _hotspot_row),
        (near_duplicates_sweep, "_sweep_rows", _near_row),
    ],
)
@pytest.mark.parametrize("same", [True, False])
def test_a_sweep_writes_only_a_result_that_varies(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, module, step, make_row, same: bool
) -> None:
    rows = [make_row(i, same) for i in range(4)]
    if step == "_sweep_rows":
        monkeypatch.setattr(module, step, lambda: rows)
    else:
        monkeypatch.setattr(module, step, lambda proj: rows[int(proj["name"][1:])])
        monkeypatch.setattr(module, "load_manifest", lambda: PROJECTS)
    result = tmp_path / "result.md"
    monkeypatch.setattr(module, "RESULTS", result)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", [module.__name__])

    if same:
        with pytest.raises(SystemExit, match="in all 4 projects"):
            module.main()
    else:
        assert module.main() == 0
    assert result.exists() is not same


def test_the_mirror_report_refuses_zero_firings(tmp_path: Path) -> None:
    result = tmp_path / "mirror.json"
    with pytest.raises(SystemExit, match="unit count is zero"):
        mirror_precision._report([], result)
    assert not result.exists()


@pytest.mark.parametrize("fired", [0, 1])
def test_the_reach_summary_needs_a_scorable_firing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fired: int
) -> None:
    row = {"project": "p", "status": "ok", "fired": [{"verdict": "tp"}] * fired}
    monkeypatch.setattr(reach_asymmetry_precision, "_canary", lambda: True)
    monkeypatch.setattr(reach_asymmetry_precision, "_sweep", lambda projects: None)
    monkeypatch.setattr(reach_asymmetry_precision, "_done", lambda: {"p": row})
    monkeypatch.setattr(sys, "argv", ["reach"])

    if fired:
        assert reach_asymmetry_precision.main() == 0
        assert '"precision": 1.0' in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match="unit count is zero"):
            reach_asymmetry_precision.main()
        assert "precision" not in capsys.readouterr().out


def test_the_reach_summary_refuses_the_same_firing_count_everywhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = {
        f"p{i}": {"project": f"p{i}", "status": "ok", "fired": [{"verdict": "tp"}]}
        for i in range(4)
    }
    monkeypatch.setattr(reach_asymmetry_precision, "_canary", lambda: True)
    monkeypatch.setattr(reach_asymmetry_precision, "_sweep", lambda projects: None)
    monkeypatch.setattr(reach_asymmetry_precision, "_done", lambda: rows)
    monkeypatch.setattr(sys, "argv", ["reach"])
    with pytest.raises(SystemExit, match="firings is 1 in all 4 projects"):
        reach_asymmetry_precision.main()


def _write_orphan_rows(data: Path, modules: list[int]) -> None:
    rows = [
        orphan_modules_precision.ProjectRow(project=f"p{i}", status="ok", modules=n)
        for i, n in enumerate(modules)
    ]
    (data / "projects.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in rows))


def test_the_orphan_report_refuses_identical_projects_before_the_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_orphan_rows(tmp_path, [1, 1, 1, 1])
    monkeypatch.setattr(orphan_modules_precision, "DATA", tmp_path)
    with pytest.raises(SystemExit, match="modules is 1 in all 4 projects"):
        orphan_modules_precision.cmd_report()
    out = capsys.readouterr().out
    assert "p3" in out
    assert "VERDICT" not in out


def test_the_orphan_sample_refuses_to_write_an_empty_sheet(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_orphan_rows(tmp_path, [3])
    monkeypatch.setattr(orphan_modules_precision, "DATA", tmp_path)
    with pytest.raises(SystemExit, match="unit count is zero"):
        orphan_modules_precision.cmd_sample()
    assert not (tmp_path / "sample.json").exists()


def test_the_diff_duplicates_summary_needs_a_measured_pr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"key": "1", "status": "ok", "dropped": "gone: x"}) + "\n")
    with pytest.raises(SystemExit, match="unit count is zero"):
        diff_duplicates_run.main(["--summary", str(ledger)])
    assert capsys.readouterr().out == ""
