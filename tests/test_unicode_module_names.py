"""A module is one module however its name is composed (#1840).

On macOS a directory can be decomposed (NFD) on disk while git commits it, and an
import spells it, composed (NFC). Named from the disk as-is, `pké.a` matched no import:
the cycle below was missed in the working tree and found in a checkout of the same
commit, so `score --compare-to HEAD` on a clean tree reported it resolved.
"""

from __future__ import annotations

import os
import sys
import unicodedata
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import graph_discovery
from archy.cli import main
from archy.cycles import find_cycles
from archy.graph import build_graph
from archy.parser import parse_source
from tests.git_helpers import git, init_git_repo

NFC = "pk\u00e9"
NFD = unicodedata.normalize("NFD", NFC)


@pytest.fixture
def decomposed(tmp_path: Path) -> Path:
    """A package whose directory is NFD on disk; its two modules import each other
    by the composed name."""
    root = tmp_path / "repo"
    (root / NFD).mkdir(parents=True)
    (root / NFD / "__init__.py").write_text("")
    (root / NFD / "a.py").write_text(f"import {NFC}.b\n", encoding="utf-8")
    (root / NFD / "b.py").write_text(f"import {NFC}.a\n", encoding="utf-8")
    if os.listdir(root) != [NFD]:
        pytest.skip("this file system does not keep a decomposed name")
    return root


def _internal(root: Path) -> dict[str, str]:
    graph = build_graph(root)
    return {n: d["path"] for n, d in graph.nodes(data=True) if not d.get("external")}


def test_fixture_spellings_differ():
    assert NFC != NFD
    assert len(NFC) == 3
    assert len(NFD) == 4


def test_where_the_disk_may_decompose_a_module_is_named_composed(
    decomposed: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(graph_discovery, "_DISK_MAY_DECOMPOSE", True)

    modules = _internal(decomposed)
    cycles = find_cycles(build_graph(decomposed), min_size=2)

    assert sorted(modules) == [NFC, f"{NFC}.a", f"{NFC}.b"]
    assert [sorted(c.modules) for c in cycles] == [[f"{NFC}.a", f"{NFC}.b"]]
    # The path is still the one on disk: the file is read from there.
    assert Path(modules[f"{NFC}.a"]).parent.name == NFD


def test_where_the_disk_keeps_its_bytes_the_name_is_the_one_on_disk(
    decomposed: Path, monkeypatch: pytest.MonkeyPatch
):
    """Off macOS the decomposed directory is what git holds, and Python does not find
    it by the composed name, so the imports are no edge."""
    monkeypatch.setattr(graph_discovery, "_DISK_MAY_DECOMPOSE", False)

    assert sorted(_internal(decomposed)) == [NFD, f"{NFD}.a", f"{NFD}.b"]
    assert find_cycles(build_graph(decomposed), min_size=2) == []


def test_only_macos_is_taken_to_decompose():
    assert graph_discovery._DISK_MAY_DECOMPOSE is (sys.platform == "darwin")


def test_an_ascii_name_is_left_alone(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(graph_discovery, "_DISK_MAY_DECOMPOSE", True)

    assert graph_discovery._as_committed("pkg.mod") == "pkg.mod"
    assert graph_discovery._as_committed(f"{NFD}.a") == f"{NFC}.a"


@pytest.mark.skipif(sys.platform != "darwin", reason="git composes names only on macOS")
def test_a_clean_tree_compares_equal_to_its_own_commit(decomposed: Path):
    init_git_repo(decomposed)
    git(decomposed, "add", "-A")
    git(decomposed, "commit", "-qm", "base")

    result = CliRunner().invoke(main, ["score", str(decomposed), "--compare-to", "HEAD"])

    assert result.exit_code == 0, result.output
    assert "findings: 0 added, 0 resolved" in result.output
    assert "no change" in result.output


SPELLED = {
    "import": "import {}.b\n",
    "from": "from {}.b import x\n",
    "from, relative": "from .{}.b import x\n",
    "renamed": "import {}.b as m\n",
}


@pytest.mark.parametrize("statement", SPELLED.values(), ids=SPELLED.keys())
def test_an_import_names_the_same_module_however_the_source_composes_it(statement: str):
    """Python reads an identifier in NFKC, on every platform."""
    composed, decomposed = (
        parse_source(statement.format(name).encode()).imports for name in (NFC, NFD)
    )

    assert [ref.module for ref in decomposed] == [ref.module for ref in composed]
    assert composed[0].module.lstrip(".") == f"{NFC}.b"


def test_a_compatibility_form_names_the_plain_module():
    """`foo` written in fullwidth letters is the identifier `foo` to Python."""
    [ref] = parse_source("import \uff46\uff4f\uff4f\n".encode()).imports

    assert ref.module == "foo"
