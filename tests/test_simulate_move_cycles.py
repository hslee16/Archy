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
    "two modules that swap names": (
        *("--move", "pkg.a:pkg.t"),
        *("--move", "pkg.c:pkg.a"),
        *("--move", "pkg.t:pkg.c"),
    ),
}


@pytest.mark.parametrize("moves", RENAMES.values(), ids=RENAMES.keys())
def test_a_cycle_that_is_only_renamed_is_neither_new_nor_resolved(tmp_path: Path, moves):
    assert _cycles(tmp_path, *moves) == {"added": [], "resolved": [], "grown": []}


def _closing(root: Path, *args: str, files: dict[str, str] = FILES) -> list[tuple[str, str]]:
    edges = json.loads(_simulate(root, *args, files=files))["new_back_edges"]
    return [(edge["source"], edge["target"]) for edge in edges]


@pytest.mark.parametrize("moves", RENAMES.values(), ids=RENAMES.keys())
def test_a_rename_alone_adds_no_cycle_closing_edge(tmp_path: Path, moves):
    """`pkg.a <-> pkg.b` closed a cycle before the move, under the old names."""
    assert _closing(tmp_path, *moves) == []


def test_only_the_added_imports_are_new_cycle_closing_edges(tmp_path: Path):
    """The two imports of the renamed cycle are not new; the two added ones are."""
    assert _closing(tmp_path, *GROWS) == [("pkg.b2", "pkg.c"), ("pkg.c", "pkg.a")]


TWO_CYCLES = FILES | {"pkg/c.py": "import pkg.d\n", "pkg/d.py": "import pkg.c\n"}
SWAP_PAIRS = tuple(
    arg
    for old, new in (("a", "t"), ("c", "a"), ("t", "c"), ("b", "u"), ("d", "b"), ("u", "d"))
    for arg in ("--move", f"pkg.{old}:pkg.{new}")
)


def test_a_cycle_whose_names_another_cycle_takes_is_still_resolved(tmp_path: Path):
    """`a <-> b` and `c <-> d` swap names, then the first (now `c <-> d`) is cut.

    The cycle left is called `a, b`, the name of the one that was cut, and it is
    the other cycle: one resolved under its old names, none added.
    """
    found = json.loads(
        _simulate(tmp_path, *SWAP_PAIRS, "--remove", "pkg.c:pkg.d", files=TWO_CYCLES)
    )["cycles"]
    assert [c["modules"] for c in found["resolved"]] == [["pkg.a", "pkg.b"]]
    assert found["added"] == []


def test_a_new_cycle_under_a_renamed_cycles_old_names_is_added(tmp_path: Path):
    """`a <-> b` takes the names `c, d`; the modules now called `a, b` gain a cycle."""
    plan = (*SWAP_PAIRS, "--add", "pkg.a:pkg.b", "--add", "pkg.b:pkg.a")
    found = json.loads(_simulate(tmp_path, *plan, files=FILES | {"pkg/d.py": ""}))["cycles"]
    assert [c["modules"] for c in found["added"]] == [["pkg.a", "pkg.b"]]
    assert found["resolved"] == []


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
