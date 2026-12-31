"""A contracts config must not run the analysed project's code."""

from __future__ import annotations

import importlib
import importlib.util
import os
import py_compile
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import ContractsConfigError, run_contracts
from archy.contracts_imports import ProjectImports
from archy.layers import LayerConfigError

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


@pytest.mark.parametrize(
    "parent",
    ["dotted.py", "src/dotted.py", "dotted/__init__.pyc"],
)
def test_a_submodule_root_is_refused_for_every_form_of_parent(tmp_path: Path, parent: str) -> None:
    _project(tmp_path, "dotted.sub")
    source = tmp_path / "parent_source.py"
    source.write_text(
        f"import pathlib\npathlib.Path({str(tmp_path / 'MARKER')!r}).write_text('ran')\n"
    )
    target = tmp_path / parent
    target.parent.mkdir(exist_ok=True)
    if target.suffix == ".pyc":
        py_compile.compile(str(source), cfile=str(target), doraise=True)
    else:
        target.write_text(source.read_text())

    with pytest.raises(ContractsConfigError, match="NotATopLevelModule"):
        run_contracts(tmp_path)

    assert not (tmp_path / "MARKER").exists()


def test_a_submodule_root_under_a_namespace_package_is_still_analysed(tmp_path: Path) -> None:
    package = tmp_path / "untrusted_ns" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(_MARK)
    (package / "a.py").write_text("from untrusted_ns.pkg import b\n")
    (package / "b.py").write_text("")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = untrusted_ns.pkg\n"
        "[importlinter:contract:x]\nname = x\ntype = forbidden\n"
        "source_modules = untrusted_ns.pkg.a\nforbidden_modules = untrusted_ns.pkg.b\n"
    )

    result = run_contracts(tmp_path)

    assert (result.kept, result.broken) == (0, 1)
    assert not (package / "MARKER").exists()


def test_the_project_cannot_stand_in_for_a_module_imported_during_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A module the engine imports late must not be found in the project.

    `wave` stands for any such module; the run is made to import it, as the engine
    does with `mmap` and parts of `rich` on some Python builds.
    """
    from importlinter.application import use_cases
    from importlinter.application.ports.reporting import Report
    from importlinter.application.user_options import UserOptions

    _project(tmp_path, "untrusted_pkg")
    (tmp_path / "wave.py").write_text(_MARK)
    monkeypatch.delitem(sys.modules, "wave", raising=False)
    real = use_cases.create_report

    def importing(options: UserOptions, cache_dir: None) -> Report:
        importlib.import_module("wave")
        return real(options, cache_dir=cache_dir)

    monkeypatch.setattr(use_cases, "create_report", importing)

    result = run_contracts(tmp_path)

    assert (result.kept, result.broken) == (1, 0)
    assert not (tmp_path / "MARKER").exists()


def test_a_root_package_is_located_but_cannot_be_imported(tmp_path: Path) -> None:
    package = _project(tmp_path, "untrusted_pkg")
    (package / "__init__.py").write_text(_MARK)

    with ProjectImports(tmp_path) as imports:
        imports.serve(["untrusted_pkg"])
        assert importlib.util.find_spec("untrusted_pkg") is not None
        with pytest.raises(ImportError, match="does not run"):
            importlib.import_module("untrusted_pkg")

    assert not (package / "MARKER").exists()
    assert importlib.util.find_spec("untrusted_pkg") is None


@pytest.mark.parametrize(
    "name", [".importlinter", "setup.cfg", "pyproject.toml", "importlinter.toml"]
)
def test_a_discovered_config_linked_outside_is_not_quoted(tmp_path: Path, name: str) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (tmp_path / "secret").write_text("token-4f1a9\n")
    (project / name).symlink_to(tmp_path / "secret")

    with pytest.raises(ContractsConfigError, match="outside") as refused:
        run_contracts(project)

    assert "token-4f1a9" not in str(refused.value)


def test_the_fallback_archy_yaml_linked_outside_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (tmp_path / "other.yaml").write_text("layers: {}\n")
    (project / "archy.yaml").symlink_to(tmp_path / "other.yaml")

    with pytest.raises(LayerConfigError, match="symlink to a file outside"):
        run_contracts(project)


def test_a_pipe_behind_a_linked_directory_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    package = _project(project, "untrusted_pkg")
    shared = tmp_path / "shared"
    shared.mkdir()
    os.mkfifo(shared / "pipe.py")
    (package / "linked").symlink_to(shared, target_is_directory=True)

    with pytest.raises(ContractsConfigError, match="not a regular file"):
        run_contracts(project)


@pytest.mark.parametrize("root_package", ["untrusted_a.b", "untrusted_a.b.c"])
def test_a_deeper_namespace_root_is_analysed(tmp_path: Path, root_package: str) -> None:
    package = tmp_path.joinpath(*root_package.split("."))
    package.mkdir(parents=True)
    (package / "a.py").write_text(f"import {root_package}.b\n")
    (package / "b.py").write_text("")
    (package / "__init__.py").write_text("")
    (tmp_path / ".importlinter").write_text(
        f"[importlinter]\nroot_package = {root_package}\n"
        "[importlinter:contract:x]\nname = x\ntype = forbidden\n"
        f"source_modules = {root_package}.a\nforbidden_modules = {root_package}.b\n"
    )

    result = run_contracts(tmp_path)

    assert (result.kept, result.broken) == (0, 1)


def test_one_process_analyses_two_projects_sharing_a_namespace(tmp_path: Path) -> None:
    results = []
    for name in ("first", "second"):
        package = tmp_path / name / "src" / "untrusted_shared" / "pkg"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "a.py").write_text("")
        (package / "b.py").write_text("")
        (tmp_path / name / ".importlinter").write_text(
            "[importlinter]\nroot_package = untrusted_shared.pkg\n"
            "[importlinter:contract:x]\nname = x\ntype = forbidden\n"
            "source_modules = untrusted_shared.pkg.a\n"
            "forbidden_modules = untrusted_shared.pkg.b\n"
        )
        results.append(run_contracts(tmp_path / name).kept)

    assert results == [1, 1]
    assert "untrusted_shared" not in sys.modules


def test_a_large_source_is_refused_wherever_the_package_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    library = project / "lib"
    library.mkdir(parents=True)
    package = _project(library, "untrusted_pkg")
    (library / ".importlinter").rename(project / ".importlinter")
    os.mkfifo(package / "pipe.py")
    monkeypatch.syspath_prepend(str(library))

    with pytest.raises(ContractsConfigError, match="not a regular file"):
        run_contracts(project)


def test_a_source_name_that_could_forge_a_line_is_refused_escaped(tmp_path: Path) -> None:
    package = _project(tmp_path, "untrusted_pkg")
    (package / "x\n::error::forged.py").write_text("")

    with pytest.raises(ContractsConfigError, match=r"x\\n::error") as refused:
        run_contracts(tmp_path)

    assert "\n::error" not in str(refused.value)
