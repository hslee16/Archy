"""`roots:` is read against the scanned directory, wherever the config is (#1587)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check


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


@pytest.mark.parametrize("command", ["check", "cycles"])
def test_a_discovered_parent_config_is_read_the_same_by_every_command(tmp_path: Path, command: str):
    """Only `--config` changes the base; a discovered config keeps one for all."""
    (tmp_path / "sub" / "tools").mkdir(parents=True)
    (tmp_path / "sub" / "tools" / "__init__.py").write_text("")
    (tmp_path / "archy.yaml").write_text("layers:\n  t: {modules: [tools.**]}\nroots: [tools]\n")

    result = CliRunner().invoke(main, [command, str(tmp_path / "sub")])

    assert result.exit_code == 2
    assert "does not exist" in result.output
