"""`external: true`: a layer that means every third-party package (#1943)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers import LayerConfigError, load_config
from archy.mcp_runs_check import run_check

_CONFIG = (
    "layers:\n"
    "  domain: {modules: ['app.domain.**']}\n"
    "  allowed: {modules: ['typing_extensions']}\n"
    "  third_party: {external: true}\n"
    "forbid:\n"
    "  - {from: domain, to: third_party, reason: framework-free}\n"
)
_ALLOWED = "import json\nimport typing_extensions\nimport __future__\n"


def _project(root: Path, source: str, config: str = _CONFIG) -> Path:
    (root / "app" / "domain").mkdir(parents=True, exist_ok=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "domain" / "__init__.py").write_text("")
    (root / "app" / "domain" / "order.py").write_text(source)
    (root / "archy.yaml").write_text(config)
    return root


def _invoke(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, list(args))
    return result.exit_code, result.output


def test_every_third_party_import_is_refused_and_nothing_else(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED + "import sqlalchemy\nfrom httpx import get\n")
    code, output = _invoke("check", str(project), "--format", "json")
    payload = json.loads(output)
    assert code == 1
    assert [v["target"] for v in payload["violations"]] == ["httpx", "sqlalchemy"]
    assert payload["coverage"]["layer_sizes"]["third_party"] == 2

    wire = run_check(project, config_path=None).model_dump()
    assert [v["target"] for v in wire["violations"]] == ["httpx", "sqlalchemy"]


def test_the_stdlib_and_names_another_layer_claims_pass(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED)
    code, output = _invoke("check", str(project))
    assert code == 0, output


@pytest.mark.import_linter
def test_derived_contracts_follow_an_open_layer_transitively(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED + "from app import helper\n")
    (project / "app" / "helper.py").write_text("import httpx\n")
    assert _invoke("check", str(project))[0] == 0
    code, output = _invoke("contracts", str(project))
    assert code == 1, output
    assert "httpx" in output


@pytest.mark.import_linter
def test_contracts_with_nothing_third_party_to_forbid(tmp_path: Path):
    """Nothing third-party is imported, so no path can reach one."""
    project = _project(tmp_path, "import json\n")
    code, output = _invoke("contracts", str(project))
    assert code == 0, output


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ("layers:\n  t: {external: false}\n", "external: true"),
        ("layers:\n  t: {external: true, modules: ['a']}\n", "not both"),
        ("layers:\n  a: {external: true}\n  b: {external: true}\n", "only one layer"),
        (
            "layers:\n  t: {external: true}\n  d: {modules: ['app.**']}\n"
            "forbid:\n  - {from: t, to: d}\n",
            "cannot be the source",
        ),
    ],
)
def test_an_open_layer_that_could_not_work_is_refused(tmp_path: Path, config: str, message: str):
    (tmp_path / "archy.yaml").write_text(config)
    with pytest.raises(LayerConfigError, match=message):
        load_config(tmp_path / "archy.yaml", scan_root=tmp_path)


@pytest.mark.parametrize(
    "changed",
    [
        _CONFIG.replace("{external: true}", "{modules: ['sqlalchemy']}"),
        _CONFIG.replace("  third_party: {external: true}\n", "").split("forbid:")[0],
    ],
)
def test_dropping_the_open_layer_is_a_weakened_rule(tmp_path: Path, changed: str):
    project = _project(tmp_path, _ALLOWED)
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    strict = ("diff", str(project), "--strict", "--baseline", baseline)
    assert _invoke(*strict)[0] == 0
    (project / "archy.yaml").write_text(changed)
    code, output = _invoke(*strict)
    assert code == 1, output
    assert "third_party" in output


def test_a_baselined_violation_is_still_governed(tmp_path: Path):
    """The open layer must be filled before asking whether a rule was dropped."""
    project = _project(tmp_path, "import httpx\n")
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    code, output = _invoke("diff", str(project), "--strict", "--baseline", baseline)
    assert code == 0, output


@pytest.mark.import_linter
def test_an_empty_source_layer_is_still_said(tmp_path: Path):
    config = _CONFIG.replace("app.domain.**", "app.*.nothing")
    project = _project(tmp_path, "import json\n", config)
    code, output = _invoke("contracts", str(project))
    assert code == 1, output


def test_running_as_a_script_and_typeshed_are_not_packages(tmp_path: Path):
    source = (
        "import __main__\nfrom typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from _typeshed import StrPath\n"
    )
    project = _project(tmp_path, source)
    code, output = _invoke("check", str(project))
    assert code == 0, output


def test_letting_a_package_through_another_layer_is_a_weakened_rule(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED)
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    strict = ("diff", str(project), "--strict", "--baseline", baseline)
    widened = _CONFIG.replace("['typing_extensions']", "['typing_extensions', 'requests']")
    _project(tmp_path, _ALLOWED + "import requests\n", widened)

    code, output = _invoke(*strict)

    assert code == 1, output
    assert "layer allowed pattern requests now allows requests" in output


def test_a_floating_pattern_claims_no_package(tmp_path: Path):
    """`**.redis` is about the project's own `infra.redis`, not the `redis` package."""
    config = _CONFIG.replace("['typing_extensions']", "['typing_extensions', '**.redis']")
    project = _project(tmp_path, _ALLOWED, config)
    (project / "app" / "redis.py").write_text("")
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    (project / "app" / "domain" / "order.py").write_text(_ALLOWED + "import redis\n")

    code, output = _invoke("check", str(project), "--format", "json")

    assert code == 1, output
    assert [v["target"] for v in json.loads(output)["violations"]] == ["redis"]
    assert _invoke("diff", str(project), "--strict", "--baseline", baseline)[0] == 1


def test_a_floating_pattern_added_later_is_not_an_allowance(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED)
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    widened = _CONFIG.replace("['typing_extensions']", "['typing_extensions', '**.redis']")
    (project / "archy.yaml").write_text(widened)

    code, output = _invoke("diff", str(project), "--strict", "--baseline", baseline)

    assert code == 0, output


def test_a_package_allowed_before_it_is_imported_is_a_weakened_rule(tmp_path: Path):
    """With `--since`, the ref already holds the pattern by the time of the import."""
    project = _project(tmp_path, _ALLOWED)
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    widened = _CONFIG.replace("['typing_extensions']", "['typing_extensions', 'requests.**']")
    (project / "archy.yaml").write_text(widened)

    code, output = _invoke("diff", str(project), "--strict", "--baseline", baseline)

    assert code == 1, output
    assert "now allows requests" in output


def test_adding_the_rule_and_its_allowances_together_is_not_a_weakening(tmp_path: Path):
    plain = "layers:\n  domain: {modules: ['app.domain.**']}\n"
    project = _project(tmp_path, "import yaml\n", plain)
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    (project / "archy.yaml").write_text(
        _CONFIG.replace("['typing_extensions']", "['typing_extensions', 'yaml']")
    )

    code, output = _invoke("diff", str(project), "--strict", "--baseline", baseline)

    assert code == 0, output


def test_a_new_internal_pattern_is_not_an_allowance(tmp_path: Path):
    project = _project(tmp_path, _ALLOWED)
    (project / "app" / "other.py").write_text("import yaml\n")
    baseline = str(project / "archy-baseline.json")
    assert _invoke("snapshot", str(project), "--findings-only", "--out", baseline)[0] == 0
    wider = _CONFIG.replace("['app.domain.**']", "['app.domain.**', 'app.other.**']")
    (project / "app" / "other.py").write_text("import json\n")
    (project / "archy.yaml").write_text(wider)

    code, output = _invoke("diff", str(project), "--strict", "--baseline", baseline)

    assert code == 0, output


def test_the_brief_says_the_layer_is_open(tmp_path: Path):
    from archy.mcp_runs_diff import run_snapshot

    project = _project(tmp_path, _ALLOWED)
    layers = {
        layer["name"]: layer
        for layer in run_snapshot(project).model_dump()["invariant_brief"]["layers"]
    }
    assert layers["third_party"]["external"] is True
    assert layers["domain"]["external"] is False
