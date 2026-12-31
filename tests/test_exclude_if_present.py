"""`exclude_if_present:` excludes a directory that may not be there, and says nothing
when it is not (#1868).

Each test of a surface runs on a project that also has `migraitons` in `exclude:`, a
typo for the `migrations` directory beside it. Its warning is the control: a test that
sees it and nothing else has shown the check ran and the optional entries were let
through, not that the check was off.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import _scanned_roots
from archy.graph import UnmatchedExcludeWarning, build_graph, unmatched_excludes
from archy.graph_models import IfPresent, LayerConfigError
from archy.layers_config import load_config
from archy.mcp_runs_check import run_check, run_score
from archy.mcp_runs_core import _manager_cache_key
from archy.ratchet import RulesFingerprint, weakened_rules
from archy.scan_config import graph_kwargs

LAYERS = "layers:\n  app:\n    modules: [pkg.**]\n"
TYPO = "'migraitons' matches no directory"


def _yaml(exclude: tuple[str, ...], if_present: tuple[str, ...]) -> str:
    return f"{LAYERS}exclude: {list(exclude)}\nexclude_if_present: {list(if_present)}\n"


def _project(root: Path, *if_present: str, exclude: tuple[str, ...] = ("migraitons",)) -> Path:
    for name in ("pkg/__init__.py", "pkg/migrations/__init__.py", "pkg/a.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    (root / "archy.yaml").write_text(_yaml(exclude, if_present))
    return root


def _cached(root: Path) -> Path:
    """A `repo_cache/` directory holding a module, as a bench run leaves one."""
    (root / "pkg" / "repo_cache").mkdir()
    (root / "pkg" / "repo_cache" / "__init__.py").write_text("")
    (root / "pkg" / "repo_cache" / "vendored.py").write_text("")
    return root


def _only_the_typo(messages: tuple[str, ...] | list[str]) -> bool:
    return len(messages) == 1 and TYPO in messages[0]


def test_an_absent_entry_is_not_reported(tmp_path: Path):
    root = _project(tmp_path, "repo_cache", "cache")

    assert _only_the_typo(unmatched_excludes(root, **graph_kwargs(root)))


def test_the_same_names_in_exclude_are_reported(tmp_path: Path):
    """What the new list is for: these two are the entries it keeps quiet."""
    root = _project(tmp_path, exclude=("migraitons", "repo_cache", "cache"))

    messages = unmatched_excludes(root, **graph_kwargs(root))

    assert len(messages) == 3
    assert any("'repo_cache' matches no directory" in m for m in messages)


def test_building_the_graph_warns_of_the_typo_alone(tmp_path: Path):
    root = _project(tmp_path, "repo_cache")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        build_graph(root, **graph_kwargs(root))

    unmatched = [str(w.message) for w in caught if w.category is UnmatchedExcludeWarning]
    assert _only_the_typo(unmatched)


def test_a_present_directory_is_left_out_of_the_scan(tmp_path: Path):
    root = _cached(_project(tmp_path, "repo_cache"))

    graph = build_graph(root, **graph_kwargs(root))

    assert "pkg.a" in graph.nodes
    assert not [name for name in graph.nodes if "repo_cache" in name]


def test_without_the_entry_the_directory_is_scanned(tmp_path: Path):
    """The fixture reaches the branch: the module is there to be left out."""
    root = _cached(_project(tmp_path))

    graph = build_graph(root, **graph_kwargs(root))

    assert "pkg.repo_cache.vendored" in graph.nodes


@pytest.mark.parametrize("command", ["check", "score"])
def test_the_cli_json_lists_the_typo_alone(tmp_path: Path, command: str):
    root = _project(tmp_path, "repo_cache")

    result = CliRunner().invoke(main, [command, str(root), "--format", "json"])

    assert _only_the_typo(json.loads(result.stdout)["unmatched_excludes"])
    assert "'repo_cache'" not in result.stderr


def test_the_mcp_payloads_list_the_typo_alone(tmp_path: Path):
    root = _project(tmp_path, "repo_cache")

    check = run_check(root, config_path=None).model_dump()
    score = run_score(
        root, internal_only=False, record=False, strict=False, strict_tolerance=0.0
    ).model_dump()

    assert _only_the_typo(check["unmatched_excludes"])
    assert _only_the_typo(score["unmatched_excludes"])


def test_health_warns_of_the_typo_alone(tmp_path: Path):
    root = _project(tmp_path, "repo_cache")

    result = CliRunner().invoke(main, ["health", str(root)])

    assert TYPO in result.stderr
    assert "'repo_cache'" not in result.stderr


@pytest.mark.parametrize("entry", ["bench/cache", "*_cache", "cache?"])
def test_an_entry_that_is_no_directory_name_is_refused_by_its_own_key(tmp_path: Path, entry: str):
    root = _project(tmp_path, entry)

    with pytest.raises(LayerConfigError, match=r"`exclude_if_present` entry"):
        load_config(root / "archy.yaml")


def test_a_list_is_required(tmp_path: Path):
    (tmp_path / "archy.yaml").write_text(LAYERS + "exclude_if_present: cache\n")

    with pytest.raises(LayerConfigError, match="exclude_if_present"):
        load_config(tmp_path / "archy.yaml")


def test_a_name_in_both_lists_is_refused(tmp_path: Path):
    root = _project(tmp_path, "cache", "gen", exclude=("gen", "other"))

    with pytest.raises(LayerConfigError, match=r"'gen' .* both `exclude` and `exclude_if_present`"):
        load_config(root / "archy.yaml")


def _fingerprint(tmp_path: Path, exclude: tuple[str, ...], if_present: tuple[str, ...]):
    (tmp_path / "archy.yaml").write_text(_yaml(exclude, if_present))
    return RulesFingerprint.of(load_config(tmp_path / "archy.yaml"))


def test_adding_an_entry_is_a_weakened_rule(tmp_path: Path):
    """It drops a directory out of the scan, exactly as an `exclude:` entry does."""
    before = _fingerprint(tmp_path, ("gen",), ())
    after = _fingerprint(tmp_path, ("gen",), ("cache",))

    assert weakened_rules(before, after, since="B") == ("exclude cache added since B",)


def test_moving_an_entry_between_the_lists_weakens_nothing(tmp_path: Path):
    before = _fingerprint(tmp_path, ("gen", "cache"), ())
    after = _fingerprint(tmp_path, ("gen",), ("cache",))

    assert before.exclude == after.exclude == ("cache", "gen")
    assert weakened_rules(before, after, since="B") == ()
    assert weakened_rules(after, before, since="B") == ()


def test_the_package_is_not_offered_for_an_entry_it_merely_resembles(tmp_path: Path):
    """`cache` against a package called `archy` scored 0.6, difflib's default bar."""
    root = _project(tmp_path, exclude=("cache",))
    (root / "pkg").rename(root / "archy")

    (message,) = unmatched_excludes(root, **graph_kwargs(root))

    assert "'cache' matches no directory" in message
    assert "Did you mean" not in message


def test_a_transposed_short_name_is_still_offered(tmp_path: Path):
    """`scr` against `src` scores 0.667: under the old bar's reach, and kept."""
    root = _project(tmp_path, exclude=("scr",))
    (root / "src").mkdir()

    (message,) = unmatched_excludes(root, **graph_kwargs(root))

    assert "Did you mean 'src'?" in message


def test_the_warning_names_the_other_list(tmp_path: Path):
    root = _project(tmp_path)

    (message,) = unmatched_excludes(root, **graph_kwargs(root))

    assert "`exclude_if_present:`" in message


@pytest.mark.parametrize("value", ["", "[]"])
def test_an_empty_list_excludes_nothing(tmp_path: Path, value: str):
    (tmp_path / "archy.yaml").write_text(f"{LAYERS}exclude_if_present: {value}\n")

    assert load_config(tmp_path / "archy.yaml").exclude_if_present == ()


def test_the_contracts_scan_leaves_the_directory_out(tmp_path: Path):
    """`contracts` builds its own scan arguments from the config."""
    root = _project(tmp_path, "vendored_cache")
    (root / "vendored_cache").mkdir()
    (root / "vendored_cache" / "__init__.py").write_text("")
    scanned, _graph = _scanned_roots(root, load_config(root / "archy.yaml"), None)
    (root / "archy.yaml").write_text(_yaml((), ()))
    unexcluded, _graph = _scanned_roots(root, load_config(root / "archy.yaml"), None)

    assert scanned == {"pkg"}
    assert unexcluded == {"pkg", "vendored_cache"}


def test_a_name_moved_between_the_lists_gets_its_own_mcp_manager(tmp_path: Path):
    """An `IfPresent` equals its name, so the key has to carry which names are optional:
    a reused manager would go on warning, or go on not warning, about the absence."""
    required = _manager_cache_key(tmp_path, {"ignored_dirs": frozenset({"ghost"})})
    optional = _manager_cache_key(tmp_path, {"ignored_dirs": frozenset({IfPresent("ghost")})})

    assert required != optional
    assert optional == _manager_cache_key(
        tmp_path, {"ignored_dirs": frozenset({IfPresent("ghost")})}
    )
