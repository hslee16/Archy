"""A layer map alone is not a rule, even when it covers every import (#1226)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

import archy.mcp_runs_check as runs_check
from archy.cli import main
from archy.mcp import create_server
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check
from tests.mcp_helpers import call_tool


def _project(tmp_path: Path, rules: str) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    (src / "__init__.py").write_text("", encoding="utf-8")
    for name in ("a", "b", "c"):
        package = src / name
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
    (src / "a" / "m.py").write_text("from src.b import x\n", encoding="utf-8")
    (src / "b" / "x.py").write_text("x = 1\n", encoding="utf-8")
    (src / "c" / "n.py").write_text("import src.a.m\n", encoding="utf-8")
    (tmp_path / "archy.yaml").write_text(
        "layers:\n"
        "  a: {modules: [src.a.**]}\n"
        "  b: {modules: [src.b.**]}\n"
        "  c: {modules: [src.c.**]}\n" + rules,
        encoding="utf-8",
    )
    return tmp_path


@pytest.mark.parametrize("rules", ["", "forbid: []\n"], ids=["omitted", "empty-forbid"])
def test_check_text_names_zero_rules(tmp_path: Path, rules: str) -> None:
    project = _project(tmp_path, rules)
    result = CliRunner().invoke(main, ["check", str(project)])

    assert result.exit_code == 0, result.output
    assert "2 of 2 internal edges (100%)" in result.output
    headline = result.output.splitlines()[0]
    assert "No layer violations, but no rule is declared" in headline
    assert "so no rule here can fire" in headline


@pytest.mark.parametrize("rules", ["", "forbid: []\n"], ids=["omitted", "empty-forbid"])
def test_check_json_names_zero_rules(tmp_path: Path, rules: str) -> None:
    project = _project(tmp_path, rules)
    result = CliRunner().invoke(main, ["check", str(project), "--format", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["coverage"]["edges_governed"] == payload["coverage"]["edges_total"] == 2
    assert payload["transitive_checked"] is False
    assert payload["transitive_unverified_reason"] == (
        "no rule is declared, so no rule here can fire."
    )


@pytest.mark.parametrize("rules", ["", "forbid: []\n"], ids=["omitted", "empty-forbid"])
def test_check_mcp_names_zero_rules(tmp_path: Path, rules: str) -> None:
    payload = run_check(_project(tmp_path, rules), config_path=None)

    assert isinstance(payload, CheckPayload)
    wire = payload.model_dump()
    assert wire["coverage"]["edges_governed"] == wire["coverage"]["edges_total"] == 2
    assert wire["passed"] is True
    assert wire["transitive_checked"] is False
    assert wire["transitive_unverified_reason"] == (
        "no rule is declared, so no rule here can fire."
    )


@pytest.mark.parametrize("contracts", [False, True])
@pytest.mark.parametrize("unavailable", [False, True])
def test_check_tool_names_zero_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contracts: bool, unavailable: bool
) -> None:
    import archy.contracts

    def missing(*args, **kwargs):
        raise archy.contracts.ContractsNotAvailable("import-linter is not installed")

    if unavailable:
        monkeypatch.setattr(archy.contracts, "run_contracts", missing)
    _, structured = call_tool(
        create_server(),
        "archy_check",
        {"path": str(_project(tmp_path, "")), "contracts": contracts},
    )
    assert isinstance(structured, dict)
    assert structured["result"]["transitive_unverified_reason"].startswith(
        "no rule is declared, so no rule here can fire."
    )
    if contracts:
        detail = "import-linter is not installed" if unavailable else "no contracts defined"
        assert detail in structured["result"]["transitive_unverified_reason"]


@pytest.mark.parametrize(
    "rules",
    [
        "forbid:\n  - {from: b, to: c}\n",
        "required:\n  - {source: src.c.n, must_reach: src.a.m}\n",
        "sdp: {enabled: true}\n",
        "min_layers_present: 3\n",
        "min_layers_present: 0\n",
    ],
    ids=["forbid", "required", "sdp", "presence", "zero-presence"],
)
def test_check_with_a_rule_keeps_normal_verdict(tmp_path: Path, rules: str) -> None:
    project = _project(tmp_path, rules)
    text = CliRunner().invoke(main, ["check", str(project)])
    assert text.exit_code == 0, text.output
    assert text.output.splitlines()[0].startswith("# No layer violations (config:")
    assert "no rule is declared" not in text.output

    result = CliRunner().invoke(main, ["check", str(project), "--format", "json"])
    assert result.exit_code == 0, result.output
    assert "no rule is declared" not in (
        json.loads(result.output)["transitive_unverified_reason"] or ""
    )

    payload = run_check(project, config_path=None)
    assert isinstance(payload, CheckPayload)
    assert "no rule is declared" not in (payload.model_dump()["transitive_unverified_reason"] or "")


def test_check_json_zero_rules_names_a_contracts_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import archy.contracts

    def broken(*args, **kwargs):
        raise archy.contracts.ContractsConfigError("broken contracts config")

    monkeypatch.setattr(archy.contracts, "run_contracts", broken)
    project = _project(tmp_path, "")
    result = CliRunner().invoke(main, ["check", str(project), "--format", "json", "--contracts"])

    reason = json.loads(result.stdout)["transitive_unverified_reason"]
    assert reason.startswith("no rule is declared, so no rule here can fire.")
    assert "broken contracts config" in reason


def test_check_tool_judges_the_config_it_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit to archy.yaml after the scan must not change the verdict on it."""
    project = _project(tmp_path, "")
    real = runs_check._build_graph

    def run_then_edit(*args, **kwargs):
        out = real(*args, **kwargs)
        config = project / "archy.yaml"
        config.write_text(config.read_text() + "forbid:\n  - {from: b, to: c}\n")
        return out

    monkeypatch.setattr(runs_check, "_build_graph", run_then_edit)
    _, structured = call_tool(
        create_server(), "archy_check", {"path": str(project), "contracts": True}
    )
    assert isinstance(structured, dict)
    assert structured["result"]["transitive_unverified_reason"].startswith(
        "no rule is declared, so no rule here can fire."
    )
