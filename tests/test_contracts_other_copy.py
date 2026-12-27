"""A contracts config file is not answered from another copy of the package (#1278)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from archy import contracts_copies
from archy.contracts import ContractsConfigError, run_contracts

pytest.importorskip("importlinter")

_CONTRACT = """[importlinter]
root_package = {root}
[importlinter:contract:x]
name = x
type = forbidden
source_modules = {root}.a
forbidden_modules = {root}.b
"""


def _package(parent: Path, name: str, a: str = "") -> Path:
    package = parent / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "a.py").write_text(a)
    (package / "b.py").write_text("")
    return package


def test_a_shadowing_copy_is_refused_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """PATH on the package itself leaves its parent off `sys.path`, so the clean copy wins."""
    package = _package(tmp_path / "proj", "shadowed_1278", "from shadowed_1278 import b\n")
    (package / ".importlinter").write_text(_CONTRACT.format(root="shadowed_1278"))
    other = _package(tmp_path / "other", "shadowed_1278")
    monkeypatch.syspath_prepend(other.parent)

    with pytest.raises(ContractsConfigError, match=str(other)):
        run_contracts(package)


def test_the_scanned_copy_is_still_judged(tmp_path: Path):
    project = tmp_path / "proj"
    _package(project, "local_1278", "from local_1278 import b\n")
    (project / ".importlinter").write_text(_CONTRACT.format(root="local_1278"))

    assert run_contracts(project).broken == 1


def test_a_root_outside_path_is_left_to_import_linter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".importlinter").write_text(_CONTRACT.format(root="elsewhere_1278"))
    elsewhere = _package(tmp_path / "other", "elsewhere_1278")
    monkeypatch.syspath_prepend(elsewhere.parent)

    assert run_contracts(project).kept == 1


@pytest.mark.parametrize(
    "layout",
    [
        ("lib", "shadow_a_1278", ".", "roots: [lib]\nlayers: {}\n"),
        ("backend", "shadow_b_1278", ".", "exclude: [backend]\nlayers: {}\n"),
        ("lib/ns", "ns.shadow_c_1278", ".", None),
        (".", "shadow_d_1278", "shadow_d_1278/sub", None),
    ],
    ids=["roots", "excluded", "dotted", "path-inside-the-package"],
)
def test_another_copy_is_refused_wherever_the_project_keeps_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: tuple[str, str, str, str | None]
):
    """`layout` is (the package's parent, its dotted root, PATH, archy.yaml)."""
    where, root, path, archy_yaml = layout
    name = root.rpartition(".")[2]
    project = tmp_path / "proj"
    package = _package(project / where, name, f"from {root} import b\n")
    (package / "sub").mkdir()
    (package / "sub" / "m.py").write_text("")
    if archy_yaml:
        (project / "archy.yaml").write_text(archy_yaml)
    config = tmp_path / "contracts.ini"
    config.write_text(_CONTRACT.format(root=root))
    other = tmp_path / "other"
    _package(other / "ns" if "." in root else other, name)
    monkeypatch.syspath_prepend(other)

    with pytest.raises(ContractsConfigError, match="would analyse"):
        run_contracts(project / path, config)


@pytest.mark.parametrize("folder", ["tests/fixtures", "vendor", ".cache"])
def test_a_sample_of_an_installed_package_does_not_refuse_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
):
    project = tmp_path / "proj"
    _package(project / folder, "installed_1278")
    (project / ".importlinter").write_text(_CONTRACT.format(root="installed_1278"))
    installed = _package(tmp_path / "site", "installed_1278")
    monkeypatch.syspath_prepend(installed.parent)

    assert run_contracts(project).kept == 1


def test_a_stale_install_in_the_projects_virtualenv_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "proj"
    _package(project / "backend", "shadow_e_1278")
    (project / "env").mkdir()
    (project / "env" / "pyvenv.cfg").write_text("")
    stale = _package(project / "env" / "site", "shadow_e_1278")
    config = tmp_path / "contracts.ini"
    config.write_text(_CONTRACT.format(root="shadow_e_1278"))
    monkeypatch.syspath_prepend(stale.parent)

    with pytest.raises(ContractsConfigError, match="would analyse"):
        run_contracts(project, config)


def test_an_install_made_of_links_to_the_project_is_the_same_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "proj"
    package = _package(project / "backend", "linked_1278")
    farm = tmp_path / "site" / "linked_1278"
    farm.mkdir(parents=True)
    for source in package.iterdir():
        (farm / source.name).symlink_to(source)
    (project / ".importlinter").write_text(_CONTRACT.format(root="linked_1278"))
    monkeypatch.syspath_prepend(farm.parent)

    assert run_contracts(project).kept == 1


@pytest.mark.parametrize("folder", ["shadow_app_1278/adapters", "docs"])
def test_a_folder_sharing_a_sibling_packages_name_does_not_refuse_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
):
    project = tmp_path / "proj"
    _package(project, "shadow_app_1278")
    nested = project / folder / "sibling_1278"
    nested.mkdir(parents=True)
    (nested / "example.py").write_text("")
    if folder != "docs":
        (nested.parent / "__init__.py").write_text("")
        (nested / "__init__.py").write_text("")
    (project / ".importlinter").write_text(_CONTRACT.format(root="sibling_1278"))
    sibling = _package(tmp_path / "sibling", "sibling_1278")
    monkeypatch.syspath_prepend(sibling.parent)

    assert run_contracts(project).kept == 1


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="needs chmod to bite")
def test_an_unreadable_folder_does_not_fail_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".importlinter").write_text(_CONTRACT.format(root="installed_f_1278"))
    installed = _package(tmp_path / "site", "installed_f_1278")
    monkeypatch.syspath_prepend(installed.parent)
    locked = project / "data" / "pg"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        assert run_contracts(project).kept == 1
    finally:
        locked.chmod(0o755)


def test_a_copy_under_path_is_accepted_however_its_folder_is_named(tmp_path: Path):
    """The walk skips `testing/`, so only its location says it is the project's."""
    project = tmp_path / "proj"
    package = _package(project / "testing", "inside_1278")
    other = project / "integrations" / "inside_1278"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text("")
    config = tmp_path / "contracts.ini"
    config.write_text(_CONTRACT.format(root="inside_1278"))

    with pytest.MonkeyPatch.context() as patched:
        patched.syspath_prepend(package.parent)
        assert run_contracts(project, config).kept == 1


@pytest.mark.parametrize(
    ("extra_is_a_package", "refused"), [(False, False), (True, True)], ids=["build", "copy"]
)
def test_a_second_location_beside_the_projects_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra_is_a_package: bool, refused: bool
):
    """scikit-build-core's editable install loads compiled files from a bare folder."""
    project = tmp_path / "proj"
    package = _package(project, "built_1278")
    extra = tmp_path / "site" / "built_1278"
    extra.mkdir(parents=True)
    if extra_is_a_package:
        (extra / "__init__.py").write_text("")
    locations = (str(extra), str(package))
    monkeypatch.setattr(contracts_copies, "import_locations", lambda root: locations)

    found = contracts_copies.foreign_location("built_1278", project)

    assert found == (str(extra) if refused else None)


def test_a_bare_folder_loaded_instead_of_the_project_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """With no project copy among the locations, it is not build output beside one."""
    project = tmp_path / "proj"
    _package(project, "bare_1278")
    extra = tmp_path / "site" / "bare_1278"
    extra.mkdir(parents=True)
    monkeypatch.setattr(contracts_copies, "import_locations", lambda root: (str(extra),))

    assert contracts_copies.foreign_location("bare_1278", project) == str(extra)
