"""The other-copy guard's edges, each of which a mutation survived (#1281)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from archy.contracts import ContractsConfigError, _reject_unscanned_copies, run_contracts
from archy.graph import build_graph

pytest.importorskip("importlinter")

pytestmark = pytest.mark.filterwarnings("ignore:deriving transitive contracts")


def _project(tmp_path: Path, *names: str) -> Path:
    project = tmp_path / "proj"
    for name in names:
        (project / name).mkdir(parents=True)
        (project / name / "__init__.py").write_text("")
        (project / name / "a.py").write_text("")
    first, last = names[0], names[-1]
    (project / "archy.yaml").write_text(
        f"layers:\n  one: {{modules: ['{first}.**']}}\n  two: {{modules: ['{last}.a']}}\n"
        "forbid:\n  - from: one\n    to: two\n"
    )
    return project


def _already_imported_from(monkeypatch: pytest.MonkeyPatch, name: str, location: Path) -> None:
    """`find_spec` answers from `sys.modules`, whatever `sys.path` puts first."""
    spec = importlib.util.spec_from_file_location(
        name, location / "__init__.py", submodule_search_locations=[str(location)]
    )
    assert spec is not None
    monkeypatch.setitem(sys.modules, name, importlib.util.module_from_spec(spec))


def test_a_second_root_is_checked_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project = _project(tmp_path, "first_1281", "second_1281")
    elsewhere = tmp_path / "elsewhere" / "second_1281"
    elsewhere.mkdir(parents=True)
    (elsewhere / "__init__.py").write_text("")
    _already_imported_from(monkeypatch, "second_1281", elsewhere)

    with pytest.raises(ContractsConfigError, match="would analyse 'second_1281'"):
        run_contracts(project)


def test_a_location_that_cannot_be_compared_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A zip import's location cannot be stat-ed, and must not read as the same copy."""
    project = _project(tmp_path, "zipped_1281")
    _already_imported_from(monkeypatch, "zipped_1281", tmp_path / "app.zip" / "zipped_1281")

    with pytest.raises(ContractsConfigError, match="would analyse 'zipped_1281'"):
        run_contracts(project)


def test_a_root_find_spec_cannot_answer_for_is_left_to_import_linter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _project(tmp_path, "specless_1281")
    # A module with no `__spec__` makes `find_spec` raise `ValueError`.
    monkeypatch.setitem(sys.modules, "specless_1281", ModuleType("specless_1281"))
    with pytest.raises(ValueError, match="__spec__"):
        importlib.util.find_spec("specless_1281")

    _reject_unscanned_copies(build_graph(project), ["specless_1281"], project)
