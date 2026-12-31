"""A finding is the same finding after `simulate --move` renames a module in it (#1818).

Each expected set is read off the fixture: `pkg.a` and `pkg.b` import each other.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cycles import Cycle
from archy.diff_sets import cycle_set_diff

FILES = {
    "pkg/__init__.py": "",
    "pkg/a.py": "import pkg.b\n",
    "pkg/b.py": "import pkg.a\n",
    "pkg/c.py": "",
}


def _simulate(root: Path, *args: str, fmt: str = "json", files: dict[str, str] = FILES) -> str:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    done = CliRunner().invoke(main, ["simulate", str(root), *args, "--format", fmt])
    assert done.exit_code == 0, done.output
    return done.output


def _cycles(root: Path, *args: str) -> dict[str, list[list[str]]]:
    found = json.loads(_simulate(root, *args))["cycles"]
    return {kind: [c["modules"] for c in found[kind]] for kind in ("added", "resolved", "grown")}


GROWS = ("--move", "pkg.b:pkg.b2", "--add", "pkg.b2:pkg.c", "--add", "pkg.c:pkg.a")


def test_a_cycle_that_is_renamed_and_grows_is_not_resolved(tmp_path: Path):
    assert _cycles(tmp_path, *GROWS) == {
        "added": [["pkg.a", "pkg.b2", "pkg.c"]],
        "resolved": [],
        "grown": [["pkg.a", "pkg.b"]],
    }


def test_the_text_does_not_call_it_an_improvement(tmp_path: Path):
    text = _simulate(tmp_path, *GROWS, fmt="text")
    assert "cycles +1/-0" in text
    assert "cycle resolved" not in text
    assert "new cycle: pkg.a, pkg.b2, pkg.c" in text


RENAMES = {
    "one module": ("--move", "pkg.b:pkg.b2"),
    "one module, twice": ("--move", "pkg.b:pkg.b2", "--move", "pkg.b2:pkg.b3"),
    "the package": ("--move", "pkg:newpkg"),
}


@pytest.mark.parametrize("moves", RENAMES.values(), ids=RENAMES.keys())
def test_a_cycle_that_is_only_renamed_is_neither_new_nor_resolved(tmp_path: Path, moves):
    assert _cycles(tmp_path, *moves) == {"added": [], "resolved": [], "grown": []}


def test_a_renamed_cycle_that_is_broken_is_resolved(tmp_path: Path):
    found = _cycles(tmp_path, "--move", "pkg.b:pkg.b2", "--remove", "pkg.b2:pkg.a")
    assert found == {"added": [], "resolved": [["pkg.a", "pkg.b"]], "grown": []}


def test_without_a_mapping_a_rename_still_reads_as_one_gone_and_one_new():
    """What `diff` across a real rename sees: it has no mapping to apply."""
    old = Cycle(modules=("pkg.a", "pkg.b"), edges=())
    new = Cycle(modules=("pkg.a", "pkg.b2"), edges=())
    found = cycle_set_diff((old,), (new,))
    assert (found.added, found.resolved, found.grown) == ((new,), (old,), ())


LAYERED = {
    "archy.yaml": (
        "layers:\n"
        '  low: {modules: ["pkg.low.**"]}\n'
        '  high: {modules: ["pkg.high.**"]}\n'
        "forbid:\n  - {from: low, to: high}\n"
    ),
    "pkg/__init__.py": "",
    "pkg/low/__init__.py": "",
    "pkg/low/l.py": "import pkg.high.h\n",
    "pkg/high/__init__.py": "",
    "pkg/high/h.py": "",
    "pkg/free/__init__.py": "",
}
SDP = {
    # `stable` has two dependents and imports `volatile`, which only fans out.
    "archy.yaml": 'layers:\n  all: {modules: ["app.**"]}\nsdp:\n  enabled: true\n',
    "app/__init__.py": "",
    "app/stable.py": "from app.volatile import V\n",
    "app/volatile.py": "import app.d1\nimport app.d2\nimport app.d3\nV = 1\n",
    "app/d1.py": "",
    "app/d2.py": "",
    "app/d3.py": "",
    "app/u1.py": "import app.stable\n",
    "app/u2.py": "import app.stable\n",
}
REQUIRED = {
    "archy.yaml": (
        "layers:\n"
        '  all: {modules: ["pkg.**"]}\n'
        "required:\n"
        '  - source: "pkg.cmd.*"\n'
        "    must_reach: pkg.registry\n"
        "    reason: commands need the registry\n"
    ),
    "pkg/__init__.py": "",
    "pkg/registry.py": "",
    "pkg/cmd/__init__.py": "",
    "pkg/cmd/x.py": "",
}
CARRIED = {
    "a layer violation": (LAYERED, "violations", "pkg.low.l:pkg.low.l2"),
    "a layer violation, by its target": (LAYERED, "violations", "pkg.high.h:pkg.high.h2"),
    "a stable-dependencies violation": (SDP, "sdp_violations", "app.stable:app.steady"),
    "a stable-dependencies violation, by its target": (
        SDP,
        "sdp_violations",
        "app.volatile:app.shaky",
    ),
    "a module that does not reach what it must": (
        REQUIRED,
        "required_violations",
        "pkg.cmd.x:pkg.cmd.y",
    ),
}


def _found(root: Path, files: dict[str, str], *args: str) -> dict:
    return json.loads(_simulate(root, *args, files=files))


@pytest.mark.parametrize(("files", "kind", "move"), CARRIED.values(), ids=CARRIED.keys())
def test_a_finding_on_a_renamed_module_is_neither_new_nor_resolved(
    tmp_path: Path, files: dict[str, str], kind: str, move: str
):
    found = _found(tmp_path, files, "--move", move)[kind]
    before = json.loads(
        CliRunner().invoke(main, ["check", str(tmp_path), "--format", "json"]).output
    )
    assert len(before[kind]) == 1, "the fixture must have the finding to carry"
    assert (found["added"], found["resolved"]) == ([], [])


def test_a_violation_whose_module_leaves_the_layer_is_resolved(tmp_path: Path):
    found = _found(tmp_path, LAYERED, "--move", "pkg.low.l:pkg.free.l")["violations"]
    assert found["added"] == []
    assert [(v["source"], v["target"]) for v in found["resolved"]] == [("pkg.low.l", "pkg.high.h")]
