"""A cycle closed by a function-level or lazy import is labelled deferred (#1191).

The label and the ordering are all that change: the cycle still counts, and the
default cycle count is untouched. Each case has a control that is eager, so a
tagger that marks everything deferred goes red too.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.cycles import find_cycles
from archy.graph import build_graph
from archy.mcp import create_server
from archy.mcp_runs import run_cycles
from archy.parser import parse_source
from tests.mcp_helpers import call_tool as _call_tool


def _deferred(source: str) -> list[bool]:
    return [ref.deferred for ref in parse_source(source.encode()).imports]


def _project(root: Path, m: str, n: str) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "m.py").write_text(m, encoding="utf-8")
    (pkg / "n.py").write_text(n, encoding="utf-8")
    return root


def test_function_method_and_lambda_imports_are_deferred():
    assert _deferred("def f():\n    import a\n") == [True]
    assert _deferred("class C:\n    def f(self):\n        from a import b\n") == [True]
    assert _deferred("f = lambda: __import__('a')\n") == []  # not an import statement


def test_module_and_class_body_imports_are_not_deferred():
    assert _deferred("import a\n") == [False]
    assert _deferred("class C:\n    import a\n") == [False]
    assert _deferred("if x:\n    import a\n") == [False]
    assert _deferred("try:\n    import a\nexcept ImportError:\n    pass\n") == [False]


def test_a_pep810_lazy_import_is_deferred():
    assert _deferred("lazy import a\n") == [True]
    assert _deferred("lazy from a import b\n") == [True]
    assert _deferred("if x:\n    lazy import a\n") == [True]
    assert _deferred("import b\nlazy import a\n") == [False, True]


def test_main_guard_body_is_deferred_but_alternatives_are_not():
    assert _deferred('if __name__ == "__main__":\n    import a\nelse:\n    import b\n') == [
        True,
        False,
    ]
    assert _deferred("if '__main__' == __name__:\n    if x:\n        import a\n") == [True]
    assert _deferred('if __name__ == "__main__" or x:\n    import a\n') == [False]


def test_main_guard_cycle_is_deferred(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", 'if __name__ == "__main__":\n    import pkg.m\n')
    (cycle,) = find_cycles(build_graph(root))
    assert cycle.import_time is False
    assert cycle.deferred_edges == 1


def test_the_ticket_fixture_is_a_deferred_cycle(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "def g():\n    import pkg.m\n")
    (cycle,) = find_cycles(build_graph(root))
    assert cycle.import_time is False
    assert cycle.deferred_edges == 1
    assert [e.deferred for e in cycle.edges] == [False, True]


def test_an_all_eager_cycle_is_import_time(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "import pkg.m\n")
    (cycle,) = find_cycles(build_graph(root))
    assert cycle.import_time is True
    assert cycle.deferred_edges == 0


def test_one_eager_import_keeps_the_edge_eager(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "import pkg.m\ndef g():\n    import pkg.m\n")
    (cycle,) = find_cycles(build_graph(root))
    assert cycle.import_time is True
    assert [e.deferred for e in cycle.edges] == [False, False]


def test_a_deferred_cycle_sorts_after_an_import_time_one(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "def g():\n    import pkg.m\n")
    (root / "pkg" / "x.py").write_text("import pkg.y\n", encoding="utf-8")
    (root / "pkg" / "y.py").write_text("import pkg.x\n", encoding="utf-8")
    cycles = find_cycles(build_graph(root))
    assert [c.import_time for c in cycles] == [True, False]
    assert cycles[1].modules == ("pkg.m", "pkg.n")


def test_text_and_json_say_which_cycle_is_deferred(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "def g():\n    import pkg.m\n")
    text = CliRunner().invoke(main, ["cycles", str(root)])
    assert "(deferred: no import-time path)" in text.output
    assert text.output.count("[deferred]") == 1
    as_json = CliRunner().invoke(main, ["cycles", str(root), "--format", "json"])
    (cycle,) = json.loads(as_json.output)
    assert cycle["import_time"] is False
    assert cycle["deferred_edges"] == 1
    assert [e["deferred"] for e in cycle["edges"]] == [False, True]


def test_mcp_carries_the_label_on_the_wire(tmp_path: Path):
    root = _project(tmp_path, "import pkg.n\n", "def g():\n    import pkg.m\n")
    cycles = run_cycles(root, min_size=2, internal_only=True)
    assert isinstance(cycles, list)
    (cycle,) = cycles
    dumped = cycle.model_dump()
    assert dumped["import_time"] is False
    assert dumped["deferred_edges"] == 1
    assert [e["deferred"] for e in dumped["edges"]] == [False, True]
    _content, structured = _call_tool(create_server(), "archy_cycles", {"path": str(root)})
    assert structured is not None
    (wired,) = structured["result"]
    assert wired["import_time"] is False
    assert wired["deferred_edges"] == 1
