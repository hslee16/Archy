"""A module a layer names keeps that layer when it is moved (#1918)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs_diff import run_simulate
from archy.simulate import EdgeSpec

CONFIG = """layers:
  web:
    modules: ['shop.web.**']
  core:
    modules: ['shop.core.**']
  util:
    modules: ['{util}']
forbid:
  - from: util
    to: core
"""


def _project(root: Path, util: str) -> None:
    for rel, text in {
        "shop/__init__.py": "",
        "shop/core/__init__.py": "",
        "shop/core/models.py": "class Model: pass\n",
        "shop/util.py": "from shop.core import models\n",
        "shop/web/__init__.py": "",
        "shop/web/views.py": "import shop.util\n",
        "archy.yaml": CONFIG.format(util=util),
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _moved(root: Path, source: str, target: str):
    move = [EdgeSpec.model_validate({"from": source, "to": target})]
    return run_simulate(root, add=[], remove=[], move=move)


@pytest.mark.parametrize("util", ["shop.util", "shop.util.**"])
def test_a_named_module_keeps_its_layer_and_the_pattern_is_listed(tmp_path: Path, util: str):
    _project(tmp_path, util)

    report = _moved(tmp_path, "shop.util", "shop.helpers")

    dumped = report.model_dump()
    # The same import under a new name is the same violation: it is still there.
    assert not dumped["violations"]["resolved"]
    assert not dumped["violations"]["added"]
    assert dumped["applied"]["coverage"] == "partial"
    [site] = dumped["applied"]["moves"][0]["unresolved"]
    assert (site["module"], site["line"]) == ("shop.util", 0)
    assert site["reason"] == "archy.yaml layer `util` names the module by its old name"


def test_the_text_output_names_the_layer(tmp_path: Path):
    _project(tmp_path, "shop.util")

    result = CliRunner().invoke(
        main, ["simulate", str(tmp_path), "--move", "shop.util:shop.helpers"]
    )

    assert result.exit_code == 0, result.output
    assert "layer `util` names the module" in result.output


def test_a_move_to_another_location_takes_the_layer_found_there(tmp_path: Path):
    _project(tmp_path, "shop.util")

    report = _moved(tmp_path, "shop.util", "shop.core.util")

    assert report.violations.added == ()
    assert [v.source for v in report.violations.resolved] == ["shop.util"]
    assert report.applied.coverage == "complete"


def test_leaving_a_location_pattern_leaves_the_layer(tmp_path: Path):
    """`shop.core.**` names a place, so a module moved out of it is out of `core`."""
    _project(tmp_path, "shop.util")

    report = _moved(tmp_path, "shop.core.models", "shop.models")

    assert report.violations.added == ()
    assert [v.target for v in report.violations.resolved] == ["shop.core.models"]
    assert report.applied.coverage == "complete"


def test_a_moved_package_keeps_the_layer_its_own_pattern_gives_it(tmp_path: Path):
    _project(tmp_path, "shop.util")

    report = _moved(tmp_path, "shop.core", "shop.kernel")

    assert report.violations.resolved == report.violations.added == ()
    assert report.applied.coverage == "partial"


def test_a_pattern_for_the_children_of_a_moved_package_is_carried_once(tmp_path: Path):
    _project(tmp_path, "shop.util.*")
    (tmp_path / "shop" / "util.py").unlink()
    (tmp_path / "shop" / "util").mkdir()
    (tmp_path / "shop" / "util" / "__init__.py").write_text("")
    for name in ("one", "two"):
        (tmp_path / "shop" / "util" / f"{name}.py").write_text("from shop.core import models\n")

    report = _moved(tmp_path, "shop.util", "shop.helpers")

    assert report.violations.resolved == report.violations.added == ()
    reasons = [site.reason for site in report.applied.moves[0].unresolved]
    assert reasons == ["archy.yaml layer `util` names the module by its old name"]


def test_a_floating_pattern_selects_by_location_and_is_not_carried(tmp_path: Path):
    _project(tmp_path, "**.util")

    report = _moved(tmp_path, "shop.util", "shop.helpers")

    assert [v.source for v in report.violations.resolved] == ["shop.util"]
    assert report.applied.coverage == "complete"
