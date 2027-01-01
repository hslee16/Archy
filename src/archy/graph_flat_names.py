"""Names for same-named files outside every package, as a flat-layout workspace has (#1932).

A file outside every package is named beside the package next to it, so each member
of such a workspace has its own `tests.conftest`. Only names that clash are changed.

archy:owns        rename_colliding_outsiders
"""

from __future__ import annotations

from pathlib import Path

from archy.graph_models import Module


def rename_colliding_outsiders(modules: list[Module], resolved_root: Path) -> list[Module]:
    """Give same-named files outside every package their scan-root-relative names.

    A member with a clash has its whole `tests` tree renamed, clashing or not, so that
    the files there still find each other. A name shared with a file inside a package is
    left for the refusal (#531). A tree with no clash keeps its names, so they can change
    when a second member joins the scan.
    """
    invented = _invented_collisions(modules, resolved_root)
    if not invented:
        return modules
    clashing = {_tests_tree(m.path, resolved_root) for m in modules if m.qualname in invented}
    clashing.discard(())
    renamed = [_renamed(m, invented, clashing, resolved_root) for m in modules]
    homes = _tests_homes(renamed, resolved_root)
    return [_with_tests_homes(m, homes, resolved_root) for m in renamed]


def _invented_collisions(modules: list[Module], resolved_root: Path) -> set[str]:
    """The names shared only by files outside every package."""
    by_name: dict[str, set[Path]] = {}
    for m in modules:
        by_name.setdefault(m.qualname, set()).add(m.path)
    return {
        name
        for name, paths in by_name.items()
        if len(paths) > 1 and all(_is_outside_packages(p, resolved_root) for p in paths)
    }


def _renamed(
    m: Module, invented: set[str], clashing: set[tuple[str, ...]], resolved_root: Path
) -> Module:
    if m.qualname not in invented and not _follows_its_tree(m, clashing, resolved_root):
        return m
    name = ".".join(m.path.relative_to(resolved_root).with_suffix("").parts)
    return m.model_copy(update={"qualname": name})


def _follows_its_tree(m: Module, clashing: set[tuple[str, ...]], resolved_root: Path) -> bool:
    """Whether `m` is renamed for its tree's sake, its own name clashing with nothing."""
    in_clashing_tree = _tests_tree(m.path, resolved_root) in clashing
    return in_clashing_tree and _is_outside_packages(m.path, resolved_root)


def _tests_homes(modules: list[Module], resolved_root: Path) -> dict[tuple[str, ...], str]:
    """Each folder with a package-less `tests` of its own, and the prefix those files carry.

    That prefix is what `tests.x` written below the folder leaves off, whether the tree
    was renamed or not.
    """
    found = (_tests_home(m, resolved_root) for m in modules)
    return dict(home for home in found if home is not None)


def _tests_home(m: Module, resolved_root: Path) -> tuple[tuple[str, ...], str] | None:
    """The (folder, name prefix) that `m` shows to have a package-less `tests`, if it does."""
    tree = _tests_tree(m.path, resolved_root)
    parts = m.qualname.split(".")
    if not tree or "tests" not in parts:
        return None
    if not _is_outside_packages(m.path, resolved_root):
        return None
    return tree[:-1], ".".join(parts[: parts.index("tests")])


def _with_tests_homes(m: Module, homes: dict[tuple[str, ...], str], resolved_root: Path) -> Module:
    """`m` marked with the members it sits under, wherever in them, nearest first.

    A `conftest.py` or `test_*.py` at a member's top writes `tests.x` too, and so does
    a folder inside a member that has a `tests` of its own.
    """
    if not m.path.is_relative_to(resolved_root):
        return m
    folders = m.path.relative_to(resolved_root).parts[:-1]
    above = tuple(
        homes[folders[:end]] for end in range(len(folders), 0, -1) if folders[:end] in homes
    )
    return m.model_copy(update={"tests_homes": above}) if above else m


def _tests_tree(path: Path, resolved_root: Path) -> tuple[str, ...]:
    """The folders down to the first `tests` one that holds the file, if any does."""
    if not path.is_relative_to(resolved_root):
        return ()
    folders = path.relative_to(resolved_root).parts[:-1]
    return folders[: folders.index("tests") + 1] if "tests" in folders else ()


def _is_outside_packages(path: Path, resolved_root: Path) -> bool:
    """Under the scan root, with no `__init__.py` beside the file or above it up to there."""
    if not path.is_relative_to(resolved_root):
        return False
    for directory in path.parents:
        if (directory / "__init__.py").is_file():
            return False
        if directory == resolved_root:
            break
    return True
