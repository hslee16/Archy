"""What a `.py` symlink still gets wrong or right after #1821 (#1820).

Fixed and tested here: a file that links make into several modules, a link
pytest collects, and a changed link whose target is outside the project. The
rest are known limits, written up in docs/CONFIGURATION.md, and the tests named
`..._known_limit` pin what archy does today so that a change is noticed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.conventions import compute_conventions
from archy.coupling import (
    CoChangeData,
    co_changed_with,
    compute_coupling,
    internal_module_paths,
)
from archy.duplicates import compute_duplicates
from archy.gitlog import changed_files_since
from archy.graph import build_graph, discover_modules
from archy.graph_hints import resolve_modules
from archy.headers import compute_headers
from archy.impact import find_impact
from archy.mcp_runs_graph import run_affected


def _write(root: Path, name: str, text: str = "") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _link(root: Path, name: str, target: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    assert path.is_symlink()
    return path


def _cli(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.stdout


def _quiet_paths(project: Path, *more: str) -> list[str]:
    """What `affected --quiet` prints, as paths under the project."""
    lines = _cli("affected", str(project), *more, "--quiet").splitlines()
    return [Path(line).relative_to(project.resolve()).as_posix() for line in lines]


def _every_surface(project: Path, changed: str) -> dict[str, list[str]]:
    """The tests `affected` selects for one changed file, from each surface on its own."""
    text = _cli("affected", str(project), str(project / changed))
    listed = text.split("Tests to run:\n")[1].split("\n\n")[0] if "Tests to run:" in text else ""
    as_json = json.loads(_cli("affected", str(project), str(project / changed), "--json"))
    mcp = run_affected(project, files=[Path(changed)], depth=None, test_filter=None)
    return {
        "text": [line.removeprefix("  - ") for line in listed.splitlines()],
        "quiet": _quiet_paths(project, str(project / changed)),
        "json": as_json["impacted_tests"],
        "mcp": list(mcp.model_dump()["impacted_tests"]),
    }


# Item 1: two packages whose `__init__.py` link to one file.


@pytest.fixture
def shared_init(tmp_path: Path) -> Path:
    """`pkg.a` and `pkg.b` are both packages, and one file is the `__init__` of each."""
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py")
    _write(root, "pkg/_shared/init.py", "X = 1\n")
    _link(root, "pkg/a/__init__.py", "../_shared/init.py")
    _link(root, "pkg/b/__init__.py", "../_shared/init.py")
    _write(root, "pkg/other.py", "Y = 1\n")
    _write(root, "tests/test_a.py", "import pkg.a\n")
    _write(root, "tests/test_b.py", "import pkg.b\n")
    return root


def _assert_two_modules_share_a_file(root: Path) -> None:
    paths = _paths(build_graph(root))
    assert paths["pkg.a"] != paths["pkg.b"]
    assert Path(paths["pkg.a"]).resolve() == Path(paths["pkg.b"]).resolve()


def _paths(graph) -> dict[str, str]:
    return {name: data["path"] for name, data in graph.nodes(data=True) if data.get("path")}


@pytest.mark.parametrize(
    "changed", ["pkg/a/__init__.py", "pkg/b/__init__.py", "pkg/_shared/init.py"]
)
def test_a_file_shared_by_two_packages_selects_the_tests_of_both(shared_init: Path, changed: str):
    """One file is both `pkg.a` and `pkg.b`, whichever of its three paths names it.

    `tests/test_a.py` imports `pkg.a` and `tests/test_b.py` imports `pkg.b`, and
    Python runs the edited file for each, so both tests are selected.
    """
    _assert_two_modules_share_a_file(shared_init)

    both = ["tests.test_a", "tests.test_b"]
    assert _every_surface(shared_init, changed) == {
        "text": both,
        "quiet": ["tests/test_a.py", "tests/test_b.py"],
        "json": both,
        "mcp": both,
    }


def test_impact_counts_every_module_of_a_shared_file(shared_init: Path):
    """The edit is to `pkg.a` and to `pkg.b`; their importers are the two test files."""
    _assert_two_modules_share_a_file(shared_init)

    result = find_impact(build_graph(shared_init), [shared_init / "pkg" / "b" / "__init__.py"])

    assert result.changed == ("pkg.a", "pkg.b")
    assert result.impacted == ("tests.test_a", "tests.test_b")


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("pkg/a/__init__.py", ["pkg.a", "pkg.b"]),
        ("pkg/b/__init__.py", ["pkg.b", "pkg.a"]),
        ("pkg/_shared/init.py", ["pkg.a", "pkg.b"]),
    ],
)
def test_a_path_resolves_to_every_module_of_its_file(
    shared_init: Path, ref: str, expected: list[str]
):
    """The package that sits at the path comes first, then the other one.

    No module sits at `pkg/_shared/init.py` itself, so there the order is by name.
    """
    graph = build_graph(shared_init)
    _assert_two_modules_share_a_file(shared_init)

    assert resolve_modules(graph, [ref], project_root=shared_init) == (expected, [])


def _changed_together(graph, *files: Path) -> CoChangeData:
    """The two files changed together in 3 of 3 commits each: confidence 3 / min(3, 3) = 1.0."""
    first, second = sorted(str(path.resolve()) for path in files)
    return CoChangeData(counts={first: 3, second: 3}, pair_support={(first, second): 3})


@pytest.mark.parametrize("other", ["other", "_a"], ids=["sorts after", "sorts before"])
def test_co_change_is_counted_for_every_module_of_a_shared_file(shared_init: Path, other: str):
    """No import joins the shared file and the other one, and the shared file is two modules.

    So there are two pairs, whichever of the two paths git happens to name first.
    """
    _write(shared_init, f"pkg/{other}.py", "Y = 1\n")
    graph = build_graph(shared_init)
    shared = shared_init / "pkg" / "_shared" / "init.py"
    assert internal_module_paths(graph)[str(shared.resolve())] == ("pkg.a", "pkg.b")
    cochange = _changed_together(graph, shared, shared_init / "pkg" / f"{other}.py")

    pairs = compute_coupling(graph, cochange, min_support=3, min_confidence=0.5)

    assert sorted({p.module_a, p.module_b} - {f"pkg.{other}"} for p in pairs) == [
        {"pkg.a"},
        {"pkg.b"},
    ]
    assert [p.confidence for p in pairs] == [1.0, 1.0]


def test_a_co_change_hint_names_a_module_once(shared_init: Path):
    """An edit to the shared file is to `pkg.a` and `pkg.b`; `pkg.other` is one hint, not two."""
    graph = build_graph(shared_init)
    shared = shared_init / "pkg" / "_shared" / "init.py"
    cochange = _changed_together(graph, shared, shared_init / "pkg" / "other.py")
    assert len(compute_coupling(graph, cochange, min_support=3, min_confidence=0.5)) == 2

    hints = co_changed_with(graph, cochange, frozenset({"pkg.a", "pkg.b"}), min_support=3)

    assert [(hint.module, hint.coupled_to) for hint in hints] == [("pkg.other", "pkg.a")]


def test_headers_for_a_shared_file_are_one_per_package_known_limit(shared_init: Path):
    """Pinned, not wanted: one file gets a header for each package it is.

    The file holds one. Here the two say the same, so nothing is stale; where
    they differ, `--write` puts in one and `--check` reports the other.
    """
    _write(shared_init, "pkg/_shared/init.py", "def work():\n    return 1\n")

    modules = discover_modules(shared_init)
    headers = compute_headers(compute_conventions(shared_init), shared_init, modules)

    shared = str((shared_init / "pkg" / "_shared" / "init.py").resolve())
    at_shared = [h.module for h in headers if str((shared_init / h.path).resolve()) == shared]
    assert at_shared == ["pkg.a", "pkg.b"]


# Item 2: a link pytest collects, to a file that is scanned too.


@pytest.fixture
def linked_test(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py")
    _write(root, "pkg/m.py", "V = 1\n")
    _write(root, "suites/checks.py", "import pkg.m\n\n\ndef test_ok():\n    assert pkg.m.V\n")
    return root


@pytest.mark.parametrize("name", ["test_x", "x_test"])
def test_a_test_named_link_to_a_scanned_file_is_selected(linked_test: Path, name: str):
    """pytest collects `tests/<name>.py` by its name, and its code imports `pkg.m`.

    So a change to `pkg/m.py` selects it, at the link's own path. `suites/checks.py`
    holds the same code under a name pytest does not collect: touched, not a test.
    """
    _link(linked_test, f"tests/{name}.py", "../suites/checks.py")
    graph = build_graph(linked_test)
    assert {"suites.checks", f"tests.{name}"} <= set(graph)

    assert _every_surface(linked_test, "pkg/m.py") == {
        "text": [f"tests.{name}"],
        "quiet": [f"tests/{name}.py"],
        "json": [f"tests.{name}"],
        "mcp": [f"tests.{name}"],
    }
    as_json = json.loads(
        _cli("affected", str(linked_test), str(linked_test / "pkg/m.py"), "--json")
    )
    assert as_json["impacted_modules"] == ["suites.checks"]


@pytest.mark.parametrize("changed", ["suites/checks.py", "tests/test_x.py"])
def test_editing_the_file_behind_a_test_link_selects_the_link(linked_test: Path, changed: str):
    """The edited file is `suites.checks` and is the test `tests/test_x.py` too."""
    _link(linked_test, "tests/test_x.py", "../suites/checks.py")

    as_json = json.loads(_cli("affected", str(linked_test), str(linked_test / changed), "--json"))

    assert as_json["changed"] == ["suites.checks", "tests.test_x"]
    assert _every_surface(linked_test, changed)["quiet"] == ["tests/test_x.py"]


def test_a_conftest_link_to_a_scanned_file_serves_the_tests_beside_it(linked_test: Path):
    """pytest loads `tests/conftest.py` for `tests/test_local.py`, whatever it links to.

    Nothing imports `suites.fixtures`, so only the conftest rule can select the
    test, and it is the only test file, so the whole suite is what is selected.
    """
    _write(linked_test, "suites/fixtures.py", "import pkg.m\n")
    _link(linked_test, "tests/conftest.py", "../suites/fixtures.py")
    _write(linked_test, "tests/test_local.py", "def test_ok():\n    pass\n")
    assert "tests.conftest" in build_graph(linked_test)

    for changed in ("suites/fixtures.py", "tests/conftest.py", "pkg/m.py"):
        assert _every_surface(linked_test, changed) == {
            "text": ["tests.test_local"],
            "quiet": ["tests/test_local.py"],
            "json": ["tests.test_local"],
            "mcp": ["tests.test_local"],
        }
    text = _cli("affected", str(linked_test), str(linked_test / "suites" / "fixtures.py"))
    assert "tests/conftest.py changed and applies to every test file" in text


def test_a_real_test_file_behind_a_package_link_is_still_a_test(linked_test: Path):
    """`pkg/sub/__init__.py` links to `test_impl.py` beside it, and pytest collects that file.

    The package is kept, as before, and the test file is not folded into it.
    """
    _write(linked_test, "pkg/sub/test_impl.py", "import pkg.m\n")
    _link(linked_test, "pkg/sub/__init__.py", "test_impl.py")
    assert {"pkg.sub", "pkg.sub.test_impl"} <= set(build_graph(linked_test))

    assert _quiet_paths(linked_test, str(linked_test / "pkg" / "m.py")) == ["pkg/sub/test_impl.py"]


@pytest.mark.parametrize(
    ("real", "link"),
    [
        ("suites/checks.py", "tests/test_x.py"),
        ("suites/checks.py", "a_tests/test_x.py"),
        ("suites/test_checks.py", "a_tests/test_x.py"),
    ],
)
def test_a_file_with_a_test_link_is_not_a_copy_of_itself(linked_test: Path, real: str, link: str):
    """`work` is written in two files, the `real` one and `pkg/t.py`.

    The link is the first of them under another name, not a third copy, and the
    file is reported as the module that sits at it, whichever name sorts first
    and whether or not the file is itself named as a test.
    """
    body = "def work(items, k):\n    out = []\n    for i in items:\n"
    body += "        out.append(i * k if i > k else i + k)\n    return out\n"
    _write(linked_test, real, body)
    _write(linked_test, "pkg/t.py", body)
    _link(linked_test, link, f"../{real}")
    assert link.removesuffix(".py").replace("/", ".") in build_graph(linked_test)

    out = _cli("duplicates", str(linked_test), "--min-nodes", "5", "--format", "json")

    (group,) = json.loads(out)["duplicates"]
    at_real = real.removesuffix(".py").replace("/", ".")
    assert [member["module"] for member in group["members"]] == ["pkg.t", at_real]


def test_a_module_with_no_parse_result_has_nothing_to_compare(linked_test: Path):
    """A file the scan could not read is in the module list and not in the results."""
    modules = discover_modules(linked_test)
    assert modules

    assert compute_duplicates(modules, {}, min_size=1) == []


def test_co_change_names_the_file_and_not_the_test_links_to_it(linked_test: Path):
    """`suites/checks.py` changed with `pkg/n.py`; the links to it are the same file.

    Source-only coupling would otherwise list a test module for each link.
    """
    _write(linked_test, "pkg/n.py", "W = 1\n")
    for link in ("tests/test_x.py", "tests/y_test.py", "other/conftest.py"):
        _link(linked_test, link, "../suites/checks.py")
    graph = build_graph(linked_test)
    assert {"tests.test_x", "tests.y_test", "other.conftest"} <= set(graph)
    checks = linked_test / "suites" / "checks.py"
    cochange = _changed_together(graph, checks, linked_test / "pkg" / "n.py")

    pairs = compute_coupling(graph, cochange, min_support=3, min_confidence=0.5)

    assert [(p.module_a, p.module_b) for p in pairs] == [("pkg.n", "suites.checks")]


@pytest.fixture
def three_names(linked_test: Path) -> Path:
    """`core/impl.py` is also the `__init__` of `pkg.sub` and a test file, both by links.

    The package is the module kept (the real file is its alias), and the test
    link is a module too, so no module sits at the file itself.
    """
    body = "def work(items, k):\n    out = []\n    for i in items:\n"
    body += "        out.append(i * k if i > k else i + k)\n    return out\n"
    _write(linked_test, "core/impl.py", body)
    _write(linked_test, "pkg/t.py", body)
    _write(linked_test, "pkg/n.py", "W = 1\n")
    _link(linked_test, "pkg/sub/__init__.py", "../../core/impl.py")
    _link(linked_test, "a_tests/test_impl.py", "../core/impl.py")
    graph = build_graph(linked_test)
    assert {"pkg.sub", "a_tests.test_impl"} <= set(graph)
    assert "core.impl" not in graph
    return linked_test


def test_co_change_names_the_package_link_before_the_test_link(three_names: Path):
    graph = build_graph(three_names)
    cochange = _changed_together(
        graph, three_names / "core" / "impl.py", three_names / "pkg" / "n.py"
    )

    pairs = compute_coupling(graph, cochange, min_support=3, min_confidence=0.5)

    assert [(p.module_a, p.module_b) for p in pairs] == [("pkg.n", "pkg.sub")]


def test_duplicates_names_the_package_link_before_the_test_link(three_names: Path):
    out = _cli("duplicates", str(three_names), "--min-nodes", "5", "--format", "json")

    (group,) = json.loads(out)["duplicates"]
    assert [member["module"] for member in group["members"]] == ["pkg.sub", "pkg.t"]


def test_a_real_test_file_names_itself_before_a_package_link_to_it(linked_test: Path):
    """Sitting at the file comes before not being named as a test."""
    _write(linked_test, "suites/test_impl.py", "import pkg.m\n")
    _link(linked_test, "pkg/sub/__init__.py", "../../suites/test_impl.py")
    graph = build_graph(linked_test)
    assert {"pkg.sub", "suites.test_impl"} <= set(graph)

    real = str((linked_test / "suites" / "test_impl.py").resolve())
    assert internal_module_paths(graph)[real] == ("suites.test_impl",)


def test_a_package_link_under_a_tests_directory_is_not_a_test_named_link(linked_test: Path):
    """Only the file name ranks a link last; `tests/sub/__init__.py` is a package link."""
    _write(linked_test, "core/impl.py", "import pkg.m\n")
    _link(linked_test, "tests/sub/__init__.py", "../../core/impl.py")
    _link(linked_test, "a_chk/test_impl.py", "../core/impl.py")
    graph = build_graph(linked_test)
    assert "a_chk.test_impl" in graph

    real = str((linked_test / "core" / "impl.py").resolve())
    (named,) = internal_module_paths(graph)[real]
    assert Path(graph.nodes[named]["path"]) == linked_test.resolve() / "tests/sub/__init__.py"


def test_a_module_that_changes_with_two_edited_files_is_a_hint_for_each(linked_test: Path):
    """No links here: `pkg.p` changed with `pkg/t1.py` and with `pkg/t2.py`, two hints."""
    for name in ("t1", "t2", "p"):
        _write(linked_test, f"pkg/{name}.py", "W = 1\n")
    graph = build_graph(linked_test)
    at = {name: str((linked_test / "pkg" / f"{name}.py").resolve()) for name in ("t1", "t2", "p")}
    pairs = {(min(at["p"], at[t]), max(at["p"], at[t])): 3 for t in ("t1", "t2")}
    cochange = CoChangeData(counts=dict.fromkeys(at.values(), 3), pair_support=pairs)

    hints = co_changed_with(graph, cochange, frozenset({"pkg.t1", "pkg.t2"}), min_support=3)

    assert [(hint.module, hint.coupled_to) for hint in hints] == [
        ("pkg.p", "pkg.t1"),
        ("pkg.p", "pkg.t2"),
    ]


def test_an_ordinary_link_to_a_real_test_file_is_its_alias(linked_test: Path):
    """`tests/test_real.py` is a file and `pkg/again.py` links to it: one module, named once."""
    _write(linked_test, "tests/test_real.py", "import pkg.m\n")
    _link(linked_test, "pkg/again.py", "../tests/test_real.py")

    names = [module.qualname for module in discover_modules(linked_test)]

    assert names.count("tests.test_real") == 1
    assert "pkg.again" not in names


@pytest.mark.parametrize("name", ["testing", "latest", "contest", "my_tests"])
def test_a_link_pytest_would_not_collect_is_an_alias(linked_test: Path, name: str):
    _link(linked_test, f"more/{name}.py", "../suites/checks.py")

    assert f"more.{name}" not in build_graph(linked_test)


@pytest.mark.parametrize(
    "name", ["test_a.py", "a_test.py", "conftest.py", "testing.py", "latest.py", "test.py"]
)
def test_the_scan_and_the_path_rules_call_the_same_names_tests(name: str):
    """Two layers hold the rule, so one cannot import the other; they have to agree."""
    from archy.graph_discovery import Module, _pytest_collects
    from archy.path_kinds import is_test_path

    module = Module(qualname="m", path=Path("/p") / name, is_package=False)
    assert _pytest_collects(module) is is_test_path(name)


def test_a_link_only_a_filter_calls_a_test_is_an_alias_known_limit(linked_test: Path):
    """Pinned, not wanted: the scan names modules before any `--filter` exists.

    `checks/case_x.py` links to `suites/checks.py`, and pytest told to collect
    `checks/` would run it. archy folds it into `suites.checks`, which the filter
    does not match, so only the ordinary file `checks/case_real.py` is selected.
    """
    _link(linked_test, "checks/case_x.py", "../suites/checks.py")
    _write(linked_test, "checks/__init__.py")
    _write(linked_test, "checks/case_real.py", "import pkg.m\n")
    assert "checks.case_x" not in build_graph(linked_test)

    selected = _quiet_paths(linked_test, str(linked_test / "pkg" / "m.py"), "--filter", "checks/**")

    assert selected == ["checks/case_real.py"]


# Item 3: `affected --since` and a changed link whose target is outside the project.


def _commit(repo: Path, message: str) -> None:
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", message], check=True)


def _retarget(link: Path, target: str) -> None:
    link.unlink()
    link.symlink_to(target)


def test_since_lists_a_changed_link_whose_target_is_outside_the_project(tmp_path: Path):
    """`pkg/linked.py` is pointed at another outside file, so git lists that one path.

    The scan has `pkg.linked` at the link, `pkg/c.py` imports it and
    `tests/test_c.py` imports `pkg.c`, so that test is selected.
    """
    root = tmp_path / "proj"
    _write(tmp_path, "shared/one.py", "V = 1\n")
    _write(tmp_path, "shared/two.py", "V = 2\n")
    _write(root, "pkg/__init__.py")
    link = _link(root, "pkg/linked.py", "../../shared/one.py")
    _write(root, "pkg/c.py", "from pkg import linked\n")
    _write(root, "tests/test_c.py", "import pkg.c\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _commit(root, "start")
    _retarget(link, "../../shared/two.py")
    assert not link.resolve().is_relative_to(root.resolve())

    assert changed_files_since(root, "HEAD").present == ("pkg/linked.py",)
    assert _quiet_paths(root, "--since", "HEAD") == ["tests/test_c.py"]


def test_since_drops_a_changed_link_that_leads_outside_to_no_file(tmp_path: Path):
    """A link to an outside directory, or to nothing, is no module: it is not listed."""
    root = tmp_path / "proj"
    (tmp_path / "elsewhere").mkdir()
    _write(root, "pkg/__init__.py")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _commit(root, "start")
    _link(root, "pkg/dir.py", "../../elsewhere")
    _link(root, "pkg/gone.py", "../../elsewhere/missing.py")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)

    assert changed_files_since(root, "HEAD").present == ()


def test_since_lists_a_changed_link_inside_the_project_once_by_its_target(tmp_path: Path):
    """As before: a link to a project file is named by the file it now leads to."""
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py")
    _write(root, "pkg/b.py", "V = 1\n")
    _write(root, "pkg/c.py", "V = 2\n")
    link = _link(root, "pkg/alias.py", "b.py")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _commit(root, "start")
    _retarget(link, "c.py")

    assert changed_files_since(root, "HEAD").present == ("pkg/c.py",)


def test_since_does_not_follow_an_edit_outside_the_project_to_its_link_known_limit(tmp_path: Path):
    """Pinned, not wanted: the repository holds `shared/real.py` and the project beside it.

    Only `shared/real.py` is edited. `proj/pkg/linked.py` leads to it and
    `proj/tests/test_c.py` imports that, but the edited path is outside the
    project, so nothing is listed as changed and no test is selected.
    """
    root = tmp_path / "proj"
    real = _write(tmp_path, "shared/real.py", "V = 1\n")
    _write(root, "pkg/__init__.py")
    _link(root, "pkg/linked.py", "../../shared/real.py")
    _write(root, "tests/test_c.py", "from pkg import linked\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, "start")
    real.write_text("V = 2\n")
    assert build_graph(root).has_edge("tests.test_c", "pkg.linked")

    assert changed_files_since(root, "HEAD").present == ()
    assert _quiet_paths(root, "--since", "HEAD") == []


# Item 4: relative imports in a link that sits in another directory.


def test_a_relative_import_through_a_link_is_read_at_the_target_known_limit(tmp_path: Path):
    """Pinned, not wanted: `svc/base.py` links to `common/base.py`, holding `from . import config`.

    Python runs the file as `svc.base` for `import svc.base`, so that import is
    `svc.config`. archy reads the file once, as `common.base`, and records
    `common.config`. A change to `svc/config.py` therefore selects no test,
    though `tests/test_svc.py` depends on it.
    """
    root = tmp_path / "proj"
    for package in ("svc", "common"):
        _write(root, f"{package}/__init__.py")
        _write(root, f"{package}/config.py", f"NAME = {package!r}\n")
    _write(root, "common/base.py", "from . import config\n")
    _link(root, "svc/base.py", "../common/base.py")
    _write(root, "tests/test_svc.py", "import svc.base\n")

    graph = build_graph(root)

    assert "svc.base" not in graph
    assert graph.has_edge("tests.test_svc", "common.base")
    assert graph.has_edge("common.base", "common.config")
    assert not graph.has_edge("common.base", "svc.config")
    assert _quiet_paths(root, str(root / "svc" / "config.py")) == []
    assert _quiet_paths(root, str(root / "common" / "config.py")) == ["tests/test_svc.py"]


# Item 5: a link's dotted name in `simulate` and in a layer pattern.


@pytest.fixture
def aliased(tmp_path: Path) -> Path:
    """`pkg.alias` is another name of `pkg.real`, and `app.user` imports it by that name."""
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py")
    _write(root, "pkg/real.py", "def work():\n    return 1\n")
    _link(root, "pkg/alias.py", "real.py")
    _write(root, "app/__init__.py")
    _write(root, "app/user.py", "from pkg import alias\n")
    _write(root, "app/other.py", "X = 1\n")
    assert build_graph(root).has_edge("app.user", "pkg.real")
    return root


def _simulated(root: Path, edge: str) -> dict:
    return json.loads(_cli("simulate", str(root), "--add", edge, "--format", "json"))["applied"]


def test_simulate_does_not_know_a_links_dotted_name_known_limit(aliased: Path):
    """Pinned, not wanted: the dotted name of a link is reported unresolved.

    The link's path works, because a path is followed to the file.
    """
    by_name = _simulated(aliased, "app.other:pkg.alias")
    by_path = _simulated(aliased, "app/other.py:pkg/alias.py")

    assert by_name["unresolved"] == ["pkg.alias"]
    assert by_name["added_edges"] == []
    assert by_path["added_edges"] == [{"source": "app.other", "target": "pkg.real"}]


def _check(root: Path, pattern: str) -> tuple[int, dict]:
    layers = f'layers:\n  legacy:\n    modules: ["{pattern}"]\n  app:\n    modules: ["app.**"]\n'
    _write(root, "archy.yaml", layers + "forbid:\n  - {from: app, to: legacy}\n")
    result = CliRunner().invoke(main, ["check", str(root), "--format", "json"])
    return result.exit_code, json.loads(result.stdout)


def test_a_layer_pattern_naming_a_link_matches_nothing_known_limit(aliased: Path):
    """Pinned, not wanted: `app.user` imports the file by its link name, and no rule fires.

    The layer is reported empty, which is how a reader can tell. Naming the
    module the link leads to catches the import.
    """
    by_link, by_module = _check(aliased, "pkg.alias"), _check(aliased, "pkg.real")

    assert (by_link[0], by_link[1]["violations"]) == (0, [])
    assert by_link[1]["coverage"]["empty_layers"] == ["legacy"]
    assert by_module[0] == 1
    assert [(v["source"], v["target"]) for v in by_module[1]["violations"]] == [
        ("app.user", "pkg.real")
    ]
