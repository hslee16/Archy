"""`diff` says when a resolved violation or cycle lost a module (#1264).

Deleting a module clears its findings the same way fixing them does. Every
surface names the modules that are gone, and names none when the file stayed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import compute_diff, take_snapshot
from archy.graph import build_graph
from archy.mcp_runs import run_diff
from tests.git_helpers import git, init_git_repo

_CONFIG = (
    "layers:\n  schema: {modules: [app.schema.**]}\n  service: {modules: [app.service.**]}\n"
    "forbid:\n  - {from: schema, to: service}\n"
)
_VALIDATOR = "app.schema.validator"
_CORE = "app.service.core"
_NOTE = f"  [no longer in the tree: {_VALIDATOR}]"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _committed(root: Path, files: dict[str, str]) -> Path:
    _write(root, {"archy.yaml": _CONFIG, **files})
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


@pytest.fixture
def layered(tmp_path: Path) -> Path:
    """`app.schema.validator` imports `app.service.core`, which the config forbids.
    `app.schema.other` keeps the schema layer alive when the validator goes."""
    return _committed(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/schema/__init__.py": "",
            "app/schema/validator.py": "from app.service import core\n",
            "app/schema/other.py": "X = 1\n",
            "app/service/__init__.py": "",
            "app/service/core.py": "Y = 1\n",
        },
    )


@pytest.fixture
def cyclic(tmp_path: Path) -> Path:
    """`pkg.a` and `pkg.b` import each other; `pkg.c` is outside the cycle."""
    return _committed(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg import b\n",
            "pkg/b.py": "from pkg import a\n",
            "pkg/c.py": "Z = 1\n",
        },
    )


def _surfaces(root: Path) -> tuple[str, dict, dict]:
    """The CLI text, the CLI JSON and the MCP payload as it is sent."""
    text = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])
    raw = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--format", "json"])
    assert (text.exit_code, raw.exit_code) == (0, 0), text.output + raw.output
    return text.output, json.loads(raw.output), run_diff(root, since="HEAD").model_dump()


def _improvement(payload: dict, kind: str) -> dict:
    (item,) = [i for i in payload["summary"]["top_improvements"] if i["kind"] == kind]
    return item


def test_a_violation_resolved_by_deleting_its_module_says_so_on_every_surface(layered: Path):
    (layered / "app/schema/validator.py").unlink()

    text, cli, mcp = _surfaces(layered)

    row = f"  - {_VALIDATOR} -> {_CORE}  resolved (schema -> service){_NOTE}"
    assert row in text.splitlines()
    description = (
        f"layer violation resolved: {_VALIDATOR} -> {_CORE} (schema -> service); "
        f"module {_VALIDATOR} is no longer in the tree"
    )
    assert f"  risk=0.00  {description}" in text.splitlines()
    for payload in (cli, mcp):
        assert len(payload["violations"]["resolved"]) == 1
        assert list(payload["violations"]["removed_modules"]) == [_VALIDATOR]
        item = _improvement(payload, "violation_resolved")
        assert item["description"] == description
        assert item["prompt"] == (
            f"The module {_VALIDATOR} is no longer in the tree. "
            "Confirm what it did was meant to go, not only the finding."
        )


def test_a_violation_resolved_by_removing_the_import_names_no_module(layered: Path):
    """The file stays, so nothing is said about a module, and the question is the
    one about the dependency. `app.schema.other` is deleted in the same change and
    was in no violation, so it is not named either."""
    (layered / "app/schema/validator.py").write_text("X = 2\n")
    (layered / "app/schema/other.py").unlink()

    text, cli, mcp = _surfaces(layered)

    assert f"  - {_VALIDATOR} -> {_CORE}  resolved (schema -> service)" in text.splitlines()
    assert "no longer in the tree" not in text
    for payload in (cli, mcp):
        assert len(payload["violations"]["resolved"]) == 1
        assert list(payload["violations"]["removed_modules"]) == []
        assert _improvement(payload, "violation_resolved")["prompt"] == (
            f"{_VALIDATOR} -> {_CORE} no longer crosses schema -> service. "
            "Confirm the dependency was meant to be removed."
        )


def test_only_the_violation_whose_module_went_is_marked(layered: Path):
    """Two violations at the base. One file is deleted and the other loses its
    import: each row and each summary item speaks for its own violation."""
    other = "app.schema.other"
    (layered / "app/schema/other.py").write_text("from app.service import core\n")
    git(layered, "commit", "-qam", "a second violation")
    (layered / "app/schema/validator.py").unlink()
    (layered / "app/schema/other.py").write_text("X = 1\n")

    text, cli, mcp = _surfaces(layered)

    rows = [line for line in text.splitlines() if "  resolved (schema -> service)" in line]
    assert sorted(rows) == [
        f"  - {other} -> {_CORE}  resolved (schema -> service)",
        f"  - {_VALIDATOR} -> {_CORE}  resolved (schema -> service){_NOTE}",
    ]
    for payload in (cli, mcp):
        assert list(payload["violations"]["removed_modules"]) == [_VALIDATOR]
        items = payload["summary"]["top_improvements"]
        prompts = {i["modules"][0]: i["prompt"] for i in items if i["kind"] == "violation_resolved"}
        assert prompts[_VALIDATOR].startswith(f"The module {_VALIDATOR} is no longer in the tree.")
        assert prompts[other].startswith(f"{other} -> {_CORE} no longer crosses")


def test_a_deleted_target_is_named_too(layered: Path):
    """Both ends go: the import and the module it named."""
    (layered / "app/schema/validator.py").write_text("X = 2\n")
    (layered / "app/service/core.py").unlink()

    text, cli, mcp = _surfaces(layered)

    assert f"  [no longer in the tree: {_CORE}]" in text
    assert list(cli["violations"]["removed_modules"]) == [_CORE]
    assert list(mcp["violations"]["removed_modules"]) == [_CORE]


def test_a_cycle_resolved_by_deleting_a_member_says_so_on_every_surface(cyclic: Path):
    (cyclic / "pkg/b.py").unlink()
    (cyclic / "pkg/a.py").write_text("A = 1\n")

    text, cli, mcp = _surfaces(cyclic)

    assert "  - cycle (resolved): pkg.a, pkg.b  [no longer in the tree: pkg.b]" in text.splitlines()
    for payload in (cli, mcp):
        resolved = [list(c["modules"]) for c in payload["cycles"]["resolved"]]
        assert resolved == [["pkg.a", "pkg.b"]]
        assert list(payload["cycles"]["removed_modules"]) == ["pkg.b"]
        item = _improvement(payload, "cycle_resolved")
        assert item["description"].endswith("; module pkg.b is no longer in the tree")
        assert item["prompt"].startswith("The module pkg.b is no longer in the tree. ")


def test_a_cycle_resolved_by_removing_an_import_names_no_module(cyclic: Path):
    """`pkg.c` is deleted in the same change and was in no resolved cycle, so it
    is not named either."""
    (cyclic / "pkg/b.py").write_text("B = 1\n")
    (cyclic / "pkg/c.py").unlink()

    text, cli, mcp = _surfaces(cyclic)

    assert "  - cycle (resolved): pkg.a, pkg.b" in text.splitlines()
    assert "no longer in the tree" not in text
    for payload in (cli, mcp):
        assert list(payload["cycles"]["removed_modules"]) == []
        assert (
            "Confirm this was the intended decoupling."
            in _improvement(payload, "cycle_resolved")["prompt"]
        )


def test_two_deleted_members_are_named_in_the_plural(cyclic: Path):
    (cyclic / "pkg/a.py").unlink()
    (cyclic / "pkg/b.py").unlink()

    text, cli, _ = _surfaces(cyclic)

    assert "  [no longer in the tree: pkg.a, pkg.b]" in text
    item = _improvement(cli, "cycle_resolved")
    assert item["description"].endswith("; modules pkg.a, pkg.b are no longer in the tree")


def test_a_baseline_without_a_module_list_names_nothing(layered: Path):
    """An older snapshot file did not record its modules. What it cannot show was
    there is not called removed."""
    before = take_snapshot(build_graph(layered), config_path=layered / "archy.yaml")
    assert _VALIDATOR in before.modules, "the fixture must record the module"
    (layered / "app/schema/validator.py").unlink()
    after = take_snapshot(build_graph(layered), config_path=layered / "archy.yaml")

    known = compute_diff(before, after)
    unknown = compute_diff(before.model_copy(update={"modules": ()}), after)

    assert known.violations.removed_modules == (_VALIDATOR,)
    assert len(unknown.violations.resolved) == 1
    assert unknown.violations.removed_modules == ()
