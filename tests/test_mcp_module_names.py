"""Every tool that takes a module takes it as a name or a path (#1958)."""

from pathlib import Path

import pytest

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
