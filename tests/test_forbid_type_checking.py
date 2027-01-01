"""Type-only imports and `forbid` rules: the label and the opt-out key (#1942)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers import load_config
from archy.mcp_runs_check import run_check

KEY = "forbid_exclude_type_checking_imports"

_TYPE_ONLY = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import infra.db\n"


def _project(root: Path, *, key: bool, runtime: bool = False) -> Path:
    for package in ("domain", "mid", "infra"):
        (root / package).mkdir(parents=True, exist_ok=True)
        (root / package / "__init__.py").write_text("")
    (root / "infra" / "db.py").write_text("")
    (root / "domain" / "typed.py").write_text(_TYPE_ONLY)
    if runtime:
        (root / "domain" / "live.py").write_text("import infra.db\n")
    (root / "archy.yaml").write_text(
        "layers:\n  domain: {modules: ['domain.**']}\n  infra: {modules: ['infra.**']}\n"
        "  mid: {modules: ['mid.**']}\n"
        "forbid:\n  - {from: domain, to: infra}\n" + (f"{KEY}: true\n" if key else "")
    )
    return root


def _check(project: Path, *extra: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, ["check", str(project), *extra])
    return result.exit_code, result.output


def test_a_type_only_violation_is_labelled_on_every_surface(tmp_path: Path):
    project = _project(tmp_path, key=False, runtime=True)

    code, text = _check(project)
    assert code == 1
    assert "domain.typed -> infra.db  (line: 3)  (TYPE_CHECKING only)" in text
    live = next(line for line in text.splitlines() if "domain.live -> infra.db" in line)
    assert "TYPE_CHECKING" not in live

    payload = json.loads(_check(project, "--format", "json")[1])
    labels = {v["source"]: v["type_checking_only"] for v in payload["violations"]}
    assert labels == {"domain.live": False, "domain.typed": True}
    assert payload["type_checking_violations_excluded"] == 0

    wire = run_check(project, config_path=None).model_dump()
    assert {v["source"]: v["type_checking_only"] for v in wire["violations"]} == labels


def test_the_key_leaves_type_only_violations_out_and_counts_them(tmp_path: Path):
    project = _project(tmp_path, key=True)

    code, text = _check(project)
    assert code == 0, text
    assert f"# 1 type-checking-only violation(s) not counted ({KEY}: true)" in text

    payload = json.loads(_check(project, "--format", "json")[1])
    assert payload["violations"] == []
    assert payload["type_checking_violations_excluded"] == 1

    wire = run_check(project, config_path=None).model_dump()
    assert wire["violations"] == ()
    assert wire["type_checking_violations_excluded"] == 1
    assert wire["passed"] is True


def test_the_key_keeps_an_edge_a_runtime_import_supports(tmp_path: Path):
    project = _project(tmp_path, key=True, runtime=True)
    wire = run_check(project, config_path=None).model_dump()
    assert [v["source"] for v in wire["violations"]] == ["domain.live"]
    assert wire["type_checking_violations_excluded"] == 1


def test_the_cycles_key_does_not_change_forbid(tmp_path: Path):
    project = _project(tmp_path, key=False)
    with (project / "archy.yaml").open("a") as handle:
        handle.write("exclude_type_checking_imports: true\n")
    assert _check(project)[0] == 1


def test_the_key_must_be_a_boolean(tmp_path: Path):
    project = _project(tmp_path, key=False)
    with (project / "archy.yaml").open("a") as handle:
        handle.write(f"{KEY}: 'yes'\n")
    with pytest.raises(Exception, match=KEY):
        load_config(project / "archy.yaml", scan_root=project)


@pytest.mark.import_linter
@pytest.mark.parametrize(
    ("source", "excluded"),
    [
        # Spellings archy reads as type-only and import-linter alone does not.
        ("from typing import TYPE_CHECKING as TC\nif TC:\n    import infra.db\n", True),
        (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING and True:\n    import infra.db\n",
            True,
        ),
        # And one that runs, which import-linter alone would drop.
        ("import conf\nif conf.TYPE_CHECKING:\n    import infra.db\n", False),
    ],
)
def test_contracts_and_check_agree_on_what_is_type_only(
    tmp_path: Path, source: str, excluded: bool
):
    project = _project(tmp_path, key=True)
    (project / "conf.py").write_text("TYPE_CHECKING = True\n")
    (project / "domain" / "typed.py").write_text(source)
    expected = 0 if excluded else 1
    assert _check(project)[0] == expected
    result = CliRunner().invoke(main, ["contracts", str(project)])
    assert result.exit_code == expected, result.output


@pytest.mark.import_linter
@pytest.mark.parametrize("module", ["typed.py", "sub/gen.py"])
def test_a_dotted_file_does_not_stand_in_for_a_module_of_that_name(tmp_path: Path, module: str):
    """`typed.gen.py` is not `domain.typed`, nor `sub.gen.py` the module `domain.sub.gen`."""
    project = _project(tmp_path, key=True)
    (project / "domain" / "typed.py").unlink()
    real = project / "domain" / module
    real.parent.mkdir(exist_ok=True)
    (real.parent / "__init__.py").write_text("")
    real.write_text("import infra.db\n")
    dotted = module.split("/")[0].removesuffix(".py") + ".gen.py"
    (project / "domain" / dotted).write_text(_TYPE_ONLY)

    result = CliRunner().invoke(main, ["contracts", str(project)])
    assert result.exit_code == 1, result.output


@pytest.mark.import_linter
@pytest.mark.parametrize("name", ["build-docs.py", "a b.py", "my-pkg/a.py"])
def test_an_unimportable_name_does_not_end_the_contracts_run(tmp_path: Path, name: str):
    project = _project(tmp_path, key=True)
    odd = project / "domain" / name
    odd.parent.mkdir(exist_ok=True)
    (odd.parent / "__init__.py").write_text("")
    odd.write_text("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import os\n")
    result = CliRunner().invoke(main, ["contracts", str(project)])
    assert result.exit_code == 0, result.output


def test_the_diff_summary_labels_a_type_only_violation(tmp_path: Path):
    project = _project(tmp_path, key=False)
    (project / "domain" / "typed.py").write_text("")
    runner = CliRunner()
    assert runner.invoke(main, ["snapshot", str(project)]).exit_code == 0
    (project / "domain" / "typed.py").write_text(_TYPE_ONLY)

    result = runner.invoke(main, ["diff", str(project), "--format", "json"])
    described = [r["description"] for r in json.loads(result.output)["summary"]["top_regressions"]]
    assert any(d.endswith("(TYPE_CHECKING only)") for d in described), described


@pytest.mark.import_linter
@pytest.mark.parametrize("key", [False, True])
def test_derived_contracts_follow_the_key(tmp_path: Path, key: bool):
    """A transitive chain, domain -> mid -> infra, whose second hop is type-only."""
    project = _project(tmp_path, key=key)
    (project / "domain" / "typed.py").write_text("import mid.hop\n")
    (project / "mid" / "hop.py").write_text(_TYPE_ONLY)
    result = CliRunner().invoke(main, ["contracts", str(project)])
    assert result.exit_code == (0 if key else 1), result.output


def _baseline(runner: CliRunner, project: Path) -> str:
    out = str(project / "archy-baseline.json")
    made = runner.invoke(main, ["snapshot", str(project), "--findings-only", "--out", out])
    assert made.exit_code == 0, made.output
    return out


def test_turning_the_key_on_is_not_a_fix_to_the_strict_gate(tmp_path: Path):
    """As with a dropped rule: the import is still there, so the baseline is stale."""
    project = _project(tmp_path, key=False)
    runner = CliRunner()
    baseline = _baseline(runner, project)
    assert (
        runner.invoke(main, ["diff", str(project), "--strict", "--baseline", baseline]).exit_code
        == 0
    )
    _project(tmp_path, key=True)

    result = runner.invoke(main, ["diff", str(project), "--strict", "--baseline", baseline])
    assert result.exit_code == 1, result.output
    assert "forbid_exclude_type_checking_imports turned on since" in result.output


def test_the_strict_gate_catches_the_key_over_a_clean_baseline(tmp_path: Path):
    """No recorded violation, so only the rules fingerprint can say the rules shrank."""
    project = _project(tmp_path, key=False)
    (project / "domain" / "typed.py").write_text("")
    runner = CliRunner()
    baseline = _baseline(runner, project)
    _project(tmp_path, key=True)

    result = runner.invoke(main, ["diff", str(project), "--strict", "--baseline", baseline])
    assert result.exit_code == 1, result.output
    assert "forbid_exclude_type_checking_imports turned on since" in result.output

    # A baseline taken with the key on agrees with it.
    again = _baseline(runner, project)
    result = runner.invoke(main, ["diff", str(project), "--strict", "--baseline", again])
    assert result.exit_code == 0, result.output


def test_the_strict_gate_labels_a_new_type_only_violation(tmp_path: Path):
    project = _project(tmp_path, key=False)
    (project / "domain" / "typed.py").write_text("")
    runner = CliRunner()
    baseline = _baseline(runner, project)
    (project / "domain" / "typed.py").write_text(_TYPE_ONLY)

    result = runner.invoke(main, ["diff", str(project), "--strict", "--baseline", baseline])
    assert result.exit_code == 1
    refused = next(
        line for line in result.output.splitlines() if "new layer violation (domain" in line
    )
    assert "(TYPE_CHECKING only)" in refused
