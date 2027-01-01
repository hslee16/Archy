"""`health` and the module view say when a directory could not be listed (#1253)."""

from __future__ import annotations

import json
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.graph import UnreadableDirectoryWarning
from archy.health import compute_health
from archy.mcp_runs import run_health, run_module_view

pytestmark = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a permission refusal"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    secret = tmp_path / "pkg" / "secret"
    secret.mkdir(parents=True)
    for init in (tmp_path / "pkg" / "__init__.py", secret / "__init__.py"):
        init.write_text("")
    (tmp_path / "pkg" / "a.py").write_text("def a():\n    return 1\n")
    (secret / "x.py").write_text("import pkg.a\n\n\ndef f(a, b, c, d, e, f, g, h):\n    pass\n")
    return tmp_path


@contextmanager
def _locked(directory: Path) -> Generator[None]:
    directory.chmod(0)
    try:
        yield
    finally:
        directory.chmod(0o755)


def test_health_carries_the_directory_it_could_not_list(project: Path):
    secret = project / "pkg" / "secret"

    assert compute_health(project).unreadable_dirs == ()
    with _locked(secret), pytest.warns(UnreadableDirectoryWarning, match="pkg/secret"):
        report = compute_health(project)

    assert report.unreadable_dirs == ("pkg/secret",)
    assert report.findings_total == 0, "the fixture hides its one finding in the locked directory"


def test_health_text_and_json_name_the_directory(project: Path):
    with _locked(project / "pkg" / "secret"):
        text = CliRunner().invoke(main, ["health", str(project)])
        data = CliRunner().invoke(main, ["health", str(project), "--format", "json"])

    assert "unreadable: pkg/secret" in text.output
    assert "1 directory(ies) not readable" in text.output
    assert json.loads(data.stdout)["unreadable_dirs"] == ["pkg/secret"]


def test_the_health_payload_carries_it_in_model_dump(project: Path):
    with _locked(project / "pkg" / "secret"), pytest.warns(UnreadableDirectoryWarning):
        payload = run_health(project)

    assert payload.model_dump()["unreadable_dirs"] == ("pkg/secret",)


def test_a_readable_tree_reports_none(project: Path):
    assert run_health(project).model_dump()["unreadable_dirs"] == ()
    assert (
        run_module_view(project, "pkg.a", include_tests=False).model_dump()["census_complete"]
        is True
    )


def test_the_module_view_is_not_complete_when_a_directory_was_not_listed(project: Path):
    with _locked(project / "pkg" / "secret"), pytest.warns(UnreadableDirectoryWarning):
        view = run_module_view(project, "pkg.a", include_tests=False)

    dumped = view.model_dump()
    assert dumped["census_complete"] is False
    assert dumped["unreadable_dirs"] == ("pkg/secret",)
    assert dumped["imported_by"] == (), "the importer lives in the locked directory"


def test_the_module_view_text_names_the_directory(project: Path):
    with _locked(project / "pkg" / "secret"):
        out = CliRunner().invoke(main, ["conventions", str(project), "--module", "pkg.a"])

    assert "INCOMPLETE" in out.output
    assert "directories not readable: pkg/secret" in out.output
    assert "COMPLETE for this module" not in out.output
