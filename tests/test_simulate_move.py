"""`simulate --move` (#1550): every expected edge here is worked out by hand from
the sources, so a rewrite that leaves an import behind turns the test red."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import graph, index
from archy.cli import main
from archy.graph import build_graph, internal_subgraph
from archy.mcp_runs import run_simulate
from archy.simulate import EdgeSpec, SimulateOptions, find_simulate_with_moves
from archy.simulate_move import MoveRefused, move_graph
from archy.simulate_uses import LOST_BINDING


def _project(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    return root


LAYOUT = {
    "pkg/__init__.py": "",
    "pkg/core/__init__.py": "",
    "pkg/infra/__init__.py": "",
    "pkg/core/utils.py": "from pkg.core import helpers\n\ndef f():\n    pass\n",
    "pkg/core/helpers.py": "def g():\n    pass\n",
    "pkg/app.py": "from pkg.core import utils, helpers\nutils.f()\n",
    "pkg/tool.py": "import pkg.core.utils\n\npkg.core.utils.f()\n",
    "pkg/named.py": "from pkg.core.utils import f\n",
}


def _moved(root: Path, *moves: tuple[str, str]):
    graph = internal_subgraph(build_graph(root))
    full, applied = move_graph(graph, list(moves), root)
    return internal_subgraph(full), applied


def _out(graph, module: str) -> set[str]:
    return set(graph.successors(module))


def test_move_rewrites_every_importer_and_the_moved_modules_own_edges(tmp_path: Path):
    g, [move] = _moved(_project(tmp_path, LAYOUT), ("pkg.core.utils", "pkg.infra.tools"))

    assert "pkg.core.utils" not in g
    assert _out(g, "pkg.infra.tools") == {"pkg.core.helpers"}
    # The sibling named in the same statement stays where it was.
    assert _out(g, "pkg.app") == {"pkg.infra.tools", "pkg.core.helpers"}
    assert _out(g, "pkg.tool") == {"pkg.infra.tools"}
    assert _out(g, "pkg.named") == {"pkg.infra.tools"}
    assert move.unresolved == ()
    # The call through the dotted name follows the import.
    assert g["pkg.tool"]["pkg.infra.tools"]["call_count"] == 1


def test_move_into_a_new_package_adds_its_init_module(tmp_path: Path):
    g, [move] = _moved(_project(tmp_path, LAYOUT), ("pkg.core.utils", "pkg.fresh.utils"))

    assert move.new_packages == ("pkg.fresh",)
    assert g.nodes["pkg.fresh"]["is_package"]
    assert _out(g, "pkg.named") == {"pkg.fresh.utils"}


def test_package_move_takes_its_modules_and_keeps_internal_relative_imports(tmp_path: Path):
    root = _project(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/sub/__init__.py": "",
            "pkg/sub/a.py": "from . import b\nfrom .b import x\n",
            "pkg/sub/b.py": "x = 1\n",
            "pkg/use.py": "from pkg.sub import a\n",
        },
    )

    g, [move] = _moved(root, ("pkg/sub/__init__.py", "pkg.other"))

    assert move.modules == ("pkg.sub", "pkg.sub.a", "pkg.sub.b")
    assert _out(g, "pkg.other.a") == {"pkg.other.b"}
    assert _out(g, "pkg.use") == {"pkg.other.a"}
    assert move.unresolved == ()


def _reasons(move) -> set[tuple[str, str]]:
    return {(site.module, site.reason) for site in move.unresolved}


def test_relative_importer_is_named_and_still_counted(tmp_path: Path):
    root = _project(tmp_path, {**LAYOUT, "pkg/core/rel.py": "from .utils import f\n"})

    g, [move] = _moved(root, ("pkg.core.utils", "pkg.infra.utils"))

    assert _reasons(move) == {("pkg.core.rel", "relative import")}
    assert _out(g, "pkg.core.rel") == {"pkg.infra.utils"}


def test_relative_import_in_the_moved_module_keeps_its_meaning_on_a_rename(tmp_path: Path):
    files = {**LAYOUT, "pkg/core/utils.py": "from .helpers import g\n"}

    g, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.core.renamed"))

    assert move.unresolved == ()
    assert _out(g, "pkg.core.renamed") == {"pkg.core.helpers"}


def test_relative_import_in_the_moved_module_is_named_when_the_package_changes(tmp_path: Path):
    files = {**LAYOUT, "pkg/core/utils.py": "from .helpers import g\n"}

    g, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.infra.utils"))

    assert _reasons(move) == {("pkg.core.utils", "relative import")}
    assert _out(g, "pkg.infra.utils") == {"pkg.core.helpers"}


def test_init_reexport_is_named_and_resolved_as_a_scan_would(tmp_path: Path):
    files = {
        **LAYOUT,
        "pkg/core/__init__.py": "from pkg.core.utils import f\n",
        "pkg/consumer.py": "from pkg.core import f\n",
    }

    renamed, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.core.tools"))
    moved_out, _ = _moved(tmp_path, ("pkg.core.utils", "pkg.infra.utils"))

    assert ("pkg.core", "import in a package __init__ (re-export)") in _reasons(move)
    assert _out(renamed, "pkg.consumer") == {"pkg.core.tools"}
    # archy follows a re-export only inside its package, as on a real scan.
    assert _out(moved_out, "pkg.consumer") == {"pkg.core"}


def test_string_import_and_script_target_are_named(tmp_path: Path):
    files = {
        **LAYOUT,
        "pkg/lazy.py": 'import importlib\nimportlib.import_module("pkg.core.utils")\n',
        "pyproject.toml": '[project.scripts]\ntool = "pkg.core.utils:f"\n',
    }

    g, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.infra.utils"))

    assert _reasons(move) == {
        ("pkg.lazy", "string import"),
        ("pkg.core.utils", "script or entry point target in pyproject.toml"),
    }
    assert _out(g, "pkg.lazy") == {"pkg.infra.utils"}


def test_attribute_path_without_an_import_of_the_module_is_named(tmp_path: Path):
    files = {**LAYOUT, "pkg/deep.py": "import pkg.core\n\npkg.core.utils.f()\n"}

    _, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.infra.utils"))

    assert {m for m, _ in _reasons(move)} == {"pkg.deep"}


def test_two_moves_apply_in_order(tmp_path: Path):
    g, [_, second] = _moved(
        _project(tmp_path, LAYOUT),
        ("pkg.core.utils", "pkg.infra.utils"),
        ("pkg.infra.utils", "pkg.infra.tools"),
    )

    assert second.source == "pkg.infra.utils"
    assert _out(g, "pkg.named") == {"pkg.infra.tools"}


@pytest.mark.parametrize(
    ("source", "target", "message"),
    [
        ("pkg.core.util", "pkg.infra.x", r"no module matches 'pkg.core.util'; did you mean"),
        ("pkg.core.utils", "pkg.core.helpers", "pkg.core.helpers already exists"),
        ("pkg.core.utils", "pkg.infra", "pkg.infra already exists"),
        ("pkg.core", "pkg.core.inner", "itself or inside it"),
        ("pkg.core.utils", "pkg.app.utils", "pkg.app is a module, not a package"),
        ("pkg.core.utils", "pkg.in-fra", "not a dotted module name"),
    ],
)
def test_move_refuses(tmp_path: Path, source: str, target: str, message: str):
    root = _project(tmp_path, LAYOUT)
    graph = internal_subgraph(build_graph(root))

    with pytest.raises(MoveRefused, match=message):
        find_simulate_with_moves(graph, [(source, target)], SimulateOptions(project_root=root))


RULES = """layers:
  core: {modules: ['pkg.core.**']}
  infra: {modules: ['pkg.infra.**']}
forbid:
  - {from: infra, to: core}
"""


def test_report_shows_the_layer_rule_a_move_breaks(tmp_path: Path):
    root = _project(tmp_path, {**LAYOUT, "archy.yaml": RULES})
    move = [EdgeSpec.model_validate({"from": "pkg.core.utils", "to": "pkg.infra.utils"})]

    payload = run_simulate(root, add=[], remove=[], move=move).model_dump()

    assert [(v["source"], v["target"]) for v in payload["violations"]["added"]] == [
        ("pkg.infra.utils", "pkg.core.helpers")
    ]
    assert payload["applied"]["coverage"] == "complete"
    assert payload["applied"]["moves"][0]["modules"] == ("pkg.core.utils",)


def test_edges_given_with_a_move_name_the_moved_module(tmp_path: Path):
    root = _project(tmp_path, LAYOUT)
    graph = internal_subgraph(build_graph(root))

    report = find_simulate_with_moves(
        graph,
        [("pkg.core.utils", "pkg.infra.utils")],
        SimulateOptions(add=(("pkg.core.helpers", "pkg.infra.utils"),), project_root=root),
    )

    assert report.applied.unresolved == ()
    assert [c.modules for c in report.cycles.added] == [("pkg.core.helpers", "pkg.infra.utils")]


def test_cli_move_parses_each_module_once(tmp_path: Path, monkeypatch):
    root = _project(tmp_path, {"pkg/__init__.py": "", "pkg/a.py": "import pkg.b", "pkg/b.py": ""})
    parsed = []
    parse_file = graph.parse_file

    def counted(path):
        parsed.append(path.name)
        return parse_file(path)

    monkeypatch.setattr(graph, "parse_file", counted)
    result = CliRunner().invoke(main, ["simulate", str(root), "--move", "pkg.b:pkg.c"])

    assert result.exit_code == 0, result.output
    assert "moved pkg.b -> pkg.c (1 module)" in result.output
    assert sorted(parsed) == ["__init__.py", "a.py", "b.py"]


def test_all_three_surfaces_carry_the_unresolved_site(tmp_path: Path):
    root = _project(tmp_path, {**LAYOUT, "pkg/core/rel.py": "from .utils import f\n"})
    args = ["simulate", str(root), "--move", "pkg.core.utils:pkg.infra.utils"]

    text = CliRunner().invoke(main, args)
    as_json = CliRunner().invoke(main, [*args, "--format", "json"])
    spec = EdgeSpec.model_validate({"from": "pkg.core.utils", "to": "pkg.infra.utils"})
    payload = run_simulate(root, add=[], remove=[], move=[spec]).model_dump(mode="json")

    assert "moved pkg.core.utils -> pkg.infra.utils (1 module)" in text.output
    assert "! unresolved rewrite: pkg.core.rel:1: relative import" in text.output
    assert "PARTIAL: 1 place(s) to rewrite by hand" in text.output
    assert json.loads(as_json.stdout)["applied"] == payload["applied"]
    assert payload["applied"]["coverage"] == "partial"
    assert payload["applied"]["moves"][0]["unresolved"] == [
        {"module": "pkg.core.rel", "line": 1, "reason": "relative import"}
    ]


def test_cli_refuses_an_unknown_source_with_near_misses(tmp_path: Path):
    root = _project(tmp_path, LAYOUT)

    result = CliRunner().invoke(main, ["simulate", str(root), "--move", "pkg.core.util:pkg.x"])

    assert result.exit_code != 0
    assert "did you mean pkg.core.utils" in result.output


SCRIPT = '[project]\nname = "x"\nversion = "1"\n'


@pytest.mark.parametrize(
    ("table", "body"),
    [
        ('[project.scripts]\nt = "pkg.core.utils:f"\n', 'if __name__ == "__main__":\n    pass\n'),
        ('[project.entry-points."x.plugins"]\nt = "pkg.core.utils:f"\n', ""),
        ('[tool.poetry.plugins."x.plugins"]\nt = "pkg.core.utils:f"\n', ""),
    ],
)
def test_every_pyproject_string_naming_the_module_is_reported(
    tmp_path: Path, table: str, body: str
):
    files = {**LAYOUT, "pyproject.toml": SCRIPT + table}
    files["pkg/core/utils.py"] += body

    _, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.infra.utils"))

    assert ("pkg.core.utils", "script or entry point target in pyproject.toml") in _reasons(move)


@pytest.mark.parametrize(
    ("extra", "target", "message"),
    [
        ({"scripts/tool.py": "PRECIOUS = 1\n"}, "scripts.tool", "already exists"),
        ({"pkg/data/x.txt": "", "pkg/data.py": ""}, "pkg.data", "already exists"),
        (
            {"archy.yaml": "exclude: [gen]\nlayers: {}\n", "pkg/gen/a.py": ""},
            "pkg.gen.a",
            "excludes",
        ),
        ({"archy.yaml": "exclude: [gen]\nlayers: {}\n"}, "pkg.gen.new", "excludes"),
        ({}, "pkg.core.Helpers", "already exists"),
        ({}, "pkg.class", "not a dotted module name"),
        ({}, "pkg.infra.__init__", "not a dotted module name"),
    ],
)
def test_move_refuses_a_destination_that_is_unusable(
    tmp_path: Path, extra: dict[str, str], target: str, message: str
):
    root = _project(tmp_path, {**LAYOUT, **extra})

    with pytest.raises(MoveRefused, match=message):
        _moved(root, ("pkg.core.utils", target))


def test_move_refuses_a_destination_above_the_scanned_package(tmp_path: Path):
    root = _project(tmp_path, {"pkg/__init__.py": "", "pkg/a.py": ""}) / "pkg"

    with pytest.raises(MoveRefused, match="outside the scanned directory"):
        _moved(root, ("pkg.a", "other.a"))


def test_a_file_an_earlier_move_left_is_free_and_case_only_renames_work(tmp_path: Path):
    g, _ = _moved(
        _project(tmp_path, LAYOUT),
        ("pkg.core.utils", "pkg.infra.utils"),
        ("pkg.core.helpers", "pkg.core.utils"),
        ("pkg.core.utils", "pkg.core.Utils"),
    )

    assert _out(g, "pkg.infra.utils") == {"pkg.core.Utils"}


def test_edge_through_a_parent_the_import_bound_is_reported(tmp_path: Path):
    """`pkg.g()` gave `u -> pkg`, and `import other.m` no longer binds `pkg`. The
    place is named with its line (#1798), and the edge is kept for the hand edit."""
    files = {
        "pkg/__init__.py": "def g():\n    pass\n",
        "pkg/m.py": "",
        "u.py": "import pkg.m\npkg.g()\n",
    }

    g, [move] = _moved(_project(tmp_path, files), ("pkg.m", "other.m"))

    assert [(s.module, s.line, s.reason) for s in move.unresolved] == [("u", 2, LOST_BINDING)]
    assert _out(g, "u") == {"other.m", "pkg"}


def test_an_edge_lost_with_no_place_to_name_is_still_reported(tmp_path: Path):
    """The same use in a file whose uses cannot be read (an unclosed bracket): the
    edge `u -> pkg` is in the graph before and not after, and that alone is said."""
    files = {
        "pkg/__init__.py": "def g():\n    pass\n",
        "pkg/m.py": "",
        "u.py": "import pkg.m\npkg.g()\nprint(\n",
    }
    root = _project(tmp_path, files)
    assert internal_subgraph(build_graph(root)).has_edge("u", "pkg")

    _, [move] = _moved(root, ("pkg.m", "other.m"))

    assert ("u", "an import edge the rewrite could not carry over (an attribute path, say)") in (
        _reasons(move)
    )


def test_all_listing_the_moved_module_is_reported(tmp_path: Path):
    files = {**LAYOUT, "pkg/core/__init__.py": '__all__ = ["utils"]\n'}

    _, [move] = _moved(_project(tmp_path, files), ("pkg.core.utils", "pkg.infra.utils"))

    assert ("pkg.core", "`__all__` names the moved module") in _reasons(move)


@pytest.mark.parametrize("source", ["pkg.ns", "pkg/ns"])
def test_namespace_package_source_is_refused_as_unsupported(tmp_path: Path, source: str):
    root = _project(tmp_path, {**LAYOUT, "pkg/ns/a.py": ""})

    with pytest.raises(MoveRefused, match=r"namespace package .*not supported"):
        _moved(root, (source, "pkg.other"))


def test_package_directory_path_names_the_package(tmp_path: Path):
    _, [move] = _moved(_project(tmp_path, LAYOUT), ("pkg/core", "pkg.domain"))

    assert move.source == "pkg.core"


def test_misspelled_option_is_an_error():
    with pytest.raises(ValueError, match="project_rot"):
        SimulateOptions.model_validate({"project_rot": "."})


def test_an_error_on_the_move_path_is_not_called_an_empty_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def _broken(*_args):
        raise ValueError("something else broke")

    monkeypatch.setattr("archy.cli_history.find_simulate_with_moves", _broken)
    root = _project(tmp_path, LAYOUT)

    result = CliRunner().invoke(main, ["simulate", str(root), "--move", "pkg.app:pkg.x"])

    assert "pass at least one" not in result.output
    assert str(result.exception) == "something else broke"


def test_package_move_onto_a_directory_of_data_is_refused(tmp_path: Path):
    root = _project(tmp_path, {**LAYOUT, "pkg/data/x.txt": ""})

    with pytest.raises(MoveRefused, match="already exists on disk"):
        _moved(root, ("pkg.core", "pkg.data"))


def test_a_new_package_named_like_build_output_is_scanned(tmp_path: Path):
    g, [move] = _moved(_project(tmp_path, LAYOUT), ("pkg.core.utils", "pkg.build.utils"))

    assert move.new_packages == ("pkg.build",)
    assert _out(g, "pkg.named") == {"pkg.build.utils"}


def test_a_name_an_earlier_move_created_is_taken_whatever_its_case(tmp_path: Path):
    with pytest.raises(MoveRefused, match="already exists"):
        _moved(
            _project(tmp_path, LAYOUT),
            ("pkg.core.utils", "pkg.infra.thing"),
            ("pkg.core.helpers", "pkg.infra.Thing"),
        )


@pytest.mark.parametrize(
    ("files", "move", "directory"),
    [
        # A top-level source.
        ({"tool/__init__.py": ""}, ("tool", "lib.tool"), "lib"),
        # A source in a namespace directory.
        (
            {"pkg/__init__.py": "", "pkg/ns/a.py": "", "u.py": "import pkg.ns.a\n"},
            ("pkg.ns.a", "pkg.zz.a"),
            "pkg.zz",
        ),
    ],
)
def test_a_new_directory_left_without_init_is_reported(
    tmp_path: Path, files: dict[str, str], move: tuple[str, str], directory: str
):
    root = _project(tmp_path, files)
    graph = internal_subgraph(build_graph(root))

    report = find_simulate_with_moves(graph, [move], SimulateOptions(project_root=root))

    [applied] = report.applied.moves
    assert applied.new_packages == ()
    assert _reasons(applied) == {
        (directory, "new directory given no __init__.py; adding one changes the graph")
    }
    assert report.model_dump()["applied"]["coverage"] == "partial"


def test_a_move_into_a_directory_already_there_needs_no_init(tmp_path: Path):
    files = {"pkg/__init__.py": "", "pkg/ns/a.py": "", "pkg/other/b.py": ""}

    _, [move] = _moved(_project(tmp_path, files), ("pkg.ns.a", "pkg.other.a"))

    assert move.unresolved == ()


@pytest.mark.parametrize(
    ("files", "move", "importer"),
    [
        (
            {
                "pkg/__init__.py": "",
                "pkg/x.py": "from pkg import b\n",
                "pkg/b.py": "from pkg import x\n",
            },
            ("pkg.b", "zz"),
            "pkg.x",
        ),
        (
            {
                "helpers/__init__.py": "",
                "helpers/h.py": "from app import x\n",
                "app/__init__.py": "",
                "app/x.py": "from helpers import h\nh.f()\n",
            },
            ("helpers.h", "h2"),
            "app.x",
        ),
        (
            {
                "pkg/__init__.py": "",
                "pkg/x.py": "from pkg import sub\n",
                "pkg/sub/__init__.py": "from pkg import x\n",
            },
            ("pkg.sub", "sublib"),
            "pkg.x",
        ),
    ],
)
def test_a_top_level_target_is_imported_by_its_name(
    tmp_path: Path, files: dict[str, str], move: tuple[str, str], importer: str
):
    root = _project(tmp_path, files)
    graph = internal_subgraph(build_graph(root))
    target = move[1]

    moved, _ = _moved(root, move)
    report = find_simulate_with_moves(graph, [move], SimulateOptions(project_root=root))

    assert "" not in moved
    assert _out(moved, importer) == {target}
    assert _out(moved, target) == {importer}
    # The cycle is renamed: not fixed, and not a new one either (#1818).
    assert (report.cycles.added, report.cycles.resolved, report.cycles.grown) == ((), (), ())


@pytest.mark.parametrize(
    ("extra", "move"),
    [
        ({"pkg/other/__pycache__/x.pyc": ""}, ("pkg.core", "pkg.other")),
        ({"pkg/other/deep/__pycache__/x.pyc": ""}, ("pkg.core", "pkg.other")),
        ({"pkg/conf.example.py": ""}, ("pkg.app", "pkg.conf.b")),
        ({"pkg/conf.example.py": ""}, ("pkg.app", "pkg.conf")),
    ],
)
def test_leftovers_and_dotted_file_names_are_not_in_the_way(
    tmp_path: Path, extra: dict[str, str], move: tuple[str, str]
):
    moved, _ = _moved(_project(tmp_path, {**LAYOUT, **extra}), move)

    assert move[0] not in moved


@pytest.mark.parametrize("server_cache", [True, False], ids=["cached", "cold"])
def test_the_server_parses_each_file_once_for_a_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server_cache: bool
):
    """The graph and the rewrite come from one parse of each file (#1987)."""
    root = _project(tmp_path, LAYOUT)
    parses: list[str] = []

    def counting(real):
        def wrapper(*args, **kwargs):
            parses.append(real.__name__)
            return real(*args, **kwargs)

        return wrapper

    # The scan and the server's cache each reach the parser by their own name.
    monkeypatch.setattr("archy.graph.parse_file", counting(graph.parse_file))
    monkeypatch.setattr("archy.index.parse_file_bytes", counting(index.parse_file_bytes))
    if not server_cache:
        monkeypatch.setattr("archy.mcp_runs_core._manager_for", lambda *a, **k: None)
    spec = EdgeSpec.model_validate({"from": "pkg.core.utils", "to": "pkg.infra.utils"})

    report = run_simulate(root, add=[], remove=[], move=[spec])

    assert report.applied.moves[0].modules == ("pkg.core.utils",)
    assert len(parses) == len(list(root.rglob("*.py")))
