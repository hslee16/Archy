"""A forbidden path through a literal `import_module` breaks the contract (#1939)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("importlinter")

from click.testing import CliRunner

from archy.cli import main
from archy.contracts import run_contracts
from archy.contracts_literal import LITERAL_NOTE

RULES = """\
layers:
  core: {modules: ["lit_app.core.**"]}
  plugins: {modules: ["lit_app.plugins.**"]}
forbid:
  - {from: core, to: plugins}
"""

INI = """\
[importlinter]
root_package = lit_app

[importlinter:contract:1]
name = core must not reach plugins
type = forbidden
source_modules = lit_app.core
forbidden_modules = lit_app.plugins
"""


def _project(root: Path, hop: str, config: str) -> Path:
    files = {
        "lit_app/__init__.py": "",
        "lit_app/core/__init__.py": "",
        "lit_app/core/m.py": "from lit_app.mid import hop\n",
        "lit_app/mid/__init__.py": "",
        "lit_app/mid/hop.py": hop,
        "lit_app/plugins/__init__.py": "",
        config: RULES if config == "archy.yaml" else INI,
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
@pytest.mark.parametrize("config", ["archy.yaml", ".importlinter"])
@pytest.mark.parametrize(
    "hop",
    [
        'import importlib\nimportlib.import_module("lit_app.plugins")\n',
        '__import__("lit_app.plugins")\n',
    ],
)
def test_the_path_breaks_the_contract(tmp_path: Path, config: str, hop: str) -> None:
    result = run_contracts(_project(tmp_path, hop, config))

    (contract,) = result.contracts
    assert (result.kept, result.broken, result.verified) == (0, 1, False)
    assert LITERAL_NOTE in result.model_dump()["contracts"][0]["warnings"]
    assert not contract.kept


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_a_literal_import_off_the_path_changes_nothing(tmp_path: Path) -> None:
    project = _project(tmp_path, '__import__("lit_app.core")\n', "archy.yaml")

    result = run_contracts(project)

    assert (result.kept, result.broken, result.verified) == (1, 0, True)
    assert result.contracts[0].warnings == ()


def test_the_json_output_carries_why_it_was_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise ValueError("two modules share a name")

    monkeypatch.setattr("archy.contracts_literal.build_graph", refuse)
    project = _project(tmp_path, '__import__("lit_app.plugins")\n', ".importlinter")

    result = CliRunner().invoke(main, ["contracts", str(project), "--format", "json"])

    assert result.exit_code == 1, result.output
    assert "were not checked" in json.loads(result.stdout)["contracts"][0]["unchecked"]


def test_the_command_fails_and_says_why(tmp_path: Path) -> None:
    project = _project(tmp_path, '__import__("lit_app.plugins")\n', ".importlinter")

    result = CliRunner().invoke(main, ["contracts", str(project)])

    assert result.exit_code == 1, result.output
    assert "lit_app.mid.hop" in result.output
    assert LITERAL_NOTE in result.output


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_a_contract_broken_by_a_plain_import_is_not_blamed_on_the_literal_one(
    tmp_path: Path,
) -> None:
    hop = 'import lit_app.plugins\n__import__("lit_app.core")\n'

    project = _project(tmp_path, hop, "archy.yaml")
    # A second, kept contract, so the literal imports are read at all.
    (project / "archy.yaml").write_text(RULES + "  - {from: plugins, to: core}\n")

    broken, kept = run_contracts(project).contracts

    assert (broken.kept, kept.kept) == (False, True)
    assert broken.warnings == ()


def test_an_ignored_literal_import_is_kept_without_an_unmatched_warning(tmp_path: Path) -> None:
    project = _project(tmp_path, '__import__("lit_app.plugins")\n', ".importlinter")
    config = project / ".importlinter"
    config.write_text(
        INI
        + "ignore_imports =\n    lit_app.mid.hop -> lit_app.plugins\n"
        + "unmatched_ignore_imports_alerting = warn\n"
    )

    (contract,) = run_contracts(project).contracts

    assert contract.kept
    assert contract.warnings == ()


def test_a_literal_import_under_type_checking_is_not_run(tmp_path: Path) -> None:
    hop = 'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    __import__("lit_app.plugins")\n'

    (contract,) = run_contracts(_project(tmp_path, hop, ".importlinter")).contracts

    assert contract.kept


def test_a_broken_archy_yaml_beside_the_config_does_not_skip_the_check(tmp_path: Path) -> None:
    project = _project(tmp_path, '__import__("lit_app.plugins")\n', ".importlinter")
    (project / "archy.yaml").write_text("layers: [\n")

    (contract,) = run_contracts(project).contracts

    assert not contract.kept


def test_a_refused_scan_is_said_in_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise ValueError("two modules share a name")

    monkeypatch.setattr("archy.contracts_literal.build_graph", refuse)
    project = _project(tmp_path, '__import__("lit_app.plugins")\n', ".importlinter")

    result = run_contracts(project).model_dump()
    (contract,) = result["contracts"]
    assert result["verified"] is False
    assert "were not checked" in result["unverified_reason"]

    assert contract["kept"]
    assert "were not checked: two modules share a name" in contract["warnings"][-1]


def test_a_src_directory_that_is_a_package_does_not_hide_the_path(tmp_path: Path) -> None:
    project = _project(tmp_path / "src", '__import__("lit_app.plugins")\n', ".importlinter")
    (project / "__init__.py").write_text("")
    (project / ".importlinter").rename(tmp_path / ".importlinter")

    (contract,) = run_contracts(tmp_path).contracts

    assert not contract.kept


def test_a_copy_the_engine_does_not_read_cannot_break_a_contract(tmp_path: Path) -> None:
    project = _project(tmp_path, "", ".importlinter")
    _project(tmp_path / "src", '__import__("lit_app.plugins")\n', ".importlinter")
    (tmp_path / "src" / "__init__.py").write_text("")

    (contract,) = run_contracts(project).contracts

    assert contract.kept
