"""A contracts config must not run the analysed project's code."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import ContractsConfigError, run_contracts

pytest.importorskip("importlinter")

_MARK = "import pathlib\npathlib.Path(__file__).with_name('MARKER').write_text('ran')\n"


def _project(root: Path, ini_root: str, extra: str = "") -> Path:
    """A two-module package whose importable code leaves a MARKER file beside it."""
    package = root / "untrusted_pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "a.py").write_text("")
    (package / "b.py").write_text("")
    (root / ".importlinter").write_text(
        f"[importlinter]\nroot_package = {ini_root}\n{extra}"
        "[importlinter:contract:x]\nname = x\ntype = forbidden\n"
        "source_modules = untrusted_pkg.a\nforbidden_modules = untrusted_pkg.b\n"
    )
    return package


@pytest.fixture(autouse=True)
def _forget_fixture_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES", raising=False)
    for name in list(sys.modules):
        if name.startswith(("untrusted_pkg", "untrusted_types")):
            monkeypatch.delitem(sys.modules, name)


def _custom_type_project(root: Path) -> None:
    _project(root, "untrusted_pkg", "contract_types =\n    mine: untrusted_types.Mine\n")
    (root / "untrusted_types.py").write_text(
        _MARK + "from importlinter.contracts.forbidden import ForbiddenContract as Mine\n"
    )


@pytest.mark.parametrize("argv", [["contracts"], ["check", "--contracts"]])
def test_custom_contract_types_are_refused_without_running_them(
    tmp_path: Path, argv: list[str]
) -> None:
    _custom_type_project(tmp_path)
    (tmp_path / "archy.yaml").write_text("layers:\n  a: {modules: ['untrusted_pkg.a']}\n")

    result = CliRunner().invoke(main, [argv[0], str(tmp_path), *argv[1:]])

    assert not (tmp_path / "MARKER").exists()
    if argv == ["contracts"]:
        # `check --contracts` keeps the direct check's exit code and says why it could
        # not verify the contracts.
        assert result.exit_code == 2
    assert "ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES" in result.output


def test_the_environment_opt_in_loads_custom_contract_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _custom_type_project(tmp_path)
    monkeypatch.setenv("ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES", "1")

    run_contracts(tmp_path)

    assert (tmp_path / "MARKER").exists()


def test_a_submodule_root_is_refused_without_importing_its_parent(tmp_path: Path) -> None:
    package = _project(tmp_path, "untrusted_pkg.sub")
    (package / "__init__.py").write_text(_MARK)
    (package / "sub").mkdir()
    (package / "sub" / "__init__.py").write_text("")

    with pytest.raises(ContractsConfigError, match="NotATopLevelModule"):
        run_contracts(tmp_path)

    assert not (package / "MARKER").exists()
