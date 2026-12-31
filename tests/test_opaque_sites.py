"""Runtime imports archy cannot read, listed beside a blast radius (#831)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.impact import MAX_OPAQUE_SITES, find_impact
from archy.mcp_runs import run_affected, run_graph, run_impact
from archy.parser import parse_source

_LOADER = """import importlib
from pkg import target


def load(name):
    return importlib.import_module(name)


class Plugins:
    def load(self):
        return __import__("pkg." + self.name)
"""


def _project(root: Path) -> Path:
    """`loader` imports `target` and has two unreadable calls; `test_loader`
    imports `loader` and has one; `elsewhere` has one and depends on neither."""
    (root / "pkg").mkdir()
    (root / "tests").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "tests" / "__init__.py").write_text("")
    (root / "pkg" / "target.py").write_text("")
    (root / "pkg" / "loader.py").write_text(_LOADER)
    (root / "pkg" / "elsewhere.py").write_text("__import__(NAME)\n")
    (root / "tests" / "test_loader.py").write_text("from pkg import loader\n__import__(x)\n")
    return root


_FOUND = [
    ("pkg.loader", 6, "load"),
    ("pkg.loader", 11, "Plugins.load"),
    ("tests.test_loader", 2, None),
]


def _rows(sites) -> list[tuple]:
    return [(s["module"], s["line"], s["function"]) for s in sites]


def test_only_calls_whose_target_cannot_be_read_are_opaque():
    parsed = parse_source(
        b"import importlib\n"
        b'importlib.import_module("os.path")\n'  # readable, if outside the project
        b'importlib.import_module(".sub", __name__)\n'
        b'importlib.import_module(f"a.{b}")\n'
        b'__import__("a", level=1)\n'
        b"__import__()\n"
        b"loader.import_module(name)\n"
    )

    assert [site.line for site in parsed.opaque_imports] == [3, 4, 5]
    assert [ref.module for ref in parsed.dynamic_imports] == ["os.path"]


def test_impact_lists_the_sites_in_the_changed_and_impacted_modules(tmp_path: Path):
    root = _project(tmp_path)

    result = find_impact(build_graph(root), [root / "pkg" / "target.py"])

    dumped = result.model_dump()
    assert _rows(dumped["opaque_sites"]) == _FOUND
    assert dumped["opaque_sites_omitted"] == 0
    assert dumped["opaque_sites"][0]["path"] == str((root / "pkg" / "loader.py").resolve())


def test_affected_lists_them_too_tests_included(tmp_path: Path):
    root = _project(tmp_path)

    result = find_affected(build_graph(root), [root / "pkg" / "target.py"], project_root=root)

    assert _rows(result.model_dump()["opaque_sites"]) == _FOUND


def test_a_leaf_with_no_dependents_still_shows_its_own_sites(tmp_path: Path):
    """The case that matters: `impacted` is empty and the zero is not the whole story."""
    root = _project(tmp_path)

    result = find_impact(build_graph(root), [root / "pkg" / "elsewhere.py"])

    assert result.impacted == ()
    assert [(s.module, s.line) for s in result.opaque_sites] == [("pkg.elsewhere", 1)]
    changed_only = find_affected(
        build_graph(root), [root / "pkg" / "elsewhere.py"], project_root=root
    )
    assert [(s.module, s.line) for s in changed_only.opaque_sites] == [("pkg.elsewhere", 1)]


def test_the_list_is_capped_and_says_by_how_much(tmp_path: Path):
    assert MAX_OPAQUE_SITES == 20
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "many.py").write_text("__import__(x)\n" * (MAX_OPAQUE_SITES + 3))

    result = find_impact(build_graph(tmp_path), [tmp_path / "pkg" / "many.py"])

    assert [s.line for s in result.opaque_sites] == list(range(1, MAX_OPAQUE_SITES + 1))
    assert result.opaque_sites_omitted == 3
    target = str(tmp_path / "pkg" / "many.py")
    text = CliRunner().invoke(main, ["impact", str(tmp_path), "--file", target]).output
    assert f"make {MAX_OPAQUE_SITES + 3} runtime import(s)" in text
    assert "# 3 more not shown" in text
    affected = find_affected(
        build_graph(tmp_path), [tmp_path / "pkg" / "many.py"], project_root=tmp_path
    )
    assert affected.opaque_sites_omitted == 3
    for args in (
        ["impact", str(tmp_path), "--file", target, "--format", "json"],
        ["affected", str(tmp_path), target, "--json"],
    ):
        assert json.loads(CliRunner().invoke(main, args).output)["opaque_sites_omitted"] == 3


def test_cli_text_and_json_and_mcp_carry_them(tmp_path: Path):
    root = _project(tmp_path)
    target = str(root / "pkg" / "target.py")

    for args, as_json in (
        (["impact", str(root), "--file", target], ["--format", "json"]),
        (["affected", str(root), target], ["--json"]),
    ):
        text = CliRunner().invoke(main, args)
        raw = CliRunner().invoke(main, [*args, *as_json])
        assert text.exit_code == 0 and raw.exit_code == 0, text.output + raw.output
        assert "these modules make 3 runtime import(s) archy cannot read" in text.output
        assert "loader.py:11 in Plugins.load" in text.output
        assert _rows(json.loads(raw.output)["opaque_sites"]) == _FOUND

    files = [Path("pkg/target.py")]
    assert _rows(run_impact(root, files=files).model_dump()["opaque_sites"]) == _FOUND
    ran = run_affected(root, files=files, depth=5, test_filter=None).model_dump()
    assert _rows(ran["opaque_sites"]) == _FOUND


def test_graph_json_serializes_the_node_attribute(tmp_path: Path):
    root = _project(tmp_path)

    result = CliRunner().invoke(main, ["graph", str(root), "--format", "json"])

    assert result.exit_code == 0, result.output
    nodes = {node["id"]: node for node in json.loads(result.output)["nodes"]}
    assert nodes["pkg.elsewhere"]["opaque_imports"] == [
        {"line": 1, "function": None, "prefix": None}
    ]
    assert "opaque_imports" not in nodes["pkg.target"]


def test_a_changed_module_is_not_also_listed_as_impacted(tmp_path: Path):
    """`loader` imports `target`; with both changed it is not a dependent of itself."""
    root = _project(tmp_path)
    files = [root / "pkg" / "target.py", root / "pkg" / "loader.py"]

    result = find_impact(build_graph(root), files)

    assert result.changed == ("pkg.loader", "pkg.target")
    assert result.impacted == ("tests.test_loader",)
    assert _rows([s.model_dump() for s in result.opaque_sites]) == _FOUND


def _package(root: Path, files: dict[str, str]) -> Path:
    (root / "pkg").mkdir()
    for name, body in {"__init__": "", **files}.items():
        (root / "pkg" / f"{name}.py").write_text(body)
    return root


def test_the_changed_modules_own_sites_come_first_and_survive_the_cap(tmp_path: Path):
    imports = "from pkg import zz_changed\n"
    root = _package(
        tmp_path,
        {
            "zz_changed": "__import__(x)\n",
            "aa": imports + "__import__(x)\n" * MAX_OPAQUE_SITES,
            "bb": imports + "__import__(x)\n",
        },
    )

    result = find_impact(build_graph(root), [root / "pkg" / "zz_changed.py"])

    modules = [site.module for site in result.opaque_sites]
    # The edited module, then dependents by name; `bb` is past the cap.
    assert modules == ["pkg.zz_changed"] + ["pkg.aa"] * (MAX_OPAQUE_SITES - 1)
    assert result.opaque_sites_omitted == 2


def test_dependents_are_listed_in_name_order(tmp_path: Path):
    names = [f"m{i}" for i in range(8)]
    body = "from pkg import base\n__import__(x)\n"
    root = _package(tmp_path, {"base": "", **dict.fromkeys(names, body)})

    result = find_impact(build_graph(root), [root / "pkg" / "base.py"])

    assert [site.module for site in result.opaque_sites] == [f"pkg.{name}" for name in names]


def test_a_conftest_that_is_expanded_away_keeps_its_sites(tmp_path: Path):
    """`affected` swaps an impacted conftest for the tests under it."""
    root = _project(tmp_path)
    (root / "tests" / "conftest.py").write_text(
        "from pkg import target\n\n\ndef plug(n):\n    __import__(n)\n"
    )

    result = find_affected(build_graph(root), [root / "pkg" / "target.py"], project_root=root)

    assert "tests.conftest" not in (*result.impacted_tests, *result.impacted_modules)
    assert ("tests.conftest", 5, "plug") in _rows([s.model_dump() for s in result.opaque_sites])


def test_affected_stops_at_its_depth(tmp_path: Path):
    root = _project(tmp_path)

    result = find_affected(
        build_graph(root), [root / "pkg" / "target.py"], project_root=root, depth=1
    )

    # `test_loader` is two hops away.
    assert [site.module for site in result.opaque_sites] == ["pkg.loader", "pkg.loader"]


def test_quiet_affected_says_so_on_stderr_and_keeps_stdout_for_paths(tmp_path: Path):
    root = _project(tmp_path)

    result = CliRunner().invoke(
        main, ["affected", str(root), str(root / "pkg" / "target.py"), "-q"]
    )

    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str((root / "tests" / "test_loader.py").resolve())]
    assert "runtime import(s) archy cannot read" in result.stderr


def test_mcp_full_graph_keeps_opaque_import_sites(tmp_path: Path):
    graph = run_graph(
        _project(tmp_path), response_format="full", internal_only=True, max_nodes=500, top_n=20
    )
    nodes = {n["id"]: n for n in graph.model_dump(mode="json")["nodes"]}
    assert nodes["pkg.loader"]["opaque_imports"] == [
        {"line": 6, "function": "load", "prefix": None},
        {"line": 11, "function": "Plugins.load", "prefix": "pkg."},
    ]
    assert nodes["pkg.elsewhere"]["opaque_imports"] == [
        {"line": 1, "function": None, "prefix": None}
    ]
    assert nodes["pkg.target"]["opaque_imports"] == []


def test_outside_runtime_imports_qualify_nonempty_selection_on_all_surfaces(tmp_path: Path):
    root = _project(tmp_path)
    target = root / "pkg" / "target.py"
    (root / "pkg" / "runtime.py").write_text(
        'import importlib\ndef load(n):\n    return importlib.import_module("pkg." + n)\n'
    )
    (root / "tests" / "test_runtime.py").write_text("from pkg import runtime\n")
    changed = [target]
    graph = build_graph(root)
    for result in (
        find_impact(graph, changed),
        find_affected(graph, changed, project_root=root),
    ):
        assert {s.module for s in result.opaque_sites_outside} == {"pkg.elsewhere", "pkg.runtime"}
        assert not result.opaque_sites_omitted
        assert result.opaque_sites_outside[0].module == "pkg.runtime"
        assert "lower bound" in (result.opaque_sites_caveat or "")
    for args, json_arg in (
        (["impact", str(root), "--file", str(target)], ["--format", "json"]),
        (["affected", str(root), str(target)], ["--json"]),
    ):
        text = CliRunner().invoke(main, args)
        assert text.exit_code == 0
        assert "lower bound" in text.output and "runtime.py:3" in text.output
        raw = CliRunner().invoke(main, [*args, *json_arg])
        assert raw.exit_code == 0
        value = json.loads(raw.output)
        assert value["opaque_sites_outside"][0]["module"] == "pkg.runtime"
        assert "lower bound" in value["opaque_sites_caveat"]
    for result in (
        run_impact(root, files=[Path("pkg/target.py")]),
        run_affected(root, files=[Path("pkg/target.py")], depth=5, test_filter=None),
    ):
        assert result.model_dump()["opaque_sites_outside"][0]["module"] == "pkg.runtime"
        assert "lower bound" in result.model_dump()["opaque_sites_caveat"]
    quiet = CliRunner().invoke(main, ["affected", str(root), str(target), "-q"])
    assert quiet.exit_code == 0
    assert quiet.stdout.splitlines() == [str((root / "tests" / "test_loader.py").resolve())]
    assert "lower bound" in quiet.stderr


def test_outside_sites_cap_prioritises_prefix_but_does_not_filter(tmp_path: Path):
    root = _package(
        tmp_path,
        {
            "target": "",
            "aa": "__import__(name)\n" * MAX_OPAQUE_SITES,
            "zz": '__import__(f"pkg.{name}")\n',
            "zy": '__import__("other." + name)\n',
        },
    )
    result = find_impact(build_graph(root), [root / "pkg" / "target.py"])
    assert result.impacted == ()
    assert result.opaque_sites == ()
    assert result.opaque_sites_outside[0].module == "pkg.zz"
    assert len(result.opaque_sites_outside) == MAX_OPAQUE_SITES
    assert result.opaque_sites_outside_omitted == 2


def test_no_outside_warning_when_no_sites_or_no_resolved_change(tmp_path: Path):
    root = _package(tmp_path, {"target": ""})
    result = find_impact(build_graph(root), [root / "pkg" / "target.py"])
    assert result.opaque_sites_outside == ()
    assert result.opaque_sites_caveat is None
    (root / "pkg" / "loader.py").write_text("__import__(name)\n")
    result = find_impact(build_graph(root), [root / "not-found.py"])
    assert result.opaque_sites_outside == ()
    assert result.opaque_sites_caveat is None


def test_whole_suite_selection_does_not_warn_that_tests_may_be_missing(tmp_path: Path):
    root = _project(tmp_path)
    (root / "tests" / "conftest.py").write_text("")
    result = find_affected(build_graph(root), [root / "tests" / "conftest.py"], project_root=root)
    assert result.whole_suite_reason
    assert result.impacted_tests == ("tests.test_loader",)
    assert any(site.module == "pkg.elsewhere" for site in result.opaque_sites_outside)
    assert result.opaque_sites_caveat is None
