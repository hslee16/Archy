"""`bench/run.py` and its report: every process is stubbed, nothing is cloned."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

# bench/ is not a package; append it, mirroring tests/test_agent_footprint.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import run  # ty: ignore[unresolved-import]  (added to sys.path above)
import run_report  # ty: ignore[unresolved-import]  (added to sys.path above)


def _row(name: str, overall: float = 0.5, loc: int = 1, **axes: float) -> dict:
    row: dict[str, object] = dict.fromkeys(
        (
            *("modules", "call_edge_count", "total_calls", "calls_per_edge", "function_count"),
            *("cc_mean", "cc_max", "propagation_cost", "raw_modularity"),
            "raw_modularity_weighted",
            *run_report.AXES,
        ),
        0.0,
    )
    row.update(name=name, sha="abc", overall=overall, edges=0, loc=loc, **axes)
    return row


@pytest.mark.parametrize(
    ("r", "redundant", "moderate"),
    [(0.49, False, False), (-0.5, False, True), (0.7, False, True), (-0.71, True, False)],
)
def test_gate_bands(r: float, redundant: bool, moderate: bool):
    corrs = [("a ↔ b", r)]

    assert bool(run_report.redundant_pairs(corrs)) is redundant
    assert bool(run_report.moderate_pairs(corrs)) is moderate


def test_report_sections_and_their_order():
    # modularity and acyclicity move together (r = +1); depth opposes them (r = -1).
    rows = [
        _row("big", loc=1, modularity=1, acyclicity=1, depth=3, raw_modularity_weighted=0.25),
        _row("small", loc=9, modularity=2, acyclicity=2, depth=2),
        _row("mid", loc=5, modularity=3, acyclicity=3, depth=1),
    ]

    report = run_report.render_report(rows, today="2000-01-02", vulture=True)

    assert [line for line in report.splitlines() if line.startswith("## ")] == [
        "## Score table",
        "## Pairwise Pearson correlations",
        "## Call-graph diagnostics",
        "## Call-density orthogonality to existing axes",
        "## Cyclomatic complexity diagnostics",
        "## CC orthogonality to existing axes",
        "## Call-weighted modularity diagnostic (v0.21)",
        "## Vulture findings",
        "## Axis-independence gate",
    ]
    assert "Captured 2000-01-02." in report
    assert "python bench/run.py --vulture`." in report
    assert "| modularity ↔ depth | -1.000 |" in report
    assert "**FAIL**: 3 axis pair(s)" in report
    assert "- `acyclicity ↔ depth`: `-1.000`" in report
    assert "| big | `abc` | +0.000 | +0.250 | +0.250 |" in report
    # Vulture rows are ordered by LOC, largest first.
    vulture = report.split("## Vulture findings")[1]
    assert vulture.index("| small |") < vulture.index("| mid |") < vulture.index("| big |")
    assert "Vulture" not in run_report.render_report(rows, today="d", vulture=False)


def _bench(monkeypatch, tmp_path: Path, scores: dict[str, float]) -> None:
    """A two-axis-independent corpus whose clones and scoring are all fakes."""
    monkeypatch.setattr(run, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results.md")
    monkeypatch.setattr(run, "WORKDIR", tmp_path / "cache")
    projects = [{"name": n, "sha": "abc", "repo": n, "src_dir": "src"} for n in scores]
    monkeypatch.setattr(run, "load_manifest", lambda: projects)

    def clone(proj):
        if proj["name"] == "noclone":
            raise subprocess.CalledProcessError(1, "git")
        if proj["name"] != "nosrc":
            (tmp_path / proj["name"] / "src").mkdir(parents=True, exist_ok=True)
        return tmp_path / proj["name"]

    def score(src: Path):
        name = src.parent.name
        if name == "noscore":
            raise subprocess.CalledProcessError(1, "archy")
        return {
            "overall": scores[name],
            "components": dict.fromkeys(run_report.AXES[:4], scores[name]),
            "inputs": {"module_count": 2, "edge_count": 1, "cycle_count": 0},
        }

    monkeypatch.setattr(run, "clone_or_update", clone)
    monkeypatch.setattr(run, "archy_score", score)


def test_main_skips_failures_sorts_by_score_and_fails_a_redundant_gate(
    monkeypatch, tmp_path: Path, capsys
):
    scores = {"low": 0.1, "noclone": 0, "nosrc": 0, "noscore": 0, "high": 0.9}
    _bench(monkeypatch, tmp_path, scores)
    monkeypatch.setattr(sys, "argv", ["run.py"])

    assert run.main() == 1

    report = (tmp_path / "results.md").read_text()
    assert report.index("| high |") < report.index("| low |")
    assert "noscore" not in report
    captured = capsys.readouterr()
    for message in ("CLONE/CHECKOUT FAILED", "SRC MISSING", "ARCHY FAILED", "GATE FAILED"):
        assert message in captured.err
    assert captured.out == ""


def test_main_to_stdout_passes_an_empty_gate_and_writes_no_file(
    monkeypatch, tmp_path: Path, capsys
):
    _bench(monkeypatch, tmp_path, {"only": 0.5})
    monkeypatch.setattr(run, "vulture_count", lambda src, conf: conf + 1)
    monkeypatch.setattr(sys, "argv", ["run.py", "--stdout", "--vulture"])

    # One project: every correlation is nan, which trips neither band.
    assert run.main() == 0

    out = capsys.readouterr().out
    assert "**PASS**" in out
    assert "| 61 | 91 |" in out
    assert not (tmp_path / "results.md").exists()
