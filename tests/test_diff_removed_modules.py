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
from archy.cli_render_compare import _capped, _code, _plain
from archy.diff import compute_diff, take_snapshot
from archy.graph import build_graph
from archy.mcp_runs import run_diff, run_simulate
from archy.simulate import EdgeSpec
from tests.git_helpers import git, init_git_repo

_CONFIG = (
    "layers:\n  schema: {modules: [app.schema.**]}\n  service: {modules: [app.service.**]}\n"
    "forbid:\n  - {from: schema, to: service}\n"
)
_VALIDATOR = "app.schema.validator"
_CORE = "app.service.core"
_NOTE = f"  [no longer scanned: {_VALIDATOR}]"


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
        f"module {_VALIDATOR} is no longer scanned"
    )
    assert f"  risk=0.00  {description}" in text.splitlines()
    for payload in (cli, mcp):
        assert len(payload["violations"]["resolved"]) == 1
        assert list(payload["violations"]["removed_modules"]) == [_VALIDATOR]
        item = _improvement(payload, "violation_resolved")
        assert item["description"] == description
        assert item["prompt"] == (
            f"{_VALIDATOR} -> {_CORE} no longer crosses schema -> service. "
            "Confirm the dependency was meant to be removed. "
            f"The module {_VALIDATOR} is no longer scanned. "
            "If that was a deletion, confirm what the code did was meant to go."
        )


def test_a_violation_resolved_by_removing_the_import_names_no_module(layered: Path):
    """The file stays, so nothing is said about a module, and the question is the
    one about the dependency. `app.schema.other` is deleted in the same change and
    was in no violation, so it is not named either."""
    (layered / "app/schema/validator.py").write_text("X = 2\n")
    (layered / "app/schema/other.py").unlink()

    text, cli, mcp = _surfaces(layered)

    assert f"  - {_VALIDATOR} -> {_CORE}  resolved (schema -> service)" in text.splitlines()
    assert "no longer scanned" not in text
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
        assert f"The module {_VALIDATOR} is no longer scanned." in prompts[_VALIDATOR]
        assert "no longer scanned" not in prompts[other]
        assert prompts[other].startswith(f"{other} -> {_CORE} no longer crosses")


def test_a_deleted_target_is_named_too(layered: Path):
    """The import is removed and the module it named is deleted: the target alone is named."""
    (layered / "app/schema/validator.py").write_text("X = 2\n")
    (layered / "app/service/core.py").unlink()

    text, cli, mcp = _surfaces(layered)

    assert f"  [no longer scanned: {_CORE}]" in text
    assert list(cli["violations"]["removed_modules"]) == [_CORE]
    assert list(mcp["violations"]["removed_modules"]) == [_CORE]
    assert f"(rule schema -> service) (no longer scanned: {_CORE})" in _compared(layered)


def test_a_cycle_resolved_by_deleting_a_member_says_so_on_every_surface(cyclic: Path):
    (cyclic / "pkg/b.py").unlink()
    (cyclic / "pkg/a.py").write_text("A = 1\n")

    text, cli, mcp = _surfaces(cyclic)

    assert "  - cycle (resolved): pkg.a, pkg.b  [no longer scanned: pkg.b]" in text.splitlines()
    for payload in (cli, mcp):
        resolved = [list(c["modules"]) for c in payload["cycles"]["resolved"]]
        assert resolved == [["pkg.a", "pkg.b"]]
        assert list(payload["cycles"]["removed_modules"]) == ["pkg.b"]
        item = _improvement(payload, "cycle_resolved")
        assert item["description"].endswith("; module pkg.b is no longer scanned")
        assert item["prompt"] == (
            "Cycle pkg.a, pkg.b is gone. Confirm this was the intended decoupling. "
            "The module pkg.b is no longer scanned. "
            "If that was a deletion, confirm what the code did was meant to go."
        )


def test_a_cycle_resolved_by_removing_an_import_names_no_module(cyclic: Path):
    """`pkg.c` is deleted in the same change and was in no resolved cycle, so it
    is not named either."""
    (cyclic / "pkg/b.py").write_text("B = 1\n")
    (cyclic / "pkg/c.py").unlink()

    text, cli, mcp = _surfaces(cyclic)

    assert "  - cycle (resolved): pkg.a, pkg.b" in text.splitlines()
    assert "no longer scanned" not in text
    for payload in (cli, mcp):
        assert list(payload["cycles"]["removed_modules"]) == []
        prompt = _improvement(payload, "cycle_resolved")["prompt"]
        assert prompt.endswith("Confirm this was the intended decoupling.")


def test_two_deleted_members_are_named_in_the_plural(cyclic: Path):
    (cyclic / "pkg/a.py").unlink()
    (cyclic / "pkg/b.py").unlink()

    text, cli, _ = _surfaces(cyclic)

    assert "  [no longer scanned: pkg.a, pkg.b]" in text
    assert list(cli["cycles"]["removed_modules"]) == ["pkg.a", "pkg.b"]
    item = _improvement(cli, "cycle_resolved")
    assert item["description"].endswith("; modules pkg.a, pkg.b are no longer scanned")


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


def _compared(root: Path, *extra: str) -> str:
    done = CliRunner().invoke(main, ["score", str(root), "--compare-to", "HEAD", *extra])
    assert done.exit_code == 0, done.output
    return done.output


def test_score_compare_to_marks_the_same_rows_in_text_and_in_markdown(cyclic: Path):
    """`score --compare-to` renders the same report with its own rows."""
    (cyclic / "pkg/b.py").unlink()
    (cyclic / "pkg/a.py").write_text("A = 1\n")

    assert "cycle: pkg.a, pkg.b (no longer scanned: pkg.b)" in _compared(cyclic)
    markdown = _compared(cyclic, "--format", "markdown")
    assert "cycle: `pkg.a`, `pkg.b` (no longer scanned: `pkg.b`)" in markdown


def test_score_compare_to_marks_a_violation_whose_module_went_and_no_other(layered: Path):
    other = "app.schema.other"
    (layered / "app/schema/other.py").write_text("from app.service import core\n")
    git(layered, "commit", "-qam", "a second violation")
    (layered / "app/schema/validator.py").unlink()
    (layered / "app/schema/other.py").write_text("X = 1\n")

    rows = [line for line in _compared(layered).splitlines() if "layer violation: " in line]

    assert len(rows) == 2
    (gone,) = [row for row in rows if _VALIDATOR in row]
    (kept,) = [row for row in rows if other in row]
    assert gone.endswith(f"(rule schema -> service) (no longer scanned: {_VALIDATOR})")
    assert kept.endswith("(rule schema -> service)")
    markdown = _compared(layered, "--format", "markdown")
    assert f"(rule `schema -> service`) (no longer scanned: `{_VALIDATOR}`)" in markdown
    assert "app/schema" not in kept + gone, "a resolved row names no line: the code is gone"


def test_a_renamed_module_is_named_and_the_ordinary_question_is_still_asked(cyclic: Path):
    """A rename is not told from a deletion: the old name is no longer scanned, the
    cycle comes back under the new one, and the prompt asks without assuming."""
    git(cyclic, "mv", "pkg/b.py", "pkg/b2.py")
    (cyclic / "pkg/a.py").write_text("from pkg import b2\n")

    text, cli, _ = _surfaces(cyclic)

    assert "  - cycle (resolved): pkg.a, pkg.b  [no longer scanned: pkg.b]" in text.splitlines()
    assert [list(c["modules"]) for c in cli["cycles"]["added"]] == [["pkg.a", "pkg.b2"]]
    prompt = _improvement(cli, "cycle_resolved")["prompt"]
    assert prompt.startswith("Cycle pkg.a, pkg.b is gone.")
    assert prompt.endswith("If that was a deletion, confirm what the code did was meant to go.")


def test_a_simulated_move_reports_no_module_as_gone(cyclic: Path):
    """Nothing is written and nothing is deleted: `pkg.b` only changes its name in
    the plan, so no surface of `simulate` says it is no longer scanned. The plan
    also drops an import, so that the cycle is resolved and its members are read
    (a cycle that is only renamed is not resolved, #1818)."""
    args = ["simulate", str(cyclic), "--move", "pkg.b:pkg.sub.b", "--remove", "pkg.sub.b:pkg.a"]
    text = CliRunner().invoke(main, args)
    raw = CliRunner().invoke(main, [*args, "--format", "json"])
    assert (text.exit_code, raw.exit_code) == (0, 0), text.output + raw.output
    cli = json.loads(raw.output)
    move = EdgeSpec.model_validate({"from": "pkg.b", "to": "pkg.sub.b"})
    cut = EdgeSpec.model_validate({"from": "pkg.sub.b", "to": "pkg.a"})
    mcp = run_simulate(cyclic, add=[], remove=[cut], move=[move]).model_dump()

    assert "no longer scanned" not in text.output
    for payload in (cli, mcp):
        assert [list(c["modules"]) for c in payload["cycles"]["resolved"]] == [["pkg.a", "pkg.b"]]
        assert list(payload["cycles"]["removed_modules"]) == []
        assert "no longer scanned" not in json.dumps(payload, default=str)


def test_of_two_resolved_cycles_only_the_one_that_lost_a_module_is_marked(cyclic: Path):
    """`pkg.a` and `pkg.b`, and `pkg.d` and `pkg.e`. The first cycle loses `pkg.b`;
    the second loses only an import. Every surface speaks for each cycle alone."""
    _write(cyclic, {"pkg/d.py": "from pkg import e\n", "pkg/e.py": "from pkg import d\n"})
    git(cyclic, "add", "-A")
    git(cyclic, "commit", "-qm", "a second cycle")
    (cyclic / "pkg/b.py").unlink()
    (cyclic / "pkg/a.py").write_text("A = 1\n")
    (cyclic / "pkg/e.py").write_text("E = 1\n")

    text, cli, mcp = _surfaces(cyclic)

    rows = [line for line in text.splitlines() if line.startswith("  - cycle (resolved): ")]
    assert sorted(rows) == [
        "  - cycle (resolved): pkg.a, pkg.b  [no longer scanned: pkg.b]",
        "  - cycle (resolved): pkg.d, pkg.e",
    ]
    for payload in (cli, mcp):
        assert list(payload["cycles"]["removed_modules"]) == ["pkg.b"]
        items = payload["summary"]["top_improvements"]
        said = {i["modules"][0]: i for i in items if i["kind"] == "cycle_resolved"}
        assert said["pkg.a"]["description"] == (
            "cycle resolved: pkg.a, pkg.b; module pkg.b is no longer scanned"
        )
        assert said["pkg.d"]["description"] == "cycle resolved: pkg.d, pkg.e"
        assert "no longer scanned" not in said["pkg.d"]["prompt"]
    markdown = _compared(cyclic, "--format", "markdown").splitlines()
    assert "- cycle: `pkg.a`, `pkg.b` (no longer scanned: `pkg.b`)" in markdown
    assert "- cycle: `pkg.d`, `pkg.e`" in markdown


def test_a_long_list_of_modules_is_cut_where_the_row_it_sits_on_is(tmp_path: Path):
    """A ring of 12 modules, 11 of them deleted. The summary names five and the
    markdown row ten, as each does for the cycle's own members; the text row and
    the payload keep all eleven."""
    names = [f"m{n:02d}" for n in range(1, 13)]
    ring = {
        f"pkg/{name}.py": f"from pkg import {after}\n"
        for name, after in zip(names, [*names[1:], names[0]], strict=True)
    }
    root = _committed(tmp_path, {"pkg/__init__.py": "", **ring})
    for name in names[:11]:
        (root / f"pkg/{name}.py").unlink()
    (root / "pkg/m12.py").write_text("X = 1\n")
    gone = [f"pkg.{name}" for name in names[:11]]

    text, cli, _ = _surfaces(root)

    assert list(cli["cycles"]["removed_modules"]) == gone
    assert f"  [no longer scanned: {', '.join(gone)}]" in text
    described = _improvement(cli, "cycle_resolved")["description"]
    assert described.endswith(f"; modules {', '.join(gone[:5])} (+6 more) are no longer scanned")
    quoted = ", ".join(f"`{name}`" for name in gone[:10])
    row = f"- cycle: {quoted} and 2 more (no longer scanned: {quoted} and 1 more)"
    assert row in _compared(root, "--format", "markdown").splitlines()
    assert f"(no longer scanned: {', '.join(gone)})" in _compared(root)


def test_ten_names_fit_a_markdown_row_and_the_eleventh_is_counted():
    names = [f"m{n}" for n in range(11)]
    assert _capped(names[:10], _code) == ", ".join(f"`{name}`" for name in names[:10])
    assert _capped(names, _code).endswith("`m9` and 1 more")
    assert _capped(names, _plain) == ", ".join(names)
