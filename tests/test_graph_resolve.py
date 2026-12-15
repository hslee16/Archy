"""Tests for graph: resolve."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.cycles import find_cycles
from archy.graph import (
    _add_kind,
    _follow_reexport_chains,
    build_graph,
    graph_to_dict,
    resolve_relative_import,
)
from archy.impact import find_impact
from archy.parser import parse_file
from tests.graph_helpers import _edge, _internal_nodes, _mkpkg, _src_layout


@pytest.fixture
def initless_project(tmp_path: Path, pkg: Path) -> Path:
    (pkg / "plugins").mkdir()
    (pkg / "plugins" / "a.py").write_text("X = 1\ndef f(): return X\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "helper.py").write_text("Y = 1\ndef f(): return Y\n")
    return tmp_path


def test_from_initless_base_reaches_submodules(initless_project: Path):
    """CPython binds a and helper to pkg.plugins.a and tests.helper (#741)."""
    root = initless_project
    (root / "pkg" / "user.py").write_text("from pkg.plugins import a\nfrom tests import helper\n")

    g = build_graph(root)

    assert "pkg.plugins" not in g
    assert "pkg.plugins.a" in _internal_nodes(g)
    assert set(g.edges) == {("pkg.user", "pkg.plugins.a"), ("pkg.user", "tests.helper")}
    assert "tests" not in g
    for path in (root / "pkg" / "plugins" / "a.py", root / "tests" / "helper.py"):
        assert find_impact(g, [path]).impacted == ("pkg.user",)


def test_relative_from_initless_base_reaches_submodule(initless_project: Path):
    root = initless_project
    (root / "tests" / "test_a.py").write_text("from . import helper\n")

    g = build_graph(root)

    assert "tests.helper" in _internal_nodes(g)
    assert set(g.edges) == {("tests.test_a", "tests.helper")}
    assert "tests" not in g
    assert find_impact(g, [root / "tests" / "helper.py"]).impacted == ("tests.test_a",)


@pytest.mark.parametrize(
    ("source", "statement", "target"),
    [
        ("pkg/user.py", "from pkg.plugins import a as local", "pkg.plugins.a"),
        ("pkg/user.py", "from tests import helper as local", "tests.helper"),
        ("tests/test_a.py", "from . import helper as local", "tests.helper"),
    ],
)
def test_calls_through_initless_base_reach_submodule(
    initless_project: Path, source: str, statement: str, target: str
):
    (initless_project / source).write_text(f"{statement}\nlocal.f()\n")

    g = build_graph(initless_project)

    assert "pkg.plugins" not in g
    assert target in _internal_nodes(g)
    caller = source.removesuffix(".py").replace("/", ".")
    assert set(g.edges) == {(caller, target)}
    assert g[caller][target]["kinds"] == ("import", "call")
    assert g[caller][target]["call_count"] == 1
    assert g[caller][target]["call_lines"] == (2,)


def test_from_external_base_still_collapses_to_top_level(tmp_path: Path, pkg: Path):
    (pkg / "user.py").write_text("from os import path\npath.exists('file')\n")

    g = build_graph(tmp_path)

    assert set(g.nodes) == {"pkg", "pkg.user", "os"}
    assert set(g.edges) == {("pkg.user", "os")}
    assert g.nodes["os"]["external"] is True
    assert g["pkg.user"]["os"]["kinds"] == ("import", "call")


def test_mixed_relative_and_absolute_pair_reports_relative(tmp_path: Path, pkg: Path):
    """`is_relative` is `any`, not first-seen (#450).

    A module can reach the same target twice, once absolute and once relative.
    The flag documents whether the edge involves leading-dot syntax, and one of
    these two imports does, so the answer is True whichever was written first.
    Before the fix this was decided by whichever import created the edge, so
    the same pair answered False here and True in the next test.
    """
    (pkg / "b.py").write_text("")
    (pkg / "a.py").write_text("\nfrom pkg.b import x\nfrom .b import y\n")

    g = build_graph(tmp_path)

    # The fixture has to reach the extend branch, or the `any` has nothing to
    # aggregate and this passes on the create branch alone.
    assert g["pkg.a"]["pkg.b"]["lines"] == (2, 3)
    assert g["pkg.a"]["pkg.b"]["is_relative"] is True


def test_the_mixed_pair_answers_the_same_written_the_other_way_round(tmp_path: Path, pkg: Path):
    """The other source order, which is the whole point: an agent cannot see
    which import came first, so the flag must not depend on it."""
    (pkg / "b.py").write_text("")
    (pkg / "a.py").write_text("\nfrom .b import y\nfrom pkg.b import x\n")

    g = build_graph(tmp_path)

    assert g["pkg.a"]["pkg.b"]["lines"] == (2, 3)
    assert g["pkg.a"]["pkg.b"]["is_relative"] is True


def test_the_plain_import_and_from_dot_import_forms_aggregate_too(tmp_path: Path, pkg: Path):
    """The other way a real module writes this pair. `import pkg.b` and
    `from . import b` take a different route through the parser than the two
    `from X import name` forms above, and both have to reach the same edge for
    the aggregation to mean anything."""
    (pkg / "b.py").write_text("")
    (pkg / "a.py").write_text("\nimport pkg.b\nfrom . import b\n")

    g = build_graph(tmp_path)

    assert g["pkg.a"]["pkg.b"]["lines"] == (2, 3)
    assert g["pkg.a"]["pkg.b"]["is_relative"] is True


def test_a_later_absolute_import_does_not_clear_the_flag(tmp_path: Path, pkg: Path):
    """Three sites, relative in the middle. `any` has to hold across every
    later extend, not just the one that follows the relative import."""
    (pkg / "b.py").write_text("")
    (pkg / "a.py").write_text("\nfrom pkg.b import x\nfrom .b import y\nfrom pkg.b import z\n")

    g = build_graph(tmp_path)

    assert g["pkg.a"]["pkg.b"]["lines"] == (2, 3, 4)
    assert g["pkg.a"]["pkg.b"]["is_relative"] is True


def test_an_all_absolute_pair_still_reports_not_relative(tmp_path: Path, pkg: Path):
    """The counterpart that keeps `any` from collapsing into `True`. An OR that
    is never False would satisfy both tests above."""
    (pkg / "b.py").write_text("")
    (pkg / "a.py").write_text("\nfrom pkg.b import x\nfrom pkg.b import y\n")

    g = build_graph(tmp_path)

    assert g["pkg.a"]["pkg.b"]["lines"] == (2, 3)
    assert g["pkg.a"]["pkg.b"]["is_relative"] is False


def test_relative_import_escaping_root_is_dropped(project: Path):
    # `from .. import escapes` from myapp.cli walks above the package.
    g = build_graph(project)
    assert "escapes" not in g.nodes


def test_over_dotted_relative_import_from_package_injects_no_node(tmp_path: Path):
    # Regression for #161: an over-dotted relative import that escapes the
    # project root (`from ...other import X` in a 2-deep package __init__.py,
    # which Python itself rejects at runtime) must resolve to None. Before the
    # graph.py:416 `>` -> `>=` fix it leaked a phantom external node `other`
    # and rerouted edges, silently corrupting instability/propagation_cost/
    # edit_risk on unrelated modules and the project score.
    pkg = tmp_path / "proj"
    sub = pkg / "sub"
    sub.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "regular.py").write_text("import os\n")
    # walk_up == len(src_parts) == 2, suffix='other' -> escapes root.
    (sub / "__init__.py").write_text("from ...other import X\n")
    g = build_graph(tmp_path)
    assert "other" not in g.nodes
    # The phantom the off-by-one actually invents is named `.other`, which a
    # plain `"other" not in nodes` check cannot see (#806).
    assert not any(name.startswith(".") for name in g.nodes)
    assert not any(t == "other" for _, t in g.edges)
    internal = _internal_nodes(g)
    assert internal == {"proj", "proj.regular", "proj.sub"}


def test_reexport_relative_resolves_to_source_module(tmp_path: Path, pkg: Path):
    (pkg / "__init__.py").write_text("from .impl import Foo\n")
    (pkg / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.impl")
    assert not g.has_edge("pkg.consumer", "pkg")


def test_reexport_aliased_resolves_to_source_module(tmp_path: Path, pkg: Path):
    (pkg / "__init__.py").write_text("from .impl import Foo as Bar\n")
    (pkg / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Bar\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.impl")
    assert not g.has_edge("pkg.consumer", "pkg")


def test_reexport_mixed_with_submodule(tmp_path: Path, pkg: Path):
    (pkg / "__init__.py").write_text("from .impl import Foo\n")
    (pkg / "impl.py").write_text("class Foo: ...\n")
    (pkg / "Sub.py").write_text("")
    (pkg / "consumer.py").write_text("from pkg import Foo, Sub\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.impl")
    assert g.has_edge("pkg.consumer", "pkg.Sub")


def test_reexport_absolute_self_reference(tmp_path: Path, pkg: Path):
    (pkg / "__init__.py").write_text("from pkg.impl import Foo\n")
    (pkg / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.impl")


def test_wildcard_reexport_does_not_crash(tmp_path: Path, pkg: Path):
    (pkg / "__init__.py").write_text("from .impl import *\n")
    (pkg / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    # Wildcards are unresolvable statically; the consumer falls back to `pkg`,
    # the package's own re-export from .impl still creates an edge to pkg.impl.
    assert g.has_edge("pkg", "pkg.impl")
    assert g.has_edge("pkg.consumer", "pkg")


def test_reexport_chain_two_hops(tmp_path: Path, pkg: Path):
    sub = _mkpkg(pkg, "sub", "from .impl import Foo\n")
    (pkg / "__init__.py").write_text("from .sub import Foo\n")
    (sub / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.sub.impl")
    assert not g.has_edge("pkg.consumer", "pkg.sub")
    assert not g.has_edge("pkg.consumer", "pkg")


def test_reexport_chain_three_hops(tmp_path: Path, pkg: Path):
    sub = _mkpkg(pkg, "sub", "from .deep import Foo\n")
    deep = _mkpkg(sub, "deep", "from .impl import Foo\n")
    (pkg / "__init__.py").write_text("from .sub import Foo\n")
    (deep / "impl.py").write_text("class Foo: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.sub.deep.impl")


@pytest.mark.parametrize("collision", [False, True], ids=["plain", "collision"])
def test_renamed_reexport_chain_follows_the_source_name(tmp_path: Path, pkg: Path, collision: bool):
    """CPython's pkg.Helper.__module__ is pkg.sub.impl in both cases (#742)."""
    init = "from .impl import Impl\n"
    if collision:
        init += "from .other import Helper\n"
    sub = _mkpkg(pkg, "sub", init)
    (pkg / "__init__.py").write_text("from .sub import Impl as Helper\n")
    (sub / "impl.py").write_text("class Impl: pass\n")
    (sub / "other.py").write_text("class Helper: pass\n")
    (pkg / "user.py").write_text("from pkg import Helper\n")

    g = build_graph(tmp_path)

    assert set(g.successors("pkg.user")) == {"pkg.sub.impl"}
    assert "pkg.user" in find_impact(g, [sub / "impl.py"]).impacted
    assert not g.has_edge("pkg.user", "pkg.sub.other")


def test_reexport_chain_circular_does_not_loop(tmp_path: Path, pkg: Path):
    # pkg/__init__.py re-exports Foo from pkg.a, and pkg.a/__init__.py
    # re-exports Foo from pkg (an evil-twin loop). The chain follower
    # must not infinite-loop; it should bail and leave the entry pointing
    # at the first hop.
    _mkpkg(pkg, "a", "from pkg import Foo\n")
    (pkg / "__init__.py").write_text("from .a import Foo\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    # Just assert build_graph terminates; the resulting edge can land at
    # either pkg or pkg.a depending on how the cycle is broken, but the
    # important property is that the resolver returns at all.
    g = build_graph(tmp_path)
    assert g.number_of_nodes() > 0


def test_reexport_chain_does_not_resolve_different_names(tmp_path: Path, pkg: Path):
    # pkg/__init__.py re-exports Foo from pkg.sub, but pkg.sub/__init__.py
    # only has a re-export for Bar, not Foo. The chain follower must not
    # mis-attribute Foo to wherever Bar lives.
    sub = _mkpkg(pkg, "sub", "from .impl import Bar\n")
    (pkg / "__init__.py").write_text("from .sub import Foo\n")
    (sub / "impl.py").write_text("class Bar: ...\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\n")
    g = build_graph(tmp_path)
    # Foo doesn't chain through pkg.sub because pkg.sub doesn't re-export Foo.
    assert g.has_edge("pkg.consumer", "pkg.sub")
    assert not g.has_edge("pkg.consumer", "pkg.sub.impl")


def test_call_edge_attached_to_existing_import_edge(tmp_path: Path, pkg: Path):
    # Calls that flow along an existing import edge enrich it in place
    # rather than creating a parallel edge.
    (pkg / "a.py").write_text("from pkg import b\nb.do(); b.do()\nb.do()\n")
    (pkg / "b.py").write_text("def do():\n    pass\n")
    g = build_graph(tmp_path)
    edge = g["pkg.a"]["pkg.b"]
    assert edge["kinds"] == ("import", "call")
    assert edge["call_count"] == 3
    assert edge["call_lines"] == (2, 2, 3)


def test_call_edge_resolves_deeper_than_import_edge(tmp_path: Path, pkg: Path):
    # `import pkg; pkg.sub.foo()` imports the top-level package only, but
    # the call resolves to pkg.sub when that submodule is internal - the
    # depth differential LocAgent (ACL 2025) cites as the invoke-edge signal.
    sub = pkg / "sub"
    sub.mkdir()
    (sub / "__init__.py").write_text("")
    (pkg / "consumer.py").write_text("import pkg\npkg.sub.do()\npkg.sub.do()\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg")
    assert "call_lines" not in g["pkg.consumer"]["pkg"]
    assert g.has_edge("pkg.consumer", "pkg.sub")
    call_only = g["pkg.consumer"]["pkg.sub"]
    assert call_only["kinds"] == ("call",)
    assert call_only["call_count"] == 2
    assert call_only["call_lines"] == (2, 3)


def test_call_through_aliased_import(tmp_path: Path, pkg: Path):
    (pkg / "a.py").write_text("import pkg.b as bb\nbb.do()\n")
    (pkg / "b.py").write_text("def do():\n    pass\n")
    g = build_graph(tmp_path)
    edge = g["pkg.a"]["pkg.b"]
    assert "call" in edge["kinds"]
    assert edge["call_count"] == 1


def test_call_through_from_import(tmp_path: Path, pkg: Path):
    (pkg / "a.py").write_text("from pkg.b import do\ndo()\ndo()\n")
    (pkg / "b.py").write_text("def do():\n    pass\n")
    g = build_graph(tmp_path)
    edge = g["pkg.a"]["pkg.b"]
    assert edge["call_count"] == 2


def test_call_through_reexport_chain(tmp_path: Path, pkg: Path):
    # Re-exports must route calls to the canonical source module the same
    # way imports do; landing them on the re-exporting package instead
    # would inflate that package's coupling metrics with traffic that
    # logically belongs elsewhere.
    (pkg / "__init__.py").write_text("from .impl import Foo\n")
    (pkg / "impl.py").write_text("class Foo:\n    pass\n")
    (pkg / "consumer.py").write_text("from pkg import Foo\nFoo()\n")
    g = build_graph(tmp_path)
    edge = g["pkg.consumer"]["pkg.impl"]
    assert edge["call_count"] == 1


def test_submodule_beats_a_same_named_reexport_for_edges_and_calls(tmp_path: Path, pkg: Path):
    """`from pkg import sub` where `sub` is BOTH a submodule and a re-exported name.

    The import edge and the call edge route through one shared rule, so they
    must agree. Hand-worked: `pkg.sub` exists, and `pkg/__init__.py` also
    re-exports a name `sub` from `pkg.impl`; the submodule wins. If the rule
    were reversed both edges would land on `pkg.impl`.
    """
    (pkg / "__init__.py").write_text("from .impl import sub\n")
    (pkg / "impl.py").write_text("sub = 1\n")
    (pkg / "sub.py").write_text("def do():\n    pass\n")
    (pkg / "consumer.py").write_text("from pkg import sub\nsub.do()\n")
    g = build_graph(tmp_path)
    assert g.has_edge("pkg.consumer", "pkg.sub")  # fixture reaches the both-apply branch
    assert not g.has_edge("pkg.consumer", "pkg.impl")
    assert g["pkg.consumer"]["pkg.sub"]["call_count"] == 1


def test_add_kind_defaults_a_missing_kinds_to_import_for_either_kind():
    """A kinds-less edge predates call edges, so it was an import edge.

    Unreachable through `build_graph` (every builder-made edge carries `kinds`),
    which is why this goes to the helper directly: the default is the only
    behavior the helper adds over a membership check.
    """
    call: dict = {}
    _add_kind(call, "call")
    assert call["kinds"] == ("import", "call")
    already: dict = {"kinds": ("call",)}
    _add_kind(already, "import")
    assert already["kinds"] == ("call", "import")
    _add_kind(already, "import")
    assert already["kinds"] == ("call", "import")  # idempotent


def test_from_external_import_name_call_edges_pin_external_targets(tmp_path: Path, pkg: Path):
    # #705: `from <external> import name` must bind calls through
    # `_external_target`. The `import json` form was already pinned; this
    # form (the common third-party call shape) was not.
    (pkg / "a.py").write_text(
        "from requests import get\n"
        "from os.path import join\n"
        "from requests import get as g\n"
        "import json\n"
        "def f():\n"
        "    get('x')\n"
        "    join('a', 'b')\n"
        "    g('y')\n"
        "    json.dumps(1)\n"
    )
    data = graph_to_dict(build_graph(tmp_path))
    # dotted external collapses to its top-level package
    get_edge = _edge(data, "pkg.a", "requests")
    assert get_edge["call_count"] == 2  # get + g alias
    assert "call" in get_edge["kinds"]
    assert "import" in get_edge["kinds"]
    join_edge = _edge(data, "pkg.a", "os")
    assert join_edge["call_count"] == 1
    assert "call" in join_edge["kinds"]
    json_edge = _edge(data, "pkg.a", "json")
    assert json_edge["call_count"] == 1


def test_relative_import_past_project_root_creates_no_alias_or_call_edge(tmp_path: Path, pkg: Path):
    # #705: an unresolvable relative base must leave the name unbound so no
    # call edge is invented, and the failed import must not drop the module.
    (pkg / "a.py").write_text("from ......missing import ghost\nghost()\n")
    g = build_graph(tmp_path)
    assert not any(d.get("call_count") for _, _, d in g.edges(data=True))
    assert "pkg.a" in g


def test_src_package_import_root_resolves_infra_imports_internal(tmp_path: Path):
    """#853: `from infra.cfg import helper` reaches `src.infra.cfg`, not an external `infra`.

    Before the fix this graph had no internal edge at all (definit-dsa: 0 edges where
    `ruff analyze graph` found 2563), and nothing said the imports had gone unresolved.
    """
    root = _src_layout(tmp_path)
    (root / "main.py").write_text("from infra.cfg import helper\nhelper()\n")
    (root / "src" / "app.py").write_text("import infra.cfg\nprint(infra.cfg.helper())\n")
    graph = build_graph(root)
    assert "infra" not in graph and "infra.cfg" not in graph, "must not be external nodes"
    assert graph.has_edge("main", "src.infra.cfg")
    assert graph.has_edge("src.app", "src.infra.cfg")
    # the call edge goes through the same alias table, so it resolves too.
    assert "call" in graph.edges["main", "src.infra.cfg"]["kinds"]


def test_src_package_import_root_leaves_explicit_src_and_real_packages_alone(tmp_path: Path):
    root = _src_layout(tmp_path)
    # a real top-level package named `infra` must win over the `src.infra` alias.
    (root / "infra").mkdir()
    (root / "infra" / "__init__.py").write_text("")
    (root / "infra" / "cfg.py").write_text("")
    (root / "main.py").write_text("from infra.cfg import x\n")
    (root / "explicit.py").write_text("from src.infra.cfg import helper\n")
    (root / "ext.py").write_text("import requests\n")
    graph = build_graph(root)
    assert graph.has_edge("main", "infra.cfg")
    assert not graph.has_edge("main", "src.infra.cfg")
    assert graph.has_edge("explicit", "src.infra.cfg")
    assert graph.nodes["requests"]["external"] is True


def _write_src(tmp_path: Path, files: dict[str, str]) -> Path:
    (tmp_path / "src").mkdir()
    for name, text in {"__init__.py": "", **files}.items():
        path = tmp_path / "src" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_src_rewrite_leaves_stdlib_names_alone(tmp_path: Path):
    """#1202: with `src/logging.py`, a bare `import logging` is still the stdlib.

    The call and literal-import paths are asserted too: each rewrites on its own.
    """
    root = _write_src(
        tmp_path,
        {
            "logging.py": "from src.config import LEVEL\n",
            "config.py": "import logging\nlogging.getLogger()\n",
            "lazy.py": 'import importlib\nimportlib.import_module("logging")\n',
        },
    )
    graph = build_graph(root)
    assert "src.logging" in graph, "the fixture must have a module to be mistaken for stdlib"
    assert list(graph.predecessors("src.logging")) == []
    assert graph.edges["src.config", "logging"]["kinds"] == ("import", "call")
    assert find_cycles(graph) == []


@pytest.mark.parametrize(
    "statement",
    [
        "import redis\nredis.connect()\n",
        "import redis.asyncio\nredis.connect()\n",
        "import redis as r\nr.connect()\n",
        "from redis import Redis\nRedis()\n",
        'import importlib\nimportlib.import_module("redis")\n',
    ],
)
def test_src_rewrite_never_makes_a_module_import_itself(tmp_path: Path, statement: str):
    """#1202: a wrapper `src/redis.py` importing `redis` means the installed package."""
    root = _write_src(tmp_path, {"redis.py": statement})
    graph = build_graph(root)
    assert "src.redis" in graph
    assert not graph.has_edge("src.redis", "src.redis")
    if "import_module" not in statement:  # a literal import never adds an external node
        assert graph.edges["src.redis", "redis"]["kinds"] == ("import", "call")


@pytest.mark.parametrize(
    "statement",
    ["from infra import cfg\ncfg.helper()\n", "import infra.cfg\ninfra.cfg.helper()\n"],
)
def test_src_rewrite_keeps_a_package_importing_its_own_submodule(tmp_path: Path, statement: str):
    """The self-import guard looks at the targets, not at the base.

    Inside `src/infra/__init__.py` the base (or the bound name `infra`) is the importer
    itself, yet the import reaches `src.infra.cfg`, so the #853 rewrite must stay.
    """
    root = _write_src(
        tmp_path,
        {
            "infra/__init__.py": statement,
            "infra/cfg.py": "def helper() -> int:\n    return 1\n",
        },
    )
    graph = build_graph(root)
    assert graph.edges["src.infra", "src.infra.cfg"]["kinds"] == ("import", "call")
    assert "infra" not in graph


def test_src_rewrite_drops_only_the_importer_from_a_from_import(tmp_path: Path):
    """`from pkg import a, b` inside `pkg/b.py` still reaches `a`, so the a<->b cycle stays."""
    root = _write_src(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg import b\n",
            "pkg/b.py": "from pkg import a, b\na.f()\nb.f()\n",
        },
    )
    graph = build_graph(root)
    assert [c.modules for c in find_cycles(graph)] == [("src.pkg.a", "src.pkg.b")]
    assert graph.edges["src.pkg.b", "src.pkg.a"]["kinds"] == ("import", "call")
    assert not graph.has_edge("src.pkg.b", "src.pkg.b")
    assert "pkg" not in graph


def test_src_rewrite_drops_only_the_importer_from_reexported_names(tmp_path: Path):
    """The importer is reached through the package's re-export, beside a real target."""
    root = _write_src(
        tmp_path,
        {
            "models/__init__.py": "from .user import User\nfrom .post import Post\n",
            "models/user.py": "from models import User, Post\nPost()\n",
            "models/post.py": "from models import User, Post\nUser()\n",
        },
    )
    graph = build_graph(root)
    assert graph.edges["src.models.user", "src.models.post"]["kinds"] == ("import", "call")
    assert graph.edges["src.models.post", "src.models.user"]["kinds"] == ("import", "call")
    assert not [n for n in graph if graph.has_edge(n, n)]
    assert "models" not in graph


def test_src_rewrite_reads_a_reexport_of_only_itself_as_written(tmp_path: Path):
    """Nothing is left once the importer is dropped, for the import edge and the call alike."""
    root = _write_src(
        tmp_path,
        {
            "models/__init__.py": "from .user import User\n",
            "models/user.py": "from models import User\nUser()\n",
        },
    )
    graph = build_graph(root)
    assert not graph.has_edge("src.models.user", "src.models.user")
    assert graph.edges["src.models.user", "models"]["kinds"] == ("import", "call")


def test_src_rewrite_self_import_does_not_rebind_the_package_name(tmp_path: Path):
    """`import pkg.b` inside `pkg/b.py` must not move `pkg.a.f()` to an external `pkg`."""
    root = _write_src(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "",
            "pkg/b.py": "import pkg.a\nimport pkg.b\npkg.a.f()\n",
        },
    )
    graph = build_graph(root)
    assert graph.edges["src.pkg.b", "src.pkg.a"]["kinds"] == ("import", "call")
    assert graph.edges["src.pkg.b", "pkg"]["kinds"] == ("import",)


def test_a_reexport_cycle_stops_at_the_first_repeat_not_after_a_fixed_number_of_hops():
    """a -> b -> c -> a for one name: following hops blindly for 8 steps would land on `a`."""
    from archy.graph import _follow_reexport_chains

    bindings = {"a": {"X": ("b", "X")}, "b": {"X": ("c", "X")}, "c": {"X": ("a", "X")}}

    maps = _follow_reexport_chains(bindings)

    assert maps["a"]["X"] == "c"


def test_resolve_relative_import_walking_past_the_root_returns_none():
    """One dot too many must resolve to None, not to the bare suffix (#806).

    Hand-worked: level 2 from the one-segment package `pkg` walks one level
    up, which is already past the root, so there is no base left and the
    answer is None. From `a.b` the same level lands on `a`, so `x` resolves
    to `a.x`. The `>=` boundary decides these; loosening it to `>` invents
    `.x` for the first call.
    """
    assert resolve_relative_import("x", 2, "pkg") is None
    assert resolve_relative_import("x", 2, "a.b") == "a.x"


def test_reexport_check_respects_the_dot_boundary(tmp_path: Path):
    """A prefix-sharing sibling is not a submodule of the package (#806).

    `a/__init__.py` imports X from the sibling package `ab`. That is a plain
    import, not a re-export of a's own submodule, so a consumer's
    `from a import X` must keep its edge on `a` instead of being re-pointed
    at `ab`. The fixture reaches the branch only if the graph really does
    carry the a -> ab import, so assert that edge before the outcome.
    """
    _mkpkg(tmp_path, "a", "from ab import X\n")
    _mkpkg(tmp_path, "ab", "X = 1\n")
    (tmp_path / "c.py").write_text("from a import X\n")

    g = build_graph(tmp_path)

    internal = _internal_nodes(g)
    edges = {(s, t) for s, t in g.edges if s in internal and t in internal}
    assert ("a", "ab") in edges
    assert edges == {("a", "ab"), ("c", "a")}


def test_reexport_chain_two_node_cycle_stops_at_the_first_repeat():
    """p -> q -> r -> q: the walk stops at r, the first repeated target (#806).

    Hand-worked: p's target is q; q re-exports the same name from r, so the
    walk moves to r; r re-exports it from q, which the walk has already
    visited, so it stops and p lands on r. Bouncing between q and r until
    the depth cap would land on q or r depending on the cap's parity.
    """
    bindings = {"p": {"X": ("q", "X")}, "q": {"X": ("r", "X")}, "r": {"X": ("q", "X")}}
    # The fixture really is circular, so a later edit cannot quietly make
    # this an acyclic chain that any walker would answer the same way.
    assert bindings["r"]["X"] == ("q", "X") and bindings["q"]["X"] == ("r", "X")

    maps = _follow_reexport_chains(bindings)

    assert maps["p"] == {"X": "r"}


@pytest.mark.parametrize(
    "caller",
    [
        'import importlib\nimportlib.import_module("pkg.target")\n',
        'import importlib.util\nimportlib.import_module("pkg.target")\n',
        'import importlib as il\nil.import_module("pkg.target")\n',
        'from importlib import import_module\nimport_module("pkg.target")\n',
        'from importlib import import_module as load\nload("pkg.target")\n',
        '__import__("pkg.target")\n',
        'def later():\n    __import__("pkg.target")\n',
        '__import__("pkg.target", fromlist=["run"])\n',
        # Fewer than five arguments leave `level` at 0.
        '__import__("pkg.target", None, None)\n',
        '__import__("pkg.target", None, None, ["run"])\n',
        # Comments are not arguments.
        'import importlib\nimportlib.import_module(\n    # why\n    "pkg.target"\n)\n',
        '__import__(\n    "pkg.target",  # why\n    None, None, [])\n',
        '__import__(r"pkg.target")\n',
        # Nor is a line continuation.
        '__import__("pkg.target", None, None, \\\n [])\n',
    ],
)
def test_a_literal_runtime_import_is_an_edge(tmp_path: Path, caller: str):
    graph = build_graph(_runtime_import_project(tmp_path, caller))

    assert graph.has_edge("pkg.caller", "pkg.target")
    assert graph["pkg.caller"]["pkg.target"]["kinds"] == ("import",)


@pytest.mark.parametrize(
    "caller",
    [
        # Not written out.
        'import importlib\nname = "pkg.target"\nimportlib.import_module(name)\n',
        'import importlib\nx = "target"\nimportlib.import_module(f"pkg.{x}")\n',
        'import importlib\nimportlib.import_module("pkg." "target")\n',
        'import importlib\nimportlib.import_module("pkg." + "target")\n',
        # A literal prefix that happens to be a module.
        'import importlib\nx = "s"\nimportlib.import_module(f"pkg.target{x}")\n',
        # Another function, and another package's `importlib`.
        'from importlib import reload\nreload("pkg.target")\n',
        'from .importlib import import_module\nimport_module("pkg.target")\n',
        # Some other thing called `importlib`, beside an unrelated plain import.
        'import os\nfrom mine import importlib\nimportlib.import_module("pkg.target")\n',
        # Relative.
        'import importlib\nimportlib.import_module(".target", "pkg")\n',
        # Someone else's `import_module`.
        'def import_module(name):\n    pass\nimport_module("pkg.target")\n',
        'from other import import_module\nimport_module("pkg.target")\n',
        'import importlib.util as util\nutil.import_module("pkg.target")\n',
        'loader.import_module("pkg.target")\n',
        # Not a `str` at runtime.
        '__import__(b"pkg.target")\n',
        '__import__(rb"pkg.target")\n',
        '__import__(t"pkg.target")\n',
        # A plain `import importlib` binds no bare `import_module`.
        'import importlib\nimport_module("pkg.target")\n',
        # `level` may be splatted in.
        'args = ()\n__import__("pkg.target", *args)\n',
        'kw = {}\n__import__("pkg.target", **kw)\n',
        # `level` can make the name relative.
        '__import__("pkg.target", level=1)\n',
        '__import__("pkg.target", globals(), locals(), [], 1)\n',
    ],
)
def test_a_runtime_import_that_cannot_be_read_is_not_an_edge(tmp_path: Path, caller: str):
    graph = build_graph(_runtime_import_project(tmp_path, caller))

    assert not graph.has_edge("pkg.caller", "pkg.target")


def test_a_literal_name_outside_the_project_adds_nothing(tmp_path: Path):
    """No external node and no fallback to the parent package from a string."""
    caller = '__import__("numpy")\n__import__("pkg.gone")\n'

    graph = build_graph(_runtime_import_project(tmp_path, caller))

    assert "numpy" not in graph
    assert list(graph.successors("pkg.caller")) == []


def test_a_literal_runtime_import_binds_no_name(tmp_path: Path):
    """`import_module("pkg.target")` is not `import pkg.target`: a later `pkg.x()`
    is no call edge."""
    caller = '__import__("pkg.target")\npkg.target.run()\n'

    graph = build_graph(_runtime_import_project(tmp_path, caller))

    assert graph["pkg.caller"]["pkg.target"].get("call_count", 0) == 0


def test_a_guarded_literal_runtime_import_is_marked_type_checking(tmp_path: Path):
    caller = 'TYPE_CHECKING = False\nif TYPE_CHECKING:\n    __import__("pkg.target")\n'

    parsed = parse_file(_runtime_import_project(tmp_path, caller) / "pkg" / "caller.py")

    assert [(ref.module, ref.type_checking) for ref in parsed.dynamic_imports] == [
        ("pkg.target", True)
    ]


def test_a_literal_runtime_import_follows_the_src_import_root(tmp_path: Path):
    """With `src/__init__.py` modules are `src.*` but imported without it (#853)."""
    _mkpkg(_mkpkg(tmp_path, "src"), "app")
    (tmp_path / "src" / "app" / "target.py").write_text("")
    (tmp_path / "src" / "app" / "caller.py").write_text('__import__("app.target")\n')

    graph = build_graph(tmp_path)

    assert graph.has_edge("src.app.caller", "src.app.target")


def test_a_guarded_literal_runtime_import_edge_is_type_checking_only(tmp_path: Path):
    caller = 'TYPE_CHECKING = False\nif TYPE_CHECKING:\n    __import__("pkg.target")\n'

    graph = build_graph(_runtime_import_project(tmp_path, caller))

    assert graph["pkg.caller"]["pkg.target"]["type_checking_only"] is True


def _runtime_import_project(tmp_path: Path, caller: str) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "target.py").write_text("def run():\n    pass\n")
    (pkg / "caller.py").write_text(caller)
    return tmp_path


def test_an_import_of_a_module_missing_from_the_tree_adds_no_edge_to_its_parent(tmp_path: Path):
    """A generated `_version.py` that is not checked out is no cycle (#1201).

    `pkg/__init__.py` imports `pkg._version`, which collapsed onto `pkg` and made a
    self-loop; `pkg.core` importing it made a `pkg <-> pkg.core` cycle.
    """
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "try:\n    from ._version import __version__\nexcept ImportError:\n    pass\n"
        "from .core import run\n"
    )
    (pkg / "core.py").write_text("from ._version import version\ndef run(): pass\n")

    missing = build_graph(tmp_path)
    (pkg / "_version.py").write_text("version = __version__ = '1'\n")
    present = build_graph(tmp_path)

    assert ("pkg", "pkg") not in missing.edges
    assert ("pkg.core", "pkg") not in missing.edges
    assert set(missing.edges) == {("pkg", "pkg.core")}
    assert ("pkg", "pkg._version") in present.edges
    assert not find_cycles(missing)


def test_an_import_of_a_missing_module_from_outside_its_package_still_reaches_the_package(
    tmp_path: Path,
):
    """Only an importer inside the package loses the edge; another package keeps it."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    other = tmp_path / "other"
    other.mkdir()
    (other / "__init__.py").write_text("")
    (other / "m.py").write_text("from pkg._generated import value\n")
    # A package whose name merely starts with `pkg` is not inside it.
    (tmp_path / "pkgx").mkdir()
    (tmp_path / "pkgx" / "__init__.py").write_text("from pkg._generated import value\n")

    edges = build_graph(tmp_path).edges

    assert ("other.m", "pkg") in edges
    assert ("pkgx", "pkg") in edges
