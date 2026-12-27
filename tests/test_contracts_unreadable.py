"""An unreadable module must not take down the contracts scanner or its caller (#2017)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_contracts
from tests.mcp_helpers import _myapp_core_cli, _write_core_cli_forbid_config, call_tool


@pytest.fixture(params=["derived", "explicit"])
def project(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Path]:
    _myapp_core_cli(tmp_path, api="X = 1\n", runner="from myapp.core.api import X\n")
    _write_core_cli_forbid_config(tmp_path)
    if request.param == "explicit":
        (tmp_path / ".importlinter").write_text(
            "[importlinter]\nroot_package = myapp\n"
            "[importlinter:contract:layers]\nname = layers\ntype = forbidden\n"
            "source_modules = myapp.core\nforbidden_modules = myapp.cli\n"
        )
    source = tmp_path / "myapp/core/api.py"
    mode = source.stat().st_mode
    source.chmod(0)
    try:
        if os.access(source, os.R_OK):
            pytest.skip("permissions are not enforced for this user")
        yield tmp_path
    finally:
        source.chmod(mode)


def test_unreadable_contract_source_names_the_file_and_preserves_the_layer_check(project: Path):
    runner = CliRunner()
    result = runner.invoke(main, ["contracts", str(project)])
    assert result.exit_code == 2, result.output
    assert "api.py" in result.stderr and "Permission denied" in result.stderr
    assert "Traceback" not in result.stderr and "panicked" not in result.stderr

    check = runner.invoke(main, ["check", str(project), "--contracts", "--format", "json"])
    assert check.exit_code == 0, check.output
    payload = json.loads(check.stdout)
    assert "api.py" in payload["contracts"]["error"]
    assert not payload["transitive_checked"]


def test_mcp_refuses_unreadable_contract_source_and_keeps_serving(project: Path):
    with pytest.raises(ValueError, match=r"api\.py.*Permission denied") as refusal:
        run_contracts(project, config_filename=None)

    server = create_server()
    with pytest.raises(ToolError, match=r"api\.py.*Permission denied") as caught:
        call_tool(server, "archy_check", {"path": str(project), "contracts": True})
    assert str(refusal.value) in str(caught.value)
    _, wire = call_tool(server, "archy_check", {"path": str(project)})
    assert isinstance(wire, dict)
    assert wire["result"]["passed"] is True


@pytest.mark.parametrize("stage", ["build_graph", "create_report"])
def test_native_panic_is_a_refusal_at_either_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
):
    import grimp
    from importlinter.application import use_cases

    from archy import contracts

    _myapp_core_cli(tmp_path)
    _write_core_cli_forbid_config(tmp_path)
    panic = type("PanicException", (BaseException,), {"__module__": "pyo3_runtime"})

    def fail(*args: object, **kwargs: object) -> None:
        raise panic("scanner failed\nreading api.py")

    monkeypatch.setattr(grimp if stage == "build_graph" else use_cases, stage, fail)
    with pytest.raises(contracts.ContractsConfigError, match="scanner failed reading") as refusal:
        contracts.run_contracts(tmp_path)
    assert isinstance(refusal.value.__cause__, panic)
