"""An empty result must not read as a pass, in any renderer (#1540).

Each command that renders a scan result runs over a project with no modules, or
with a name that matches nothing, and its output has to say so. The renderers each run calls are
recorded, so a new `_to_text` or `_to_dict` that no run reaches and no
allowlist explains fails the last test.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main

SRC = Path(__file__).parent.parent / "src" / "archy"

_CONFIG = """\
layers:
  core:
    modules: [core.**]
  ui:
    modules: [ui.**]
forbid:
  - from: core
    to: ui
"""


def _config_json(payload: dict) -> bool:
    return payload["coverage"]["edges_total"] == 0


def _ranking_empty(payload: dict) -> bool:
    return payload["modules_scanned"] == 0 and "nothing was analysed" in payload["note"]


# (id, argv, what the text output must contain, what the JSON payload must say).
# `None` for JSON means the command's JSON is covered below or does not exist.
EMPTY_SCAN = [
    ("brief", ["brief", "."], "0 module(s)", _config_json),
    ("check", ["check", "."], "no rule here can fire", _config_json),
    ("conventions", ["conventions", "."], "0 module(s)", lambda p: p["modules_scanned"] == 0),
    ("cycles", ["cycles", "."], "nothing was checked", None),
    ("score", ["score", "."], "vacuous", lambda p: p["modules_scanned"] == 0),
    ("health", ["health", "."], "0 of 0 file(s)", lambda p: p["files_scanned"] == 0),
    ("graph", ["graph", "."], "0 internal module(s)", lambda p: p["nodes"] == []),
    ("dsm", ["dsm", "."], "empty graph", lambda p: p["n"] == 0),
    (
        "impact",
        ["impact", ".", "--file", "gone.py"],
        "nothing analysed",
        lambda p: p["nothing_resolved"],
    ),
    ("affected", ["affected", ".", "gone.py"], "deleted or renamed", None),
    (
        "simulate",
        ["simulate", ".", "--add", "a:b"],
        "nothing simulated",
        lambda p: p["applied"]["unresolved"],
    ),
    ("diff", ["diff", "."], "baseline has no Python module", lambda p: p["baseline_empty"]),
    ("hotspots", ["hotspots", "."], "nothing was analysed", _ranking_empty),
    ("coupling", ["coupling", "."], "nothing was analysed", _ranking_empty),
    ("duplicates", ["duplicates", "."], "nothing was analysed", _ranking_empty),
    (
        "what-to-refactor-next",
        ["what-to-refactor-next", "."],
        "nothing was analysed",
        _ranking_empty,
    ),
    ("snapshot", ["snapshot", "."], "nothing was scored", None),
]

AFFECTED_JSON = ["affected", ".", "gone.py", "--json"]
CYCLES_JSON = ["cycles", ".", "--format", "json"]

# `diff --strict` refuses an empty baseline, in both formats, rather than pass.
STRICT_DIFF = ["diff", ".", "--strict", "--baseline", "base.json"]

# A name that matches nothing, on a project that does have modules.
UNRESOLVED = [
    ("conventions", ["conventions", ".", "--module", "nope"], 2, "no module 'nope'"),
    ("dsm", ["dsm", ".", "--focus", "nope"], 2, "is not an internal module"),
    ("hotspots", ["hotspots", ".", "--functions", "nope.py"], 2, "No file 'nope.py'"),
    ("impact", ["impact", ".", "--file", "nope.py"], 0, "nothing analysed"),
    ("affected", ["affected", ".", "nope.py"], 0, "deleted or renamed"),
    ("simulate", ["simulate", ".", "--add", "nope:pkg.a"], 0, "nothing simulated"),
]

# Renderers no run above reaches, and why each cannot report an empty scan.
ALLOWLIST = {
    "_compare_to_text": "only `score --compare`, which needs a second tree",
    "_contracts_outcome_to_dict": "`check --contracts`; wraps the refusal or the verdict",
    "_contracts_outcome_to_text": "`check --contracts`; wraps the refusal or the verdict",
    "_contracts_to_dict": "needs a derived contract; an empty tree refuses first",
    "_contracts_to_text": "needs a derived contract; an empty tree refuses first",
    "_cycle_scan_to_dict": "only with a type-checking flag or a namespace gap; else a bare list",
    "_function_hotspots_to_dict": "needs a file to exist; a missing one refuses",
    "_function_hotspots_to_text": "needs a file to exist; a missing one refuses",
    "_gate_to_dict": "`score --strict` refuses an empty scan first, tested below",
    "_gate_to_text": "`score --strict` refuses an empty scan first, tested below",
    "_hop_to_text": "one row of a blast radius; never printed without rows",
    "_module_view_to_text": "needs the module to exist; a missing one refuses",
    "_reach_violations_to_text": "needs a `required:` violation",
    "_sdp_violations_to_text": "needs an SDP violation",
}


def _renderer_names() -> set[str]:
    names = set()
    for path in SRC.glob("cli_render_*.py"):
        for node in ast.parse(path.read_text()).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if node.name.startswith("_") and node.name.endswith(("_to_text", "_to_dict")):
                names.add(node.name)
    return names


def _commit(root: Path) -> Path:
    """The history commands refuse outside a repository, before they render."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for command in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-qm", "init"]):
        subprocess.run(["git", *command], cwd=root, check=True)
    return root


def _empty_project(tmp_path: Path) -> Path:
    (tmp_path / "archy.yaml").write_text(_CONFIG)
    root = _commit(tmp_path)
    # The two baselines `diff` reads: the local snapshot and a committed one.
    for extra in ([], ["--findings-only", "--out", str(root / "base.json")]):
        assert _invoke(["snapshot", str(root), *extra]).exit_code == 0
    return root


def _small_project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("x = 1\n")
    return _commit(tmp_path)


def _invoke(argv: list[str], seen: set[str] | None = None):
    """Run the CLI, adding to `seen` each renderer the run calls."""
    called = set() if seen is None else seen

    def profile(frame, event, _arg):
        if event == "call" and "cli_render_" in frame.f_code.co_filename:
            called.add(frame.f_code.co_name)

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        return CliRunner().invoke(main, argv)
    finally:
        sys.setprofile(previous)


@pytest.mark.parametrize(
    ("argv", "says"), [c[1:3] for c in EMPTY_SCAN], ids=[c[0] for c in EMPTY_SCAN]
)
def test_text_output_says_nothing_was_scanned(tmp_path, monkeypatch, argv, says):
    monkeypatch.chdir(_empty_project(tmp_path))
    result = _invoke(argv)
    assert result.exit_code == 0, result.output
    assert says in result.output


_JSON_CASES = [c for c in EMPTY_SCAN if c[3] is not None]


@pytest.mark.parametrize(
    ("argv", "says_empty"), [(c[1], c[3]) for c in _JSON_CASES], ids=[c[0] for c in _JSON_CASES]
)
def test_json_output_says_nothing_was_scanned(tmp_path, monkeypatch, argv, says_empty):
    monkeypatch.chdir(_empty_project(tmp_path))
    result = _invoke([*argv, "--format", "json"])
    assert result.exit_code == 0, result.output
    assert says_empty(json.loads(result.stdout))


def test_affected_and_cycles_json_say_nothing_was_scanned(tmp_path, monkeypatch):
    """Their JSON has no count: `affected` names the file, `cycles` warns on stderr."""
    monkeypatch.chdir(_empty_project(tmp_path))
    affected = json.loads(_invoke(AFFECTED_JSON).stdout)
    assert affected["deleted_reason"] and affected["impacted_tests"] == []
    cycles = _invoke(CYCLES_JSON)
    assert "nothing was checked" in cycles.stderr


def test_strict_score_refuses_an_empty_scan(tmp_path, monkeypatch):
    monkeypatch.chdir(_empty_project(tmp_path))
    result = _invoke(["score", ".", "--strict"])
    assert result.exit_code != 0
    assert "refusing to gate" in result.output


def test_strict_diff_refuses_an_empty_baseline(tmp_path, monkeypatch):
    monkeypatch.chdir(_empty_project(tmp_path))
    text = _invoke(STRICT_DIFF)
    assert text.exit_code == 1, text.output
    assert "strict diff refused" in text.output
    payload = json.loads(_invoke([*STRICT_DIFF, "--format", "json"]).stdout)
    assert payload["strict"]["refused"]


@pytest.mark.parametrize("case", UNRESOLVED, ids=[c[0] for c in UNRESOLVED])
def test_unresolved_name_is_not_a_clean_result(tmp_path, monkeypatch, case):
    _name, argv, code, says = case
    monkeypatch.chdir(_small_project(tmp_path))
    result = _invoke(argv)
    assert result.exit_code == code, result.output
    assert says in result.output


def test_every_renderer_is_swept_or_allowlisted(tmp_path, monkeypatch):
    monkeypatch.chdir(_empty_project(tmp_path))
    seen: set[str] = set()
    for _name, argv, _says, says_empty in EMPTY_SCAN:
        _invoke(argv, seen)
        if says_empty is not None:
            _invoke([*argv, "--format", "json"], seen)
    for argv in (AFFECTED_JSON, CYCLES_JSON):
        _invoke(argv, seen)
    for argv in (STRICT_DIFF, [*STRICT_DIFF, "--format", "json"]):
        _invoke(argv, seen)
    renderers = _renderer_names()
    swept = renderers & seen
    assert renderers - swept - set(ALLOWLIST) == set(), "add a sweep case or an allowlist reason"
    assert set(ALLOWLIST) - renderers == set(), "allowlisted renderer no longer exists"
    assert set(ALLOWLIST) & swept == set(), "allowlisted renderer is now swept"


@pytest.mark.parametrize("command", ["hotspots", "coupling", "duplicates", "what-to-refactor-next"])
def test_empty_ranking_is_distinct_from_a_scan_with_modules(tmp_path, monkeypatch, command):
    monkeypatch.chdir(_small_project(tmp_path))
    result = _invoke([command, ".", "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["modules_scanned"] == 2
    assert payload["total"] == 0
    assert "nothing was analysed" not in payload["note"]

    # Files still exist, but the configured scan excludes the only package.
    Path("archy.yaml").write_text("exclude: [pkg]\n")
    result = _invoke([command, ".", "--format", "json"])
    assert result.exit_code == 0, result.output
    assert _ranking_empty(json.loads(result.stdout))
    plain = _invoke([command, "."])
    assert plain.exit_code == 0, plain.output
    assert "nothing was analysed" in plain.output


def test_empty_snapshot_artifact_identifies_empty_scan(tmp_path, monkeypatch):
    monkeypatch.chdir(_empty_project(tmp_path))
    result = _invoke(["snapshot", ".", "--out", "out.json"])
    assert result.exit_code == 0
    payload = json.loads(Path("out.json").read_text())
    assert payload["modules"] == []
    assert payload["score"]["inputs"]["module_count"] == 0
