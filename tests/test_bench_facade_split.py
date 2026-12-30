"""The graph edit of the facade study (#1164): what each arm leaves in the graph.

Every expected edge set is written out by hand from the fixture's source. Nothing
here reads a repository.
"""

from __future__ import annotations

import sys
from pathlib import Path

import networkx as nx
import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import facade_split as fs  # ty: ignore[unresolved-import]  (added to sys.path above)

# Lines:  1 import t1          5 def a      9 def c
#         2 from t2 import ..  6 def b     10 def d
#         3 import t3          (blank lines removed below so the numbers hold)
SOURCE = (
    "import t1\n"
    "from t2 import thing\n"
    "import t3\n"
    "from t4 import passed_on\n"
    "def a(): return t1.x\n"
    "def b(): return a()\n"
    "def c(): return thing\n"
    "def d(): return c()\n"
)
P1, P2 = "m_part1", "m_part2"


def edge(lines=(), names=None, **more) -> dict:
    return {**fs.PLAIN_EDGE, "lines": tuple(lines), "names": names, **more}


def graph_of(source: str = SOURCE) -> nx.DiGraph:
    """x takes `a`, y takes the whole module, z takes a name m only passes on."""
    graph = nx.DiGraph()
    graph.add_node("m", path="m.py", function_count=4, cc_sum=9, cc_max=3, cc_mean=2.25)
    for other in ("x", "y", "z", "t1", "t2", "t3", "t4"):
        graph.add_node(other, path=f"{other}.py", function_count=0)
    graph.add_edge("m", "t1", **edge([1]))
    graph.add_edge("m", "t2", **edge([2], ["thing"]))
    graph.add_edge("m", "t3", **edge([3]))
    graph.add_edge("m", "t4", **edge([4], ["passed_on"]))
    graph.add_edge("x", "m", **edge([1], ["a"]))
    graph.add_edge("y", "m", **edge([1]))
    graph.add_edge("z", "m", **edge([1], ["passed_on"]))
    return graph


def cut(source: str = SOURCE) -> dict[str, str]:
    return fs.halves(fs.definitions(source), "m")


def test_definitions_carry_their_span_with_decorators_and_what_they_name():
    source = "import os\n\n@wrap\n@other\ndef f():\n    return g\n\nG = f\n__all__ = ['f']\n"
    defs = fs.definitions(source)
    assert [(d.name, d.spans, d.refs) for d in defs] == [
        ("f", ((3, 6),), {"wrap", "other", "g"}),
        ("G", ((8, 8),), {"f"}),
    ]
    assert defs[0].covers(3) and defs[0].covers(6)
    assert not defs[0].covers(2) and not defs[0].covers(7)


def test_a_name_bound_twice_keeps_both_spans():
    (only,) = fs.definitions("X = one\n\nX = two\n")
    assert only.spans == ((1, 1), (3, 3))
    assert only.refs == {"one", "two"}
    assert only.covers(3) and not only.covers(2)


def test_code_lines_leave_out_blank_lines_and_comments_only():
    source = "# header\n\nx = 1  # trailing\n    # indented comment\n'''doc'''\n\n"
    assert fs.code_lines(source) == 2


def test_import_bindings_by_line():
    source = (
        "import a.b\n"
        "import c.d as e\n"
        "from f import g, h as i\n"
        "from j import *\n"
        "if FLAG:\n"
        "    import k\n"
        "try:\n"
        "    import l\n"
        "except ImportError:\n"
        "    import m\n"
        "def inner():\n"
        "    import n\n"
        "from o import (\n"
        "    p,\n"
        ")\n"
    )
    assert fs.import_bindings(source) == {
        1: {"a"},
        2: {"e"},
        3: {"g", "i"},
        4: set(),
        6: {"k"},
        8: {"l"},
        10: {"m"},
        13: {"p"},
        14: {"p"},
        15: {"p"},
    }


def test_halves_give_the_first_part_the_odd_definition():
    defs = fs.definitions("def a(): pass\ndef b(): pass\ndef c(): pass\n")
    assert fs.halves(defs, "pkg.m") == {
        "a": "pkg.m_part1",
        "b": "pkg.m_part1",
        "c": "pkg.m_part2",
    }


def test_arm_a_keeps_the_module_as_a_facade_over_both_parts():
    """a and b use t1, c and d use `thing` from t2, nothing uses t3 or `passed_on`.

    With the facade every importer still points at m, m points at both parts, each
    part takes the import its definitions use, and the two imports no definition
    uses stay on m.
    """
    out = fs.split_module(
        graph_of(), fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=True
    )
    assert set(out.edges()) == {
        ("x", "m"),
        ("y", "m"),
        ("z", "m"),
        ("m", P1),
        ("m", P2),
        (P1, "t1"),
        (P2, "t2"),
        ("m", "t3"),
        ("m", "t4"),
    }
    assert out.nodes["m"]["cc_sum"] == 9
    assert out.nodes[P1]["function_count"] == 0 and out.nodes[P2]["cc_sum"] == 0
    assert out.nodes[P1]["path"] is None


def test_arm_b_removes_the_module_and_points_each_importer_at_what_it_takes():
    """x takes `a`, which part 1 owns. y's names are unknown, so both parts. z takes
    `passed_on`, which m only imported from t4, so z goes to t4 itself. The import
    nothing uses (t3) and the one only passed on (t4) land on part 1."""
    out = fs.split_module(
        graph_of(), fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=False
    )
    assert "m" not in out
    assert set(out.edges()) == {
        ("x", P1),
        ("y", P1),
        ("y", P2),
        ("z", "t4"),
        (P1, "t1"),
        (P2, "t2"),
        (P1, "t3"),
        (P1, "t4"),
    }
    assert out.nodes[P1]["cc_sum"] == 9 and out.nodes[P1]["function_count"] == 4
    assert out.nodes[P2]["cc_sum"] == 0


def test_the_facade_costs_one_level_and_its_absence_none():
    """Longest chain before: x, m, t1 (2 links). Arm A: x, m, part, t1 (3). Arm B:
    x, part, t1 (2)."""
    graph = graph_of()
    arm_a = fs.split_module(graph, fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=True)
    arm_b = fs.split_module(
        graph, fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=False
    )
    assert nx.dag_longest_path_length(graph) == 2
    assert nx.dag_longest_path_length(arm_a) == 3
    assert nx.dag_longest_path_length(arm_b) == 2


def test_the_input_graph_is_not_changed():
    graph = graph_of()
    before = (set(graph.nodes()), set(graph.edges()))
    fs.split_module(graph, fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=False)
    assert (set(graph.nodes()), set(graph.edges())) == before


def test_a_part_that_names_the_other_gets_an_edge_to_it():
    source = SOURCE.replace("def d(): return c()", "def d(): return c() + a()")
    for facade in (True, False):
        out = fs.split_module(
            graph_of(source),
            fs.Cut(module="m", source=source, assignment=cut(source)),
            facade=facade,
        )
        assert out.has_edge(P2, P1) and not out.has_edge(P1, P2)


def test_a_link_in_either_single_direction_is_not_a_cycle():
    """b, in part 1, names c, in part 2: one direction only, so the split stands."""
    source = SOURCE.replace("def b(): return a()", "def b(): return a() + c()")
    cut_ = fs.Cut(module="m", source=source, assignment=cut(source))
    out = fs.split_module(graph_of(source), cut_, facade=True)
    assert out.has_edge(P1, P2) and not out.has_edge(P2, P1)


def test_parts_that_name_each_other_are_refused():
    source = SOURCE.replace("def a(): return t1.x", "def a(): return t1.x + d()").replace(
        "def d(): return c()", "def d(): return c() + b()"
    )
    with pytest.raises(fs.SplitRefused):
        fs.split_module(
            graph_of(source), fs.Cut(module="m", source=source, assignment=cut(source)), facade=True
        )


def test_an_import_inside_a_definition_goes_with_that_definition():
    """t5 is imported on line 8, inside d, and binds nothing at module level; a call
    into t6 is recorded on line 7, inside c. Both are in part 2, and neither edge
    falls back to part 1, where an import nobody uses would go."""
    graph = graph_of()
    graph.add_edge("m", "t5", **edge([8], deferred=True))
    graph.add_edge("m", "t6", **edge([], call_lines=(7,), call_count=1))
    out = fs.split_module(graph, fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=False)
    assert out.has_edge(P2, "t5") and not out.has_edge(P1, "t5")
    assert out.has_edge(P2, "t6") and not out.has_edge(P1, "t6")
    assert out.edges[P2, "t5"]["deferred"] is True


def test_a_definition_left_out_of_the_assignment_stays_behind_the_facade():
    """Only c and d move. a and b stay in m, so m keeps t1 and also imports the part."""
    assignment = {"c": "m_checks", "d": "m_checks"}
    out = fs.split_module(
        graph_of(), fs.Cut(module="m", source=SOURCE, assignment=assignment), facade=True
    )
    assert set(out.successors("m")) == {"m_checks", "t1", "t3", "t4"}
    assert set(out.successors("m_checks")) == {"t2"}


@pytest.mark.parametrize(
    ("assignment", "facade"),
    [
        ({}, True),
        ({"a": "m"}, True),
        ({"a": "m_part1", "b": "m_part1", "c": "m", "d": "m"}, False),
    ],
)
def test_a_split_that_moves_nothing_or_strands_a_definition_is_refused(assignment, facade):
    with pytest.raises(fs.SplitRefused):
        fs.split_module(
            graph_of(), fs.Cut(module="m", source=SOURCE, assignment=assignment), facade=facade
        )


def test_a_self_import_is_dropped_and_an_importer_is_never_pointed_at_itself():
    """t4 imports m and takes the name m passed on from t4: without the facade that
    would be t4 importing itself, which is not an edge."""
    graph = graph_of()
    graph.add_edge("m", "m", **edge([1]))
    graph.add_edge("t4", "m", **edge([1], ["passed_on"]))
    out = fs.split_module(graph, fs.Cut(module="m", source=SOURCE, assignment=cut()), facade=False)
    assert not out.has_edge("t4", "t4")
    assert not any(u == v for u, v in out.edges())
