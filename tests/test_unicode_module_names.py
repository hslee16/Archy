"""An import's name is read as Python reads an identifier, in NFKC (#1840).

A source file can write `pké` composed (NFC) or decomposed (NFD); Python folds both to
one identifier before it looks for the module. Read as written, the decomposed spelling
matched no module, so the import went to an external node and its edge was lost.
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path

import pytest

from archy.cycles import find_cycles
from archy.graph import build_graph
from archy.parser import parse_source

NFC = "pk\u00e9"
NFD = unicodedata.normalize("NFD", NFC)
LEAF_NFC = "m\u00e9"
LEAF_NFD = unicodedata.normalize("NFD", LEAF_NFC)


def test_fixture_spellings_differ():
    assert (len(NFC), len(NFD)) == (3, 4)
    assert (len(LEAF_NFC), len(LEAF_NFD)) == (2, 3)


SPELLED = {
    "import": "import {}.b\n",
    "from": "from {}.b import x\n",
    "from, relative": "from .{}.b import x\n",
    "renamed": "import {}.b as m\n",
}


@pytest.mark.parametrize("statement", SPELLED.values(), ids=SPELLED.keys())
def test_an_import_names_the_same_module_however_the_source_composes_it(statement: str):
    composed, decomposed = (
        parse_source(statement.format(name).encode()).imports for name in (NFC, NFD)
    )

    assert [ref.module for ref in decomposed] == [ref.module for ref in composed]
    assert composed[0].module.lstrip(".") == f"{NFC}.b"


def test_an_imported_name_is_read_the_same_way():
    [ref] = parse_source(f"from pkg import {LEAF_NFD}, plain\n".encode()).imports

    assert ref.imported_names == (LEAF_NFC, "plain")


def test_a_compatibility_form_names_the_plain_module():
    """`foo` written in fullwidth letters is the identifier `foo` to Python."""
    [ref] = parse_source("import \uff46\uff4f\uff4f\n".encode()).imports

    assert ref.module == "foo"


def test_an_ascii_name_is_untouched():
    [ref] = parse_source(b"from pkg.mod import name\n").imports

    assert (ref.module, ref.imported_names) == ("pkg.mod", ("name",))


@pytest.fixture
def composed_on_disk(tmp_path: Path) -> Path:
    """A package composed on disk, as git commits it, whose modules import each other
    in the decomposed spelling."""
    root = tmp_path / "repo"
    (root / NFC).mkdir(parents=True)
    (root / NFC / "__init__.py").write_text("")
    (root / NFC / "a.py").write_text(f"import {NFD}.b\n", encoding="utf-8")
    (root / NFC / "b.py").write_text(f"from {NFD} import a\n", encoding="utf-8")
    if os.listdir(root) != [NFC]:
        pytest.skip("this file system does not keep a composed name")
    return root


def test_decomposed_imports_reach_the_module_they_name(composed_on_disk: Path):
    graph = build_graph(composed_on_disk)

    assert [sorted(c.modules) for c in find_cycles(graph, min_size=2)] == [[f"{NFC}.a", f"{NFC}.b"]]
    assert not [n for n, d in graph.nodes(data=True) if d.get("external")]
