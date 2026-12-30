"""Added imports can raise the score even when nothing uses them (#1909, #2105)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

_REASON = "Even unused imports can raise the score"


@pytest.fixture
def hub(tmp_path: Path) -> Path:
    init_git_repo(tmp_path)
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "hub.py").write_text("from pkg import a, b, c, d\n")
    for name in "abcd":
        (pkg / f"{name}.py").write_text("X = 1\n")
    git(tmp_path, "add", "pkg")
    git(tmp_path, "commit", "-qm", "hub and four leaves")
    return tmp_path


def _add_imports(root: Path) -> None:
    for name in "abc":
        (root / "pkg" / f"{name}.py").write_text("from pkg import d\nX = 1\n")


def _cli(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.stdout


def _wire(tool: str, path: Path, **kwargs) -> dict:
    _, payload = call_tool(create_server(), tool, {"path": str(path), **kwargs})
    assert payload is not None
    return payload.get("result", payload)


def _check_summary(payload: dict) -> None:
    assert payload["score_delta"]["overall"] == pytest.approx(0.1273, abs=0.0001)
    assert payload["score_delta"]["equality"] > 0.28
    summary = payload["summary"]
    assert _REASON in summary["headline"]
    assert not summary["top_improvements"]
    assert any(item["description"].startswith("depth") for item in summary["top_regressions"])


def test_simulate_reports_the_rise_but_does_not_recommend_the_imports(hub: Path):
    args = (
        "simulate",
        str(hub),
        "--add",
        "pkg.a:pkg.d",
        "--add",
        "pkg.b:pkg.d",
        "--add",
        "pkg.c:pkg.d",
    )
    text = _cli(*args)
    assert _REASON in text and "improved" not in text
    _check_summary(json.loads(_cli(*args, "--format", "json")))
    edges = [{"from": f"pkg.{name}", "to": "pkg.d"} for name in "abc"]
    _check_summary(_wire("archy_simulate", hub, add=edges))


def test_diff_recognizes_added_imports_from_a_saved_snapshot_and_a_ref(hub: Path):
    _cli("snapshot", str(hub))
    _add_imports(hub)
    args = ("diff", str(hub))
    text = _cli(*args)
    assert _REASON in text and "improved" not in text
    _check_summary(json.loads(_cli(*args, "--format", "json")))
    _check_summary(_wire("archy_diff", hub))
    strict = json.loads(_cli(*args, "--since", "HEAD", "--strict", "--format", "json"))
    assert strict["strict"]["passed"] is True
    _check_summary(strict)


def test_compare_to_explains_the_neutral_verdict_on_every_surface(hub: Path):
    _add_imports(hub)
    args = ("score", str(hub), "--compare-to", "HEAD", "--format")
    for fmt in ("text", "markdown"):
        text = _cli(*args, fmt)
        assert "+0.1273" in text and _REASON in text and "improved" not in text
    comparison = json.loads(_cli(*args, "json"))["comparison"]
    assert comparison["verdict"] == "rose"
    assert any(_REASON in note for note in comparison["notes"])
    assert _wire("archy_score", hub, compare_to="HEAD")["comparison"] == comparison


def test_older_snapshots_cannot_identify_an_addition_from_counts(hub: Path):
    _cli("snapshot", str(hub))
    path = hub / ".archy" / "baseline.json"
    old = json.loads(path.read_text())
    del old["internal_edges"]
    path.write_text(json.dumps(old))
    _add_imports(hub)

    report = json.loads(_cli("diff", str(hub), "--format", "json"))
    assert report["score_delta"]["overall"] > 0
    assert _REASON not in report["summary"]["headline"]
    assert report["summary"]["top_improvements"]


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("hub", "from pkg import a, b, c\n"),  # A net increase can hide a removal.
        ("a", "from pkg import d\nX = 1\nd.foo()\n"),
        ("a", "from pkg import d\nX = 1\ndef f():\n    return 1\n"),
    ],
)
def test_mixed_edits_keep_the_prior_verdict(hub: Path, name: str, body: str):
    _add_imports(hub)
    (hub / "pkg" / f"{name}.py").write_text(body)
    result = _wire("archy_score", hub, compare_to="HEAD")["comparison"]
    assert result["delta"]["overall"] > 0
    assert result["verdict"] == "improved"
    assert not any(_REASON in note for note in result["notes"])


def test_same_module_count_does_not_mean_the_same_modules(hub: Path):
    old = hub / "pkg" / "x.py"
    old.write_text("X = 1\n")
    _cli("snapshot", str(hub))
    old.rename(hub / "pkg" / "y.py")
    _add_imports(hub)
    result = _wire("archy_diff", hub)
    assert result["score_delta"]["overall"] > 0
    assert _REASON not in result["summary"]["headline"]
    assert result["summary"]["top_improvements"]
