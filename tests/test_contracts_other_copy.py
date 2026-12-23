"""A contracts config file is not answered from another copy of the package (#1278)."""

from __future__ import annotations

from pathlib import Path

import pytest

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


@pytest.mark.parametrize("archy_yaml", [None, "nonsense: [\n"], ids=["none", "broken"])
def test_the_scanned_copy_is_still_judged(tmp_path: Path, archy_yaml: str | None):
    project = tmp_path / "proj"
    _package(project, "local_1278", "from local_1278 import b\n")
    (project / ".importlinter").write_text(_CONTRACT.format(root="local_1278"))
    if archy_yaml:
        (project / "archy.yaml").write_text(archy_yaml)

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
