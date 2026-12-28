"""`roots:` is read against the scanned directory, wherever the config is (#1587)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.graph_models import LayerConfigError
from archy.mcp import create_server
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check, run_health
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool


def _project(tmp_path: Path, *, decoy: bool) -> Path:
    for name, text in {
        "app/db.py": "",
        "app/main.py": "from app import db\n",
        "conf/a.yaml": "layers:\n  app: {modules: [app.**]}\nroots: [app]\n",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    if decoy:
        (tmp_path / "conf" / "app").mkdir()
    return tmp_path


@pytest.mark.parametrize("decoy", [False, True])
@pytest.mark.parametrize("extra", [[], ["--contracts"]])
def test_a_config_elsewhere_names_roots_under_the_scanned_directory(
    tmp_path: Path, extra: list[str], decoy: bool
):
    project = _project(tmp_path, decoy=decoy)
    args = ["check", str(project), "--config", str(project / "conf" / "a.yaml"), *extra]

    result = CliRunner().invoke(main, args)

    assert result.exit_code == 0, result.output
    assert "does not exist" not in result.output


def test_the_mcp_check_reads_them_the_same_way(tmp_path: Path):
    project = _project(tmp_path, decoy=False)

    payload = run_check(project, config_path=project / "conf" / "a.yaml")

    assert isinstance(payload, CheckPayload)
    assert payload.passed


def test_a_root_the_scanned_directory_lacks_is_still_refused(tmp_path: Path):
    project = _project(tmp_path, decoy=True)
    (project / "app" / "db.py").unlink()
    (project / "app" / "main.py").unlink()
    (project / "app").rmdir()

    result = CliRunner().invoke(
        main, ["check", str(project), "--config", str(project / "conf" / "a.yaml")]
    )

    assert result.exit_code == 2
    assert "does not exist" in result.output


@pytest.fixture
def subproject(tmp_path: Path) -> Path:
    """A namespace package in `sub/`, and the archy.yaml naming it one level up (#1832)."""
    tools = tmp_path / "sub" / "tools"
    tools.mkdir(parents=True)
    (tools / "db.py").write_text("")
    (tools / "main.py").write_text("from tools import db\n")
    (tmp_path / "archy.yaml").write_text("layers:\n  t: {modules: [tools.**]}\nroots: [tools]\n")
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path / "sub"


@pytest.mark.parametrize(
    "args",
    [
        ["affected", "tools/db.py"],
        ["brief"],
        ["check", "--contracts"],
        ["conventions"],
        ["cycles"],
        ["diff", "--since", "HEAD", "--strict"],
        ["health"],
        ["score"],
        ["score", "--compare-to", "HEAD"],
        ["simulate", "--add", "tools.db:tools.main"],
        ["snapshot"],
    ],
    ids=" ".join,
)
def test_a_config_above_the_scan_names_roots_under_the_scanned_directory(
    subproject: Path, args: list[str]
):
    command, *options = args
    result = CliRunner().invoke(main, [command, str(subproject), *options])

    assert result.exit_code == 0, result.output
    # `brief`, `score --compare-to` and `diff --since` report a config they cannot use.
    assert "does not exist" not in result.output


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("archy_brief", {}),
        ("archy_check", {"contracts": True}),
        ("archy_diff", {"since": "HEAD", "strict": True}),
        ("archy_health", {}),
        ("archy_simulate", {"add": [{"from": "tools.db", "to": "tools.main"}]}),
        ("archy_snapshot", {}),
    ],
)
def test_the_mcp_tools_read_them_the_same_way(subproject: Path, tool: str, args: dict):
    _, wire = call_tool(create_server(), tool, {"path": str(subproject), **args})

    assert wire is not None
    assert "does not exist" not in json.dumps(wire)


def test_the_rules_above_the_scan_judge_the_modules_under_it(subproject: Path):
    result = CliRunner().invoke(main, ["check", str(subproject), "--format", "json"])
    payload = run_check(subproject, config_path=None).model_dump(mode="json")

    assert json.loads(result.output)["coverage"]["layer_sizes"] == {"t": 2}
    assert payload["coverage"]["modules_matched"] == 2


def test_a_rule_added_above_the_scan_also_judges_the_ref(subproject: Path):
    """`diff --since` drops today's rules with a warning when it cannot read their config."""
    (subproject.parent / "archy.yaml").write_text(
        "layers:\n  a: {modules: [tools.main]}\n  b: {modules: [tools.db]}\n"
        "forbid:\n  - {from: a, to: b}\nroots: [tools]\n"
    )
    assert CliRunner().invoke(main, ["check", str(subproject)]).exit_code == 1

    args = ["diff", str(subproject), "--since", "HEAD", "--format", "json"]
    result = CliRunner().invoke(main, args)

    assert json.loads(result.stdout)["violations"]["added"] == []


@pytest.mark.parametrize("command", ["check", "cycles", "score"])
def test_a_directory_beside_the_config_does_not_stand_in_for_a_missing_root(
    subproject: Path, command: str
):
    (subproject / "tools").rename(subproject.parent / "tools")

    result = CliRunner().invoke(main, [command, str(subproject)])

    assert result.exit_code == 2
    assert f"does not exist (resolved to {subproject.resolve() / 'tools'})" in result.output


@pytest.mark.parametrize("holder", [".", "sub"])
def test_health_reads_part_of_a_project_wherever_its_roots_are(tmp_path: Path, holder: str):
    """`health` works on `sub/` when the roots are elsewhere: it names no module by them.

    The root is hidden, so the section naming a file in it also needs the walk to enter it.
    """
    for folder in ("sub", f"{holder}/.hidden/tools"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "m.py").write_text("def six(a, b, c, d, e, f):\n    return a\n")
    section = (tmp_path / holder / ".hidden/tools/m.py").relative_to(tmp_path).as_posix()
    (tmp_path / "archy.yaml").write_text(
        "roots: [.hidden/tools]\n"
        f"health: {{paths: {{{section}: {{smells: {{Large Method: {{threshold: 9}}}}}}}}}}\n"
    )
    expected = {"m.py", ".hidden/tools/m.py"} if holder == "sub" else {"m.py"}

    result = CliRunner().invoke(main, ["health", str(tmp_path / "sub"), "--format", "json"])

    assert result.exit_code == 0, result.output
    assert {finding["path"] for finding in json.loads(result.output)["findings"]} == expected
    assert {finding.path for finding in run_health(tmp_path / "sub").findings} == expected


def test_health_refuses_a_root_that_is_nowhere(subproject: Path):
    shutil.rmtree(subproject / "tools")

    result = CliRunner().invoke(main, ["health", str(subproject)])

    assert result.exit_code == 2
    assert f"does not exist (resolved to {subproject.resolve() / 'tools'})" in result.output


def test_health_names_the_bad_key_and_not_the_root_beside_the_config(subproject: Path):
    (subproject / "tools").rename(subproject.parent / "tools")
    with (subproject.parent / "archy.yaml").open("a") as config:
        config.write("health: {smells: {Large Methd: {threshold: 9}}}\n")

    result = CliRunner().invoke(main, ["health", str(subproject)])
    with pytest.raises(LayerConfigError) as refused:
        run_health(subproject)

    assert result.exit_code == 2
    for message in (result.output, str(refused.value)):
        assert "`Large Methd`" in message
        assert "does not exist" not in message
