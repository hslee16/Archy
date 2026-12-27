"""Contracts are discovered where import-linter reads them (#1227)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.contracts import ContractsConfigError, run_contracts

_PYPROJECT = (
    '[tool.importlinter]\nroot_package = "pkg"\n'
    '[[tool.importlinter.contracts]]\nname = "no a from b"\ntype = "forbidden"\n'
    'source_modules = ["pkg.a"]\nforbidden_modules = ["pkg.b"]\n'
)
_SETUP_CFG = (
    "[importlinter]\nroot_package = pkg\n"
    "[importlinter:contract:x]\nname = no a from b\ntype = forbidden\n"
    "source_modules =\n    pkg.a\nforbidden_modules =\n    pkg.b\n"
)
_ARCHY_YAML = (
    "layers:\n  hi: {modules: [pkg.b.**]}\n  lo: {modules: [pkg.a.**]}\n"
    "forbid:\n  - {from: hi, to: lo}\n"
)


def _project(tmp_path: Path) -> Path:
    """`pkg.a` imports `pkg.b`, so the forbid rule `a -> b` above is BROKEN."""
    for name, source in (("", ""), ("/a", "import pkg.b\n"), ("/b", "")):
        (tmp_path / f"pkg{name}").mkdir(parents=True, exist_ok=True)
        (tmp_path / f"pkg{name}" / "__init__.py").write_text(source, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("filename", "text"), [("pyproject.toml", _PYPROJECT), ("setup.cfg", _SETUP_CFG)]
)
def test_a_contract_in_pyproject_or_setup_cfg_is_evaluated(
    tmp_path: Path, filename: str, text: str
):
    project = _project(tmp_path)
    (project / filename).write_text(text, encoding="utf-8")
    result = run_contracts(project)
    (contract,) = result.contracts
    assert contract.name == "no a from b"
    assert result.broken == 1


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_setup_cfg_contract_wins_over_archy_yaml(tmp_path: Path):
    project = _project(tmp_path)
    (project / "setup.cfg").write_text(_SETUP_CFG, encoding="utf-8")
    (project / "archy.yaml").write_text(_ARCHY_YAML, encoding="utf-8")
    result = run_contracts(project)
    assert [c.name for c in result.contracts] == ["no a from b"]


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_files_without_the_section_fall_through_to_archy_yaml(tmp_path: Path):
    """The control: a pyproject.toml and setup.cfg that do not mention import-linter."""
    project = _project(tmp_path)
    (project / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n", encoding="utf-8")
    (project / "setup.cfg").write_text("[metadata]\nname = pkg\n", encoding="utf-8")
    (project / "archy.yaml").write_text(_ARCHY_YAML, encoding="utf-8")
    result = run_contracts(project)
    assert [c.name for c in result.contracts] != ["no a from b"]
    assert len(result.contracts) == 1


def test_the_missing_config_error_names_every_place_looked(tmp_path: Path):
    with pytest.raises(ContractsConfigError) as raised:
        run_contracts(_project(tmp_path))
    message = str(raised.value)
    for place in (".importlinter", "setup.cfg", "pyproject.toml"):
        assert place in message


def test_the_missing_config_error_and_the_fallback_warning_link_the_contract_types_page(
    tmp_path: Path,
):
    """import-linter moved the page: the old `contract_types.html` is a 404 (#1900)."""
    url = "https://import-linter.readthedocs.io/en/stable/contract_types/"
    project = _project(tmp_path)
    with pytest.raises(ContractsConfigError) as raised:
        run_contracts(project)
    assert str(raised.value).endswith(url)

    (project / "archy.yaml").write_text(_ARCHY_YAML, encoding="utf-8")
    with pytest.warns(UserWarning, match="best-effort fallback") as warned:
        run_contracts(project)
    assert any(str(w.message).endswith(url) for w in warned)


def test_setup_cfg_contract_wins_over_dot_importlinter(tmp_path: Path):
    project = _project(tmp_path)
    (project / "setup.cfg").write_text(_SETUP_CFG, encoding="utf-8")
    (project / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:x]\nname = no b from a\ntype = forbidden\n"
        "source_modules =\n    pkg.b\nforbidden_modules =\n    pkg.a\n",
        encoding="utf-8",
    )
    result = run_contracts(project)
    assert [c.name for c in result.contracts] == ["no a from b"]
    assert result.broken == 1

    explicit = run_contracts(project, config_filename=project / ".importlinter")
    assert [c.name for c in explicit.contracts] == ["no b from a"]
    assert explicit.verified


def test_setup_cfg_without_contracts_falls_through_to_dot_importlinter(tmp_path: Path):
    project = _project(tmp_path)
    (project / "setup.cfg").write_text("[metadata]\nname = pkg\n", encoding="utf-8")
    (project / ".importlinter").write_text(_SETUP_CFG, encoding="utf-8")
    (project / "pyproject.toml").write_text(
        _PYPROJECT.replace("no a from b", "pyproject contract"), encoding="utf-8"
    )
    result = run_contracts(project)
    assert [c.name for c in result.contracts] == ["no a from b"]
    assert result.broken == 1
