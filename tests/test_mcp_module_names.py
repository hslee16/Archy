"""Every tool that takes a module takes it as a name or a path (#1958)."""

from pathlib import Path

import pytest

from archy import mcp_runs_core
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

_FORMS = ["app.core.service", "app/core/service.py", "{root}/app/core/service.py"]


def _project(root: Path) -> Path:
    for package in ("app", "app/core"):
        (root / package).mkdir()
        (root / package / "__init__.py").write_text("")
    (root / "app" / "routes.py").write_text("from app.core import service\n")
    (root / "app" / "core" / "service.py").write_text("def run():\n    return 1\n")
    return root


def _call(name: str, arguments: dict) -> dict:
    _, structured = call_tool(create_server(), name, arguments)
    assert structured is not None
    # A tool whose result is one of several shapes nests it under `result`.
    return structured.get("result", structured)


@pytest.mark.parametrize("form", _FORMS)
def test_impact_takes_any_form(tmp_path: Path, form: str):
    root = _project(tmp_path)
    ref = form.format(root=root)

    for arguments in ({"files": [ref]}, {"files": [ref], "mode": "affected"}):
        result = _call("archy_impact", {"path": str(root)} | arguments)
        assert list(result["changed"]) == ["app.core.service"], result
        assert list(result["unresolved"]) == []


@pytest.mark.parametrize("form", _FORMS)
def test_health_takes_any_form(tmp_path: Path, form: str):
    root = _project(tmp_path)

    result = _call("archy_health", {"path": str(root), "files": [form.format(root=root)]})

    assert [f["path"] for f in result["files"]] == ["app/core/service.py"]


@pytest.mark.parametrize("form", _FORMS)
def test_dsm_takes_any_form(tmp_path: Path, form: str):
    root = _project(tmp_path)

    result = _call("archy_dsm", {"path": str(root), "focus": form.format(root=root)})

    assert result["module_count"] == 2, result  # the module and its one importer


@pytest.mark.parametrize("form", _FORMS)
def test_function_file_takes_any_form(tmp_path: Path, form: str):
    root = _project(tmp_path)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    ref = form.format(root=root)

    result = _call("archy_what_to_refactor_next", {"path": str(root), "function_file": ref})

    assert [row["function"] for row in result["functions"]] == ["run"], result


def test_a_name_that_matches_nothing_is_still_refused(tmp_path: Path):
    root = _project(tmp_path)

    with pytest.raises(Exception, match=r"No scanned Python file matches"):
        _call("archy_health", {"path": str(root), "files": ["app.core.servce"]})


def test_a_deleted_file_is_not_read_as_a_submodule(tmp_path: Path):
    (tmp_path / "util").mkdir()
    (tmp_path / "util" / "__init__.py").write_text("")
    (tmp_path / "util" / "py.py").write_text("")

    result = _call("archy_impact", {"path": str(tmp_path), "files": ["util.py"]})

    assert list(result["changed"]) == [], result


def test_a_package_name_in_a_src_layout_means_the_package(tmp_path: Path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("")
    (tmp_path / "src" / "pkg" / "a.py").write_text("")

    result = _call("archy_health", {"path": str(tmp_path), "files": ["pkg"]})

    assert [f["path"] for f in result["files"]] == ["src/pkg/__init__.py", "src/pkg/a.py"]


def test_many_names_load_the_graph_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _project(tmp_path)
    loads: list[Path] = []
    load = mcp_runs_core._load_graph

    def counted(path: Path, *, internal_only: bool):
        loads.append(path)
        return load(path, internal_only=internal_only)

    monkeypatch.setattr(mcp_runs_core, "_load_graph", counted)
    names = ["app.core.service", "app.routes", "app.core", "app.nothing"]

    assert len(mcp_runs_core._module_files(root, names)) == 4
    assert len(loads) == 1
    assert mcp_runs_core._module_files(root, ["app/gone.py", "app/routes.py"])
    assert len(loads) == 1


def test_an_over_long_ref_is_refused_plainly(tmp_path: Path):
    root = _project(tmp_path)

    with pytest.raises(Exception, match=r"No scanned Python file matches"):
        _call("archy_health", {"path": str(root), "files": ["x" * 5000]})


def test_the_name_of_the_package_at_the_root_means_every_file(tmp_path: Path):
    root = tmp_path / "rootpkg"
    root.mkdir()
    (root / "__init__.py").write_text("")
    (root / "a.py").write_text("")

    result = _call("archy_health", {"path": str(root), "files": ["rootpkg"]})

    assert [f["path"] for f in result["files"]] == ["__init__.py", "a.py"]


def test_a_linked_init_still_names_its_own_package(tmp_path: Path):
    """Asked for by dotted name, which is no path on disk, so the graph answers."""
    pkg = tmp_path / "outer" / "pkg"
    pkg.mkdir(parents=True)
    (tmp_path / "outer" / "__init__.py").write_text("")
    (pkg / "_impl.py").write_text("")
    (pkg / "__init__.py").symlink_to("_impl.py")
    (pkg / "a.py").write_text("")

    result = _call("archy_health", {"path": str(tmp_path), "files": ["outer.pkg"]})

    assert "outer/pkg/a.py" in [f["path"] for f in result["files"]]
