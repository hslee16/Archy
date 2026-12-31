"""A scan's caveats have one reader and one writer (#1906)."""

from __future__ import annotations

import re
from pathlib import Path

import networkx as nx

from archy.graph import build_graph
from archy.scan_caveats import NamespaceGap, ScanCaveats, record_scan_caveats, scan_caveats

SRC = Path(__file__).resolve().parent.parent / "src" / "archy"
KEYS = ("unreadable_dirs", "unparsed_files", "namespace_gaps")
# A read or a write of one of the keys, on any receiver and in either quote
# style: `g.graph.get("unparsed_files", ())`, `scan['unparsed_files']`,
# `attrs.get("unparsed_files")`. A graph's metadata is often held under another
# name, so the receiver is not part of the pattern.
DIRECT_ACCESS = re.compile(
    r"""(?:\.(?:get|pop|setdefault)\(|\[)\s*["'](?:""" + "|".join(KEYS) + r""")["']"""
)
# The one owner of the keys, and a reader of a saved DSM file's JSON.
ALLOWED = {"scan_caveats.py", "dsm_io.py"}


def test_a_scan_s_unparsed_file_is_read_back_by_name(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "good.py").write_text("X = 1\n")
    (pkg / "bad.py").write_text("def broken(:\n")

    caveats = scan_caveats(build_graph(tmp_path))

    assert caveats.unparsed_files == ("pkg/bad.py",)
    assert caveats.unreadable_dirs == ()
    assert caveats.namespace_gaps == ()


def test_a_graph_built_by_hand_has_no_caveats():
    assert scan_caveats(nx.DiGraph()) == ScanCaveats()
    assert ScanCaveats() == ScanCaveats((), (), ())


def test_what_is_recorded_is_what_is_read_field_by_field():
    gap = NamespaceGap(name="acme", directories=("src/acme",), packages=("core",), importers=2)
    written = ScanCaveats(
        unreadable_dirs=("locked",), unparsed_files=("pkg/bad.py",), namespace_gaps=(gap,)
    )
    graph = nx.DiGraph()

    record_scan_caveats(graph, written)

    assert scan_caveats(graph) == written
    # Three different values, so a reader that swapped two fields would show.
    assert scan_caveats(graph).unreadable_dirs == ("locked",)
    assert scan_caveats(graph).namespace_gaps == (gap,)
    # The keys are the ones `archy graph --format json` and older callers know.
    assert {key: graph.graph[key] for key in KEYS} == {
        "unreadable_dirs": ("locked",),
        "unparsed_files": ("pkg/bad.py",),
        "namespace_gaps": (gap,),
    }


def test_the_guard_pattern_sees_the_forms_it_is_there_to_refuse():
    for line in (
        'x = graph.graph.get("unparsed_files", ())',
        "x = g.graph['unreadable_dirs']",
        'graph.graph["namespace_gaps"] = gaps',
        'x = tuple(graph.graph.get( "unparsed_files" ))',
        'x = scan.get("unreadable_dirs", ())',
        'x = base.graph_attrs.get("unparsed_files", ())',
        'graph.graph.pop("unparsed_files")',
        'graph.graph.setdefault("namespace_gaps", ())',
    ):
        assert DIRECT_ACCESS.search(line), line
    assert not DIRECT_ACCESS.search('x = graph.graph.get("root")')
    assert not DIRECT_ACCESS.search("x = scan_caveats(graph).unparsed_files")


def test_no_other_module_reads_or_writes_the_caveat_keys_directly():
    """Every result goes through `scan_caveats`, so a misspelt key is a
    missing attribute and not an empty tuple that reads as a clean scan."""
    modules = sorted(SRC.rglob("*.py"))
    assert len(modules) > 100, "the scan of archy's own source found too little to mean anything"

    offenders = {
        str(path.relative_to(SRC)): DIRECT_ACCESS.findall(path.read_text(encoding="utf-8"))
        for path in modules
        if path.name not in ALLOWED and DIRECT_ACCESS.search(path.read_text(encoding="utf-8"))
    }

    assert offenders == {}
