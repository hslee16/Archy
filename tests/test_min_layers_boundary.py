"""`min_layers_present` is a floor: meeting it exactly passes, on every surface (#805)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs_check import run_check


def _two_populated_layers_of_three(root: Path, floor: int) -> Path:
    for layer in ("ui", "core"):
        (root / "app" / layer).mkdir(parents=True)
        (root / "app" / layer / "x.py").write_text("X = 1\n")
    (root / "app" / "__init__.py").write_text("")
    for layer in ("ui", "core"):
        (root / "app" / layer / "__init__.py").write_text("")
    (root / "archy.yaml").write_text(
        f"min_layers_present: {floor}\n"
        "layers:\n  ui: {modules: [app.ui.**]}\n  core: {modules: [app.core.**]}\n"
        "  ghost: {modules: [app.ghost.**]}\n"  # declared, matches nothing: floor 3 is legal
    )
    return root


@pytest.mark.parametrize(
    ("floor", "passes"),
    [(1, True), (2, True), (3, False)],
    ids=["below the floor", "exactly on the floor", "above what is present"],
)
def test_the_floor_is_inclusive_on_mcp_and_cli_alike(tmp_path: Path, floor: int, passes: bool):
    root = _two_populated_layers_of_three(tmp_path, floor)
    payload = run_check(root, config_path=None)
    assert isinstance(payload, CheckPayload)
    dumped = payload.model_dump()
    assert dumped["coverage"]["layers_present"] == 2  # the fixture sits on the boundary
    assert dumped["passed"] is passes
    assert dumped["presence_fails"] is not passes
    cli = CliRunner().invoke(main, ["check", str(root)])
    assert (cli.exit_code == 0) is passes, cli.output
