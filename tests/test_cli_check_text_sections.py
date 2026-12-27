"""Each section of `check`'s text report, pinned on its own.

`_echo_check_text` renders the report one section at a time. These tests pin the
sections the rest of the suite reaches only through substring checks: the
unlayered listing, the blank line that sets the SDP block apart, and the
contracts handoff that must be absent once `--contracts` has run.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from tests.cli_helpers import _make_layered_project, _make_sdp_violating_project


def _check(project: Path, *args: str) -> list[str]:
    result = CliRunner().invoke(main, ["check", str(project), *args])
    return result.output.splitlines()


def test_show_unlayered_lists_each_unlayered_module_only_when_asked(tmp_path: Path):
    project = _make_layered_project(tmp_path, with_violation=False)
    (project / "myapp" / "loose.py").write_text("")
    (project / "myapp" / "stray.py").write_text("")

    listed = _check(project, "--show-unlayered")
    quiet = _check(project)

    assert "#     myapp.loose" in listed
    assert "#     myapp.stray" in listed
    assert not [line for line in quiet if line.startswith("#     myapp.")]


def test_sdp_block_is_set_apart_by_one_blank_line(tmp_path: Path):
    project = _make_sdp_violating_project(tmp_path)
    (project / "archy.yaml").write_text(
        "layers: {}\nforbid: []\nsdp:\n  enabled: true\n  mode: warn\n"
    )

    lines = _check(project)

    header = next(i for i, line in enumerate(lines) if "SDP violation" in line)
    assert lines[header - 1] == ""
    assert lines[header - 2] != ""
    assert lines[-1] == "# (sdp.mode=warn; not failing the gate)"


def test_contracts_handoff_is_shown_only_when_contracts_did_not_run(tmp_path: Path):
    project = _make_layered_project(tmp_path, with_violation=False)
    (project / "myapp" / "loose.py").write_text("")

    without = "\n".join(_check(project))
    with_contracts = "\n".join(_check(project, "--contracts"))

    handoff = "`archy check --contracts` evaluates them transitively"
    assert handoff in without
    assert handoff not in with_contracts
