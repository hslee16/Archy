"""Every command refuses a bad config or an oversized scan in one line (#1870).

The conversion lives in `_ArchyGroup.invoke` alone. So the property is tested
directly: each registered command runs on a config it cannot use, and must exit 2
with its reason on stderr and no traceback. The commands come from Click's registry, so a new
one is run without anyone listing it, and one that needs arguments this file does
not know fails the last test until it is given some or a reason.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main

LAYERS = "layers:\n  app:\n    modules: [pkg.**]\n"

# What a command needs after its name and the path to get as far as reading the project.
ARGUMENTS = {
    "affected": ["pkg/a.py"],
    "impact": ["--file", "pkg/a.py"],
    "simulate": ["--add", "pkg.a:pkg.c"],
    "diff": ["--since", "HEAD"],
}

NEVER_READS_THE_PROJECT = {
    "index": "a group of cache commands; none scans",
    "install": "writes an agent's config and takes no project path",
    "uninstall": "removes what install wrote",
    "mcp": "starts the server",
    "trend": "reads recorded history only",
}

# A refused config is not a refusal here, on purpose.
GOES_ON_WITHOUT_THE_CONFIG = {
    "brief": "the briefing survives with the reason coverage is absent (#929)",
}

# The size guard is not applied, on purpose or by a known gap.
NOT_SIZE_GUARDED = {
    "health": "reads files one at a time and builds no graph",
    "contracts": "import-linter walks the tree itself, so the guard would protect nothing",
}

BAD_CONFIGS = {
    "not yaml": "layers: [oops\n",
    "an unknown key": "layerz: {}\n",
    "a pattern that cannot be matched": "layers:\n  app:\n    modules: ['pkg.[']\n",
    "a root that is no directory": LAYERS + "roots: [nope]\n",
}

SCANNING = sorted(set(main.commands) - set(NEVER_READS_THE_PROJECT))


def _project(root: Path, config: str) -> Path:
    (root / "pkg").mkdir()
    for name, body in (
        ("__init__.py", ""),
        ("a.py", "from pkg import b\n"),
        ("b.py", ""),
        ("c.py", ""),
    ):
        (root / "pkg" / name).write_text(body)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "start"], check=True)
    (root / "archy.yaml").write_text(config)
    return root


def _project_with_bad_head(root: Path, config: str) -> Path:
    """The config is good in the working tree and `config` at `HEAD`."""
    _project(root, config)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "the config"], check=True)
    (root / "archy.yaml").write_text(LAYERS)
    return root


def _run(command: str, root: Path, monkeypatch: pytest.MonkeyPatch) -> Result:
    monkeypatch.chdir(root)
    return CliRunner().invoke(main, [command, ".", *ARGUMENTS.get(command, [])])


def _is_one_line_refusal(result: Result) -> bool:
    """Exit 2 with the reason on stderr. An exception that escaped the command leaves
    itself in `result.exception` and exits 1."""
    return (
        result.exit_code == 2
        and isinstance(result.exception, SystemExit)
        and result.stderr.strip() != ""
        and "Traceback" not in result.output
    )


@pytest.mark.parametrize("command", SCANNING)
def test_the_command_runs_on_a_good_config(tmp_path: Path, monkeypatch, command: str):
    """The control: the arguments reach the scan, so a refusal below is the config's."""
    result = _run(command, _project(tmp_path, LAYERS), monkeypatch)

    assert not isinstance(result.exception, Exception), result.output
    assert result.exit_code in (0, 1), result.output


@pytest.mark.parametrize("config", BAD_CONFIGS.values(), ids=BAD_CONFIGS.keys())
@pytest.mark.parametrize("command", sorted(set(SCANNING) - set(GOES_ON_WITHOUT_THE_CONFIG)))
def test_a_config_that_cannot_be_used_is_refused(
    tmp_path: Path, monkeypatch, command: str, config: str
):
    result = _run(command, _project(tmp_path, config), monkeypatch)

    assert _is_one_line_refusal(result), (result.exit_code, result.exception, result.output)


@pytest.mark.parametrize("command", sorted(set(SCANNING) - set(NOT_SIZE_GUARDED)))
def test_a_scan_over_the_size_guard_is_refused(tmp_path: Path, monkeypatch, command: str):
    result = _run(command, _project(tmp_path, LAYERS + "max_modules: 1\n"), monkeypatch)

    assert _is_one_line_refusal(result), (result.exit_code, result.exception, result.output)
    assert "limit 1" in result.stderr


@pytest.mark.parametrize("config", BAD_CONFIGS.values(), ids=BAD_CONFIGS.keys())
def test_brief_goes_on_without_a_config_it_cannot_use(tmp_path: Path, monkeypatch, config: str):
    result = _run("brief", _project(tmp_path, config), monkeypatch)

    assert result.exit_code == 0, result.output
    assert result.exception is None


@pytest.mark.parametrize("command", sorted(NOT_SIZE_GUARDED))
def test_a_command_without_the_size_guard_does_not_crash_on_it(
    tmp_path: Path, monkeypatch, command: str
):
    result = _run(command, _project(tmp_path, LAYERS + "max_modules: 1\n"), monkeypatch)

    assert not isinstance(result.exception, Exception), result.output
    assert "limit 1" not in result.stderr


def test_every_exception_list_names_a_registered_command():
    listed = (
        set(ARGUMENTS)
        | set(NEVER_READS_THE_PROJECT)
        | set(GOES_ON_WITHOUT_THE_CONFIG)
        | set(NOT_SIZE_GUARDED)
    )

    assert listed - set(main.commands) == set(), "a listed command no longer exists"


AT_THE_REF = {
    "a config that cannot be used": "layers: [oops\n",
    "the size guard": LAYERS + "max_modules: 1\n",
}


@pytest.mark.parametrize("config", AT_THE_REF.values(), ids=AT_THE_REF.keys())
def test_a_base_ref_that_cannot_be_scanned_is_reported_not_refused(
    tmp_path: Path, monkeypatch, config: str
):
    """`score --compare-to` takes the error as the reason it did not compare. It is
    the one place a refusal is caught below the group for a reason of its own."""
    monkeypatch.chdir(_project_with_bad_head(tmp_path, config))

    result = CliRunner().invoke(main, ["score", ".", "--compare-to", "HEAD"])

    assert result.exit_code == 0, result.output
    assert "NOT COMPARED" in result.stdout


@pytest.mark.parametrize("config", AT_THE_REF.values(), ids=AT_THE_REF.keys())
def test_diff_since_a_ref_that_cannot_be_scanned_is_refused(
    tmp_path: Path, monkeypatch, config: str
):
    monkeypatch.chdir(_project_with_bad_head(tmp_path, config))

    result = CliRunner().invoke(main, ["diff", ".", "--since", "HEAD"])

    assert _is_one_line_refusal(result), (result.exit_code, result.exception, result.output)
    assert "the project at 'HEAD' could not be scanned" in result.stderr
