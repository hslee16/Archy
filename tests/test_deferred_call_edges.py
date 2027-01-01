"""A call-only edge resolved through a deferred import is deferred too (#2276).

`import pkg; pkg.sub.f()` adds a call edge to `pkg.sub` beside the import edge to
`pkg`. When the import is deferred, the call only runs when that import does, so
the cycle through `pkg.sub` has no import-time path. Each case has a control
that is eager, so a tagger that marks everything deferred goes red too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.cycles import find_cycles
from archy.graph import build_graph


def _call_only_project(root: Path, a_source: str) -> Path:
    """`a` calls into `pkg.sub` without importing it, and `pkg.sub` imports `a`."""
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "sub.py").write_text("import a\n\ndef f(): pass\ndef g(): pass\n", encoding="utf-8")
    (root / "a.py").write_text(a_source, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    "a_source",
    [
        "def main():\n    import pkg\n    pkg.sub.f()\n",
        'if __name__ == "__main__":\n    import pkg\n    pkg.sub.f()\n',
    ],
    ids=["function", "main-guard"],
)
def test_a_call_only_edge_through_a_deferred_import_is_deferred(tmp_path: Path, a_source: str):
    root = _call_only_project(tmp_path, a_source)
    graph = build_graph(root)
    edge = graph["a"]["pkg.sub"]
    assert edge["kinds"] == ("call",)
    assert edge["deferred"] is True
    (cycle,) = find_cycles(graph)
    assert cycle.import_time is False
    assert [e.deferred for e in cycle.edges] == [True, False]


def test_a_call_only_edge_through_an_eager_import_stays_import_time(tmp_path: Path):
    root = _call_only_project(tmp_path, "import pkg\npkg.sub.f()\n")
    graph = build_graph(root)
    edge = graph["a"]["pkg.sub"]
    assert edge["kinds"] == ("call",)
    assert edge["deferred"] is False
    (cycle,) = find_cycles(graph)
    assert cycle.import_time is True
    assert cycle.deferred_edges == 0


def test_an_eager_call_keeps_a_call_only_edge_import_time(tmp_path: Path):
    """One eager call to the same target is an import-time path (#1191)."""
    source = "import pkg as e\ndef main():\n    import pkg\n    pkg.sub.f()\ne.sub.g()\n"
    root = _call_only_project(tmp_path, source)
    graph = build_graph(root)
    assert graph["a"]["pkg.sub"]["deferred"] is False
    (cycle,) = find_cycles(graph)
    assert cycle.import_time is True


def test_a_type_checking_call_edge_does_not_keep_a_deferred_call_import_time(tmp_path: Path):
    """A call only a type checker follows leaves no runtime path; the deferred call decides."""
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    import pkg\n"
        "    pkg.sub.f()\n"
        "def main():\n"
        "    import pkg as alias\n"
        "    alias.sub.g()\n"
    )
    root = _call_only_project(tmp_path, source)
    graph = build_graph(root)
    edge = graph["a"]["pkg.sub"]
    assert (edge["type_checking_only"], edge["deferred"]) == (False, True)
    (cycle,) = find_cycles(graph)
    assert cycle.import_time is False
