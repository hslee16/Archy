"""The MCP server surface: registry, output schemas, error model, warm index, cold fallback."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from archy.mcp import (
    create_server,
)
from tests.mcp_helpers import (
    _PROJECT_PATH_ARGS,
    _cold_fallback_callers,
    _git,
    _init_git_repo,
    _list_tools,
    _output_schema,
    _return_models,
    _schema_properties_named,
)
from tests.mcp_helpers import call_tool as _call_tool


def test_all_tools_declare_human_friendly_title():
    # The 2025-06-18 revision added a display `title` so `name` stays a
    # programmatic id. Assert every tool sets a non-empty title distinct from
    # its name.
    server = create_server()
    tools = _list_tools(server)
    for tool in tools:
        assert tool.title, f"{tool.name} has no display title"
        assert tool.title != tool.name, f"{tool.name} title duplicates the name"


def test_all_tools_declare_output_schema():
    # 2025-06-18 structured output: the SDK derives an `outputSchema` (JSON
    # Schema) from each tool's return annotation. Assert every tool declares
    # one and it is an object schema, since `structuredContent` must be a JSON
    # object (sequence/union returns are wrapped under a `result` key to honor
    # this -- see the `archy.mcp` module docstring).
    server = create_server()
    tools = _list_tools(server)
    for tool in tools:
        schema = _output_schema(tool)
        assert schema is not None, f"{tool.name} has no outputSchema"
        assert schema.get("type") == "object", f"{tool.name} outputSchema is not an object"


def _computed_fields(server) -> list[tuple[str, str, str, set[str]]]:
    """(tool, model, computed field, properties the tool's schema gives that model)."""
    schemas = {tool.name: _output_schema(tool) for tool in asyncio.run(server.list_tools())}
    rows = []
    for tool in server._tool_manager.list_tools():
        schema = schemas[tool.name]
        assert schema is not None, tool.name
        for model in _return_models(tool.fn):
            props = _schema_properties_named(schema, model.__name__)
            rows += [(tool.name, model.__name__, f, props) for f in model.model_computed_fields]
    return rows


def test_output_schema_advertises_every_computed_field():
    rows = _computed_fields(create_server())
    seen = {(model, field) for _, model, field, _ in rows}
    missing = [
        f"{tool} {model}.{field}" for tool, model, field, props in rows if field not in props
    ]

    assert ("Impact", "empty_caveat") in seen
    assert ("Affected", "empty_caveat") in seen
    assert ("Affected", "deleted_reason") in seen
    assert ("StrictVerdict", "passed") in seen
    assert ("StrictVerdict", "reason") in seen
    assert ("RankedConventions", "gate_modules") in seen
    assert ("LayerCoverage", "layers_present") in seen
    assert missing == []


def test_every_tool_argument_model_refuses_an_unknown_key():
    """The strict model itself, apart from the server's own key check (#662).

    The model is built as a subclass with its own config, because the
    `create_model` spelling cannot start on pydantic 2.11.0 to 2.11.3 (#1879).
    A subclass that lost `extra="forbid"` would still start, so this pins it.
    """
    tools = create_server()._tool_manager.list_tools()
    assert tools

    for tool in tools:
        model = tool.fn_metadata.arg_model
        (generated,) = model.__bases__
        assert issubclass(generated, BaseModel)
        # Still the generated model in every other respect: its fields, the name
        # the advertised schema uses as its title, and a module of archy's own.
        assert "path" in model.model_fields, tool.name
        assert list(model.model_fields) == list(generated.model_fields), tool.name
        assert model.__name__ == generated.__name__ == f"{tool.name}Arguments"
        assert model.__module__ == "archy.mcp"
        with pytest.raises(ValidationError) as refused:
            model.model_validate({"no_such_argument": 1})
        kinds = {(error["type"], error["loc"]) for error in refused.value.errors()}
        assert ("extra_forbidden", ("no_such_argument",)) in kinds, tool.name


def test_project_path_guard_covers_every_registered_tool():
    server = create_server()
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert set(_PROJECT_PATH_ARGS) == names


def test_create_server_registers_loop_prompt():
    server = create_server()
    prompts = asyncio.run(server.list_prompts())
    assert any(p.name == "loop" for p in prompts)


def test_manager_cache_key_distinguishes_config(tmp_path: Path):
    # Regression for the stale-manager blocker: the key must fold in the
    # graph-building kwargs, not just the root, or a config change is ignored.
    from archy.mcp_runs import _manager_cache_key

    base = _manager_cache_key(tmp_path, {})
    same = _manager_cache_key(tmp_path, {"extra_roots": ()})
    diff_roots = _manager_cache_key(tmp_path, {"extra_roots": ("src",)})
    diff_ignored = _manager_cache_key(tmp_path, {"ignored_dirs": frozenset({"build"})})

    # Empty kwargs and explicit defaults collapse to the same key (one manager).
    assert base == same
    # A different config yields a different key (a fresh manager).
    assert diff_roots != base
    assert diff_ignored != base
    assert diff_roots != diff_ignored


def test_manager_for_reuses_or_evicts_by_config(tmp_path: Path):
    from archy.mcp_runs import _MANAGERS, _manager_for

    (tmp_path / "src").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "__init__.py").touch()
    created = []

    def make(**kwargs):
        # Track every manager the moment it is created so a mid-test failure
        # still tears down its watcher + connection in the finally block.
        manager = _manager_for(tmp_path, **kwargs)
        created.append(manager)
        return manager

    try:
        m1 = make(extra_roots=("src",))
        m1_again = make(extra_roots=("src",))
        # Same config -> same cached manager (no new watcher/connection).
        assert m1 is m1_again

        m2 = make(extra_roots=("lib",))
        # Different config -> distinct manager, and the superseded one is evicted
        # so a root never accumulates managers (one live config at a time).
        # Scope the count to this root: other tests leak managers into the
        # module-global for other roots.
        assert m2 is not m1
        root_key = str(tmp_path.resolve())
        same_root = [k for k in _MANAGERS if k[0] == root_key]
        assert len(same_root) == 1
        assert _MANAGERS[same_root[0]] is m2
    finally:
        for manager in set(created):
            manager.stop()
        _MANAGERS.clear()


def test_a_cache_failure_retires_the_manager_for_recreation(tmp_path: Path):
    """#1614: a dead SQLite handle must not fail warm calls for the server's life."""
    from archy.mcp_runs import _MANAGERS, _manager_for
    from archy.mcp_runs_core import _warm_or_cold

    (tmp_path / "__init__.py").touch()
    manager = _manager_for(tmp_path)
    assert manager is not None

    def broken_warm(_manager, **_kwargs):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    def cold(_path, **_kwargs):
        return "cold"

    assert _warm_or_cold(tmp_path, {}, broken_warm, cold) == "cold"
    assert manager not in _MANAGERS.values()
    assert manager.watching is False

    replacement = _manager_for(tmp_path)
    assert replacement is not None and replacement is not manager


def test_a_subtree_that_loses_ownership_retires_its_manager(tmp_path: Path):
    """#1615: `git init` above a served folder must stop the folder's watcher."""
    from archy.mcp_runs import _MANAGERS, _manager_for

    root = tmp_path / "repo"
    child = root / "pkg"
    child.mkdir(parents=True)
    (child / "__init__.py").touch()
    manager = _manager_for(child)
    assert manager is not None
    assert len(_MANAGERS) == 1

    _init_git_repo(root)

    assert _manager_for(child) is None
    assert _MANAGERS == {}
    assert manager.watching is False


def test_a_parent_manager_retires_a_child_manager(tmp_path: Path):
    """#1615: a child served before its parent must not keep a second index."""
    from archy.mcp_runs import _MANAGERS, _manager_for

    base = tmp_path / "g4"
    child = base / "sub" / "child"
    child.mkdir(parents=True)
    (child / "__init__.py").touch()
    child_manager = _manager_for(child)
    parent_manager = _manager_for(base)
    assert child_manager is not None and parent_manager is not None

    assert _manager_for(child) is None
    assert list(_MANAGERS.values()) == [parent_manager]
    assert child_manager.watching is False


def _subdir_project(root: Path) -> Path:
    """A committed git repo ignoring `/.archy/`, with a package nested in `src/app`.

    `tools/` sits outside `src/app` and imports into it, so the root's score
    differs from the subtree's and a subpath call answered from the root's graph
    would not pass for the subtree's own answer.
    """
    root.mkdir()
    _init_git_repo(root)
    (root / ".gitignore").write_text("/.archy/\n")
    for pkg in ("src/app", "src/app/core", "src/app/api", "tools"):
        (root / pkg).mkdir(parents=True)
        (root / pkg / "__init__.py").write_text("")
    (root / "src/app/core/x.py").write_text("X = 1\n")
    (root / "src/app/api/v.py").write_text("from app.core import x\n")
    (root / "tools/run.py").write_text("from app.api import v\nfrom app.core import x\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _index_dbs(root: Path) -> list[Path]:
    return sorted(root.rglob("index.db"))


def _git_status(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_read_only_tool_keeps_the_cache_out_of_git(tmp_path: Path):
    _init_git_repo(tmp_path)
    (tmp_path / "__init__.py").touch()
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    _, result = _call_tool(create_server(), "archy_cycles", {"path": str(tmp_path)})
    assert result is not None
    state = tmp_path / ".archy"
    assert (state / "index.db").is_file()
    assert _git_status(tmp_path) == ""

    (state / "index.db-wal").touch()
    (state / "history.jsonl").touch()
    (state / "baseline.json").touch()
    _git(tmp_path, "add", "-A")
    assert _git_status(tmp_path).splitlines() == [
        "A  .archy/baseline.json",
        "A  .archy/history.jsonl",
    ]


def test_read_only_tool_preserves_custom_ignore_rules(tmp_path: Path):
    _init_git_repo(tmp_path)
    (tmp_path / "__init__.py").touch()
    ignore = tmp_path / ".archy" / ".gitignore"
    ignore.parent.mkdir()
    ignore.write_bytes(b"/private.txt\r\n")
    before = _git_status(tmp_path)
    _, result = _call_tool(create_server(), "archy_graph", {"path": str(tmp_path)})
    assert result is not None and result["result"]["module_count"] == 1
    assert ignore.read_bytes() == b"/private.txt\r\n"
    assert _git_status(tmp_path) == before


@pytest.mark.parametrize("config", ["", "layers: {}\nmax_modules: 0\nexclude: [pkg]\n"])
def test_no_cache_or_watcher_when_discovery_finds_no_modules(tmp_path: Path, config: str):
    from archy.mcp_runs import _MANAGERS

    (tmp_path / "notes.txt").touch()
    if config:
        (tmp_path / "archy.yaml").write_text(config)
        (tmp_path / "pkg").mkdir()
        (tmp_path / "pkg" / "__init__.py").touch()
    _, result = _call_tool(create_server(), "archy_graph", {"path": str(tmp_path)})
    assert result is not None and result["result"]["module_count"] == 0
    assert not (tmp_path / ".archy").exists()
    assert not _MANAGERS


def test_subpath_tool_call_reuses_the_project_roots_index(tmp_path: Path):
    """`archy_score` on `src/app` after the root: one manager, one index.db (#753).

    Before the fix each subdirectory got its own manager, watcher and
    `<subdir>/.archy/index.db`, which a root `/.archy/` ignore does not cover.
    The subpath's score is pinned against a cold `archy score src/app` run in a
    separate process, so it does not share a manager with the call it checks.
    """
    from archy.mcp_runs import _MANAGERS

    project = _subdir_project(tmp_path / "proj")
    sub = project / "src" / "app"
    assert sorted(
        p.relative_to(sub).as_posix() for p in sub.rglob("*.py") if p.stem != "__init__"
    ) == ["api/v.py", "core/x.py"]

    server = create_server()
    _, root_score = _call_tool(server, "archy_score", {"path": str(project)})
    _, sub_score = _call_tool(server, "archy_score", {"path": str(sub)})
    assert root_score is not None and sub_score is not None

    assert _index_dbs(project) == [project / ".archy" / "index.db"]
    assert len(_MANAGERS) == 1
    assert _git_status(project) == ""

    cli = subprocess.run(
        [sys.executable, "-m", "archy.cli", "score", str(sub), "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stderr
    cold = json.loads(cli.stdout[cli.stdout.index("{") :])
    sub_result = sub_score["result"]
    # The fixture separates the two answers, so equality below is not the root's.
    assert root_score["result"]["overall"] != cold["overall"]
    assert sub_result["overall"] == cold["overall"]
    assert sub_result["components"] == cold["components"]
    assert sub_result["inputs"]["module_count"] == cold["inputs"]["module_count"] == 5


def test_subpath_first_does_not_plant_an_index_in_the_source_tree(tmp_path: Path):
    """A subpath called before the root still leaves the source tree clean (#753)."""
    from archy.mcp_runs import _MANAGERS

    project = _subdir_project(tmp_path / "proj")
    server = create_server()
    _call_tool(server, "archy_score", {"path": str(project / "src" / "app")})
    _call_tool(server, "archy_score", {"path": str(project / "src" / "app" / "core")})
    assert _index_dbs(project) == []
    _call_tool(server, "archy_score", {"path": str(project)})

    assert _index_dbs(project) == [project / ".archy" / "index.db"]
    assert len(_MANAGERS) == 1
    assert _git_status(project) == ""


@pytest.mark.parametrize("order", ["outer_first", "inner_first"])
def test_nested_repo_gets_no_index_in_either_order(tmp_path: Path, order: str):
    """A repository nested in a served project gets no `.archy/index.db` (#753).

    It is its own VCS root, but its tree is inside the outer project's, so its
    own index would land below the outer root. Either call order gives the same
    answer: the decision reads the file system, not the live managers.
    """
    from archy.mcp_runs import _MANAGERS

    project = _subdir_project(tmp_path / "proj")
    inner = project / "vendor" / "inner"
    (inner / "lib").mkdir(parents=True)
    _init_git_repo(inner)
    (inner / "lib" / "__init__.py").write_text("")
    (inner / "lib" / "m.py").write_text("M = 1\n")
    assert (inner / ".git").is_dir()

    server = create_server()
    calls = [project, inner] if order == "outer_first" else [inner, project]
    scores = {p: _call_tool(server, "archy_score", {"path": str(p)})[1] for p in calls}
    inner_score = scores[inner]
    assert inner_score is not None
    assert inner_score["result"]["inputs"]["module_count"] == 2

    assert _index_dbs(project) == [project / ".archy" / "index.db"]
    assert len(_MANAGERS) == 1


@pytest.mark.parametrize("order", ["root_first", "package_first"])
def test_subfolder_archy_yaml_gets_no_index_in_either_order(tmp_path: Path, order: str):
    """An archy.yaml in a package folder does not give that folder a manager (#753).

    Inside a repository only its root owns the tree, so a monorepo package with
    its own archy.yaml builds cold and the root keeps the one index.
    """
    from archy.mcp_runs import _MANAGERS

    project = _subdir_project(tmp_path / "proj")
    package = project / "src" / "app"
    (package / "archy.yaml").write_text("layers: {}\n")

    server = create_server()
    calls = [project, package] if order == "root_first" else [package, project]
    for path in calls:
        _call_tool(server, "archy_score", {"path": str(path)})

    assert _index_dbs(project) == [project / ".archy" / "index.db"]
    assert len(_MANAGERS) == 1


def test_mcp_load_graph_trips_scan_size_guard(tmp_path: Path):
    from archy.graph import ScanTooLargeError
    from archy.mcp_runs import _load_graph

    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for i in range(5):
        (pkg / f"mod{i}.py").write_text("x = 1\n")
    (tmp_path / "archy.yaml").write_text("layers: {}\nforbid: []\nmax_modules: 2\n")
    # The guard fires inside `_manager_for` before the watcher is scheduled.
    with pytest.raises(ScanTooLargeError):
        _load_graph(tmp_path, internal_only=True)


@pytest.mark.parametrize("caller", ["load_graph", "check", "duplicates"])
def test_cold_fallback_keeps_the_scan_size_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller: str
):
    """A cache that fails must not turn the scan-size guard off.

    The guard in `_manager_for` runs only when a manager is first created. If the
    cache then fails (`sqlite3.Error` / `OSError`) on a project that has grown
    past `max_modules`, the cold fallback is the only thing between the server and
    an unbounded scan of a vendored tree, the #216 failure mode. Dropping
    `max_modules` from the cold call passed the whole suite before this test.
    """
    import archy.mcp_runs_core as mcp_module
    from archy.graph import ScanTooLargeError

    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for i in range(5):
        (pkg / f"mod{i}.py").write_text("x = 1\n")
    config = tmp_path / "archy.yaml"
    call = _cold_fallback_callers()[caller]

    manager_attempts: list[Path] = []

    def broken(path: Path, **kwargs):
        manager_attempts.append(path)
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(mcp_module, "_manager_for", broken)

    # Control: the same broken cache and the same project, with room under the
    # limit, answers. This shows the cold path is the one running, and that the
    # raise below comes from the guard rather than from the broken cache.
    config.write_text("layers: {}\nforbid: []\nmax_modules: 1000\n")
    call(tmp_path)
    assert manager_attempts, "the cache was never tried, so the cold path was not exercised"

    manager_attempts.clear()
    config.write_text("layers: {}\nforbid: []\nmax_modules: 2\n")
    with pytest.raises(ScanTooLargeError) as caught:
        call(tmp_path)
    assert manager_attempts, "the cache was never tried, so the cold path was not exercised"
    assert caught.value.limit == 2
    assert caught.value.count > 2


# The tool set is pinned exactly: adding or removing a tool without a deliberate decision
# fails here. Folded tools live behind mode/view/param switches on the survivors (see the
# `archy.mcp` module docstring).
_EXPECTED_TOOLS = frozenset(
    {
        "archy_score",
        "archy_cycles",
        "archy_check",
        "archy_impact",
        "archy_snapshot",
        "archy_diff",
        "archy_graph",
        "archy_what_to_refactor_next",
        "archy_dsm",
        "archy_simulate",
        "archy_duplicates",
        # `archy_health` lists the functions over CodeScene-style smell thresholds,
        # each with the measured value and the threshold (#871). A diagnostic,
        # never a score axis; it reads files directly and does not touch the warm index.
        "archy_health",
        # `archy_conventions` reports a project's derived house style (naming
        # families, mirrored surfaces, gate inventory, model census) so an
        # agent stops re-deriving conventions by reading source.
        "archy_conventions",
        # `archy_module_view` is the same census as a LOOKUP on one module,
        # complete and unranked. Kept a separate tool rather than a
        # parameter on `archy_conventions` because a union return type makes
        # FastMCP wrap every payload under a `result` key, which would change
        # the released tool's wire format for consumers that never asked for
        # this feature.
        "archy_module_view",
        # `archy_brief` composes conventions + coverage + contracts into one
        # call. It was CLI-only until a usage signal appeared (#427).
        "archy_brief",
    }
)


def test_create_server_registers_expected_tools():
    server = create_server()
    tools = _list_tools(server)
    names = {t.name for t in tools}
    assert names == _EXPECTED_TOOLS
    assert len(names) == 15


@pytest.mark.parametrize(
    "tool_name",
    sorted(_EXPECTED_TOOLS),
)
def test_all_tools_forbid_additional_properties(tool_name: str):
    """Every advertised inputSchema must reject undeclared properties (#662)."""
    server = create_server()
    tool = next(t for t in _list_tools(server) if t.name == tool_name)
    schema = tool.model_dump(by_alias=True)["inputSchema"]
    assert schema.get("additionalProperties") is False
