"""A score change under the noise threshold is in neither summary list (#1717).

The surface tests raise the threshold over a small fixture's changes instead of
building a tree large enough to move a score by less than `NOISE`; the boundary
tests below pin the real value.
"""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import CycleSetDiff, DiffReport, ScoreDelta, ViolationSetDiff
from archy.diff_summary import summarize_diff
from archy.mcp import create_server
from archy.score_compare_models import NOISE
from tests.mcp_helpers import call_tool

_MODULES = 20
_RAISED = 0.5


@pytest.fixture
def raised_noise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("archy.score_compare_models.NOISE", _RAISED)


def _project(root: Path) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    for name in ("__init__", "base", "other"):
        (pkg / f"{name}.py").write_text("")
    for i in range(_MODULES):
        other = "from pkg import other\n" if i % 2 else ""
        (pkg / f"m{i}.py").write_text("from pkg import base\n" + other)
    return root


def _drop_the_import(root: Path) -> None:
    (root / "pkg" / "m1.py").write_text("from pkg import base\n")


def _cli(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def _assert_under_noise(delta: dict[str, float]) -> None:
    """The fixture still has a change to leave out, in each direction."""
    assert 0 < delta["modularity"] <= _RAISED
    assert -_RAISED <= delta["equality"] < 0


def _assert_no_entries(summary: dict) -> None:
    assert summary["top_regressions"] in ([], ())
    assert summary["top_improvements"] in ([], ())


def _assert_text_lists_nothing(text: str) -> None:
    assert "# summary: overall" in text
    assert "## top regressions" not in text
    assert "## top improvements" not in text


def test_cli_simulate_leaves_noise_out_of_text_and_json(tmp_path: Path, raised_noise: None):
    args = ("simulate", str(_project(tmp_path)), "--remove", "pkg.m1:pkg.other")

    payload = json.loads(_cli(*args, "--format", "json"))

    _assert_under_noise(payload["score_delta"])
    _assert_no_entries(payload["summary"])
    _assert_text_lists_nothing(_cli(*args))


def test_cli_diff_leaves_noise_out_of_text_and_json(tmp_path: Path, raised_noise: None):
    root = _project(tmp_path)
    _cli("snapshot", str(root))
    _drop_the_import(root)

    payload = json.loads(_cli("diff", str(root), "--format", "json"))

    _assert_under_noise(payload["score_delta"])
    _assert_no_entries(payload["summary"])
    _assert_text_lists_nothing(_cli("diff", str(root)))


def test_mcp_simulate_payload_leaves_noise_out(tmp_path: Path, raised_noise: None):
    args = {
        "path": str(_project(tmp_path)),
        "remove": [{"from": "pkg.m1", "to": "pkg.other"}],
    }

    _, wire = call_tool(create_server(), "archy_simulate", args)
    assert wire is not None

    _assert_under_noise(wire["score_delta"])
    _assert_no_entries(wire["summary"])


def test_mcp_diff_payload_leaves_noise_out(tmp_path: Path, raised_noise: None):
    root = _project(tmp_path)
    server = create_server()
    call_tool(server, "archy_snapshot", {"path": str(root)})
    _drop_the_import(root)

    _, payload = call_tool(server, "archy_diff", {"path": str(root)})
    assert payload is not None
    wire = payload.get("result", payload)

    _assert_under_noise(wire["score_delta"])
    _assert_no_entries(wire["summary"])


@pytest.mark.parametrize(
    ("delta", "regressions", "improvements"),
    [
        (NOISE, 0, 0),
        (-NOISE, 0, 0),
        # The first change past the threshold on each side is still listed.
        (NOISE * 1.01, 0, 1),
        (-NOISE * 1.01, 1, 0),
    ],
)
def test_the_threshold_itself_is_noise(delta: float, regressions: int, improvements: int):
    axes = dict.fromkeys(ScoreDelta.model_fields, 0.0)
    report = DiffReport(
        score_delta=ScoreDelta(**{**axes, "equality": delta}),
        cycles=CycleSetDiff(),
        violations=ViolationSetDiff(),
    )

    wire = summarize_diff(report, nx.DiGraph()).model_dump()

    assert len(wire["top_regressions"]) == regressions
    assert len(wire["top_improvements"]) == improvements


@pytest.mark.parametrize(("depth", "noted"), [(NOISE, False), (NOISE * 1.01, True)])
def test_the_new_cycle_depth_note_ignores_a_noise_rise(depth: float, noted: bool):
    """The note explains a depth gain, so it goes when there is no gain to list."""
    axes = dict.fromkeys(ScoreDelta.model_fields, 0.0)
    report = DiffReport.model_validate(
        {
            "score_delta": ScoreDelta(**{**axes, "depth": depth}),
            "cycles": {"added": [{"modules": ["a", "b"], "edges": []}], "resolved": []},
            "violations": ViolationSetDiff(),
        }
    )

    headline = summarize_diff(report, nx.DiGraph()).model_dump()["headline"]

    assert ("not a real gain" in headline) is noted


@pytest.mark.parametrize(
    ("overall", "shown"),
    [(-0.0002, "+0.000"), (-NOISE, "+0.000"), (-NOISE * 1.01, "-0.001"), (NOISE * 1.01, "+0.001")],
)
def test_the_headline_shows_a_noise_change_as_unchanged(overall: float, shown: str):
    """Agents are told to investigate a headline that shows `overall -...` (#1731)."""
    axes = dict.fromkeys(ScoreDelta.model_fields, 0.0)
    report = DiffReport(
        score_delta=ScoreDelta(**{**axes, "overall": overall}),
        cycles=CycleSetDiff(),
        violations=ViolationSetDiff(),
    )

    assert summarize_diff(report, nx.DiGraph()).headline == f"overall {shown}"
