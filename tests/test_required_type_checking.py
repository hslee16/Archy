"""An import under `if TYPE_CHECKING:` satisfies no `required:` rule (#1585)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check

_SAID = "only through imports under `if TYPE_CHECKING:`"
_TYPED = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import app.audit\n"


def _payload(project: Path) -> CheckPayload:
    payload = run_check(project, config_path=None)
    assert isinstance(payload, CheckPayload)
    return payload


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    base = {"app/__init__.py": "", "app/audit.py": "", "app/cmd/__init__.py": ""}
    for name, text in {**base, **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "archy.yaml").write_text(
        "layers:\n  app: {modules: [app.**]}\n"
        "required:\n  - {source: app.cmd.b, must_reach: app.audit}\n"
    )
    return tmp_path


@pytest.mark.parametrize(
    "files",
    [
        {"app/cmd/b.py": _TYPED},
        {"app/cmd/b.py": "import app.mid\n", "app/mid.py": _TYPED},
        {"app/cmd/b.py": "", "app/cmd/__init__.py": _TYPED},
        {"app/cmd/b.py": "import typing as t\nif t.TYPE_CHECKING:\n    import app.audit\n"},
        {"app/cmd/b.py": "if not TYPE_CHECKING:\n    pass\nelse:\n    import app.audit\n"},
        {"app/cmd/b.py": _TYPED + "def f():\n    return app.audit.go()\n"},
    ],
    ids=["direct", "transitive", "package-init", "renamed-typing", "else-of-not", "called"],
)
def test_a_type_checking_import_does_not_satisfy_the_rule(tmp_path: Path, files: dict[str, str]):
    project = _project(tmp_path, files)

    text = CliRunner().invoke(main, ["check", str(project)])
    as_json = CliRunner().invoke(main, ["check", str(project), "--format", "json"])
    wire = _payload(project).model_dump()

    assert (text.exit_code, wire["passed"]) == (1, False)
    assert _SAID in text.output
    (cli,) = json.loads(as_json.stdout)["required_violations"]
    (mcp,) = wire["required_violations"]
    assert _SAID in cli["detail"]
    assert _SAID in mcp["detail"]


def test_a_runtime_import_beside_a_typed_one_satisfies_it(tmp_path: Path):
    project = _project(tmp_path, {"app/cmd/b.py": _TYPED + "import app.audit\n"})

    assert _payload(project).passed


def test_a_missing_import_says_nothing_about_type_checking(tmp_path: Path):
    project = _project(tmp_path, {"app/cmd/b.py": ""})

    (violation,) = _payload(project).required_violations

    assert _SAID not in violation.detail


def test_simulate_shows_that_adding_the_runtime_import_resolves_it(tmp_path: Path):
    project = _project(tmp_path, {"app/cmd/b.py": _TYPED})
    args = ["simulate", str(project), "--add", "app.cmd.b:app.audit", "--format", "json"]

    result = json.loads(CliRunner().invoke(main, args).stdout)

    assert result["applied"]["no_op_adds"] == []
    (resolved,) = result["required_violations"]["resolved"]
    assert resolved["module"] == "app.cmd.b"


def test_simulate_still_calls_adding_a_runtime_import_again_a_no_op(tmp_path: Path):
    project = _project(tmp_path, {"app/cmd/b.py": "import app.audit\n"})
    args = ["simulate", str(project), "--add", "app.cmd.b:app.audit", "--format", "json"]

    result = json.loads(CliRunner().invoke(main, args).stdout)

    (noop,) = result["applied"]["no_op_adds"]
    assert noop["target"] == "app.audit"
