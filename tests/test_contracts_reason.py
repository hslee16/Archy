"""A contract derived from an `archy.yaml` `forbid` rule carries the rule's
`reason`, on the CLI text, the CLI JSON and the MCP payload (#1796)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import run_contracts
from archy.contracts_spellings import with_reasons
from archy.layers_config import load_config
from archy.layers_models import ForbidRule
from archy.mcp_runs_contracts import run_contracts as mcp_run_contracts

pytestmark = pytest.mark.filterwarnings("ignore:deriving transitive contracts")

WHY = "the store is swapped out in tests"
LAYERS = "layers:\n" + "".join(
    f"  {layer}: {{modules: [pkg.{part}.**]}}\n"
    for layer, part in [("hi", "a"), ("lo", "b"), ("far", "c")]
)


def _project(tmp_path: Path, forbid: str) -> Path:
    """`pkg.a` imports `pkg.b` and nothing imports `pkg.c`."""
    sources = {"": "", "/a": "import pkg.b\n", "/b": "", "/c": ""}
    for name, source in sources.items():
        (tmp_path / f"pkg{name}").mkdir(parents=True, exist_ok=True)
        (tmp_path / f"pkg{name}" / "__init__.py").write_text(source, encoding="utf-8")
    (tmp_path / "archy.yaml").write_text(LAYERS + "forbid:\n" + forbid, encoding="utf-8")
    return tmp_path


BROKEN = f"  - {{from: hi, to: lo, reason: {WHY}}}\n"
KEPT = "  - {from: hi, to: far, reason: never needed}\n"
NO_REASON = "  - {from: hi, to: lo}\n"


def test_a_derived_contract_carries_its_rule_s_reason(tmp_path: Path):
    (contract,) = run_contracts(_project(tmp_path, BROKEN)).contracts
    assert (contract.kept, contract.model_dump()["reason"]) == (False, WHY)


def test_two_rules_of_one_name_each_keep_their_own_reason(tmp_path: Path):
    """Both contracts are called "hi layer must not reach lo layer", so a lookup
    by name would give one reason to both."""
    twice = BROKEN + "  - {from: hi, to: lo, reason: a second one}\n"
    result = run_contracts(_project(tmp_path, twice + "  - {from: hi, to: far}\n"))
    assert [contract.reason for contract in result.contracts] == [WHY, "a second one", ""]


def test_a_contract_from_an_import_linter_config_has_no_reason(tmp_path: Path):
    project = _project(tmp_path, BROKEN)
    (project / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n[importlinter:contract:x]\nname = x\n"
        "type = forbidden\nsource_modules = pkg.a\nforbidden_modules = pkg.b\n",
        encoding="utf-8",
    )
    (contract,) = run_contracts(project).contracts
    assert (contract.kept, contract.reason) == (False, "")


@pytest.mark.parametrize("named", [[("hi", "far")], [("hi", "lo"), ("hi", "far")]])
def test_a_result_that_is_not_one_contract_per_rule_is_given_no_reason(tmp_path: Path, named):
    """Another name, or another count: the pairing is by position, so a reason
    could land on the wrong rule."""
    result = run_contracts(_project(tmp_path, NO_REASON))
    rules = [ForbidRule(from_layer=a, to_layer=b, reason=WHY) for a, b in named]
    assert with_reasons(result.contracts, rules) == result.contracts


@pytest.mark.parametrize("command", [["contracts"], ["check", "--contracts"]])
def test_the_text_shows_the_reason_under_a_broken_contract_only(tmp_path: Path, command):
    """Straight under the contract's own line, before the imports that break it."""
    project = _project(tmp_path, BROKEN + KEPT)
    shown = CliRunner().invoke(main, [*command, str(project)]).output
    head = "X  hi layer must not reach lo layer  [ForbiddenContract]\n"
    assert f"{head}    reason: {WHY}\n" in shown
    assert "never needed" not in shown


def test_a_broken_contract_without_a_reason_gets_no_reason_line(tmp_path: Path):
    shown = CliRunner().invoke(main, ["contracts", str(_project(tmp_path, NO_REASON))]).output
    assert "X  hi layer must not reach lo layer" in shown
    assert "reason:" not in shown


def test_the_reason_comes_from_the_config_the_run_used(tmp_path: Path):
    """One named with `--config`, somewhere else, and none in the project."""
    project = _project(tmp_path / "proj", BROKEN)
    named = tmp_path / "rules.yaml"
    (project / "archy.yaml").rename(named)
    shown = CliRunner().invoke(main, ["check", "--contracts", str(project), "--config", str(named)])
    assert f"    reason: {WHY}\n" in shown.output


def test_a_config_that_went_away_under_the_run_costs_the_reasons_only(tmp_path: Path, monkeypatch):
    project = _project(tmp_path, BROKEN)

    def gone(path, **_):
        raise OSError("no such file")

    def read_once(path, **given):
        monkeypatch.setattr("archy.contracts.load_config", gone)
        return load_config(path, **given)

    monkeypatch.setattr("archy.contracts.load_config", read_once)
    (contract,) = run_contracts(project).contracts
    assert (contract.kept, contract.reason) == (False, "")


@pytest.mark.parametrize(
    ("command", "inside"), [(["contracts"], None), (["check", "--contracts"], "contracts")]
)
def test_the_json_carries_the_reason(tmp_path: Path, command, inside):
    project = _project(tmp_path, BROKEN + KEPT)
    done = CliRunner().invoke(main, [*command, str(project), "--format", "json"])
    payload = json.loads(done.stdout)
    contracts = (payload[inside] if inside else payload)["contracts"]
    assert [contract["reason"] for contract in contracts] == [WHY, "never needed"]


def test_the_mcp_payload_carries_the_reason_as_sent(tmp_path: Path):
    sent = mcp_run_contracts(_project(tmp_path, BROKEN), config_filename=None).model_dump()
    assert [contract["reason"] for contract in sent["contracts"]] == [WHY]
