"""Whether import-linter would load a root package from another copy than PATH's (#1278).

Scanned module names depend on `roots:`, `exclude:` and where PATH sits, so a guard
built on them skipped the very package it was meant to compare. Directories do not.

archy:owns        find_spec, foreign_location, held_dirs, import_locations,
                  is_project_copy, other_copy_message, same_package
archy:mirrored-by find_spec -> archy.contracts_literal, archy.contracts_sources,
                  archy.contracts_unscanned, import_locations -> archy.contracts,
                  archy.contracts_sources
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path

from archy.graph_models import DEFAULT_IGNORED_DIRS

# A package of the same name under one of these is a sample of it, not the project's.
_SAMPLE_DIRS = frozenset(
    {"examples", "fixtures", "test", "testdata", "testing", "tests", "vendor", "vendored"}
)
_INSTALL_DIRS = frozenset({"dist-packages", "site-packages"})


def foreign_location(root: str, project_dir: Path) -> str | None:
    """Where import-linter would load `root` from, if that is another copy of it."""
    outside = _outside_locations(import_locations(root), project_dir)
    held = held_dirs(project_dir, root) if outside else []
    if not held:
        return None
    return next(
        (at for at in outside if not any(same_package(at, directory) for directory in held)), None
    )


def _outside_locations(locations: tuple[str, ...], project_dir: Path) -> list[str]:
    """The locations of a package that are not the project's own.

    Beside a project copy, a location with no `__init__.py` is build output, not a
    copy: an editable install with compiled files adds one (scikit-build-core).
    """
    outside = [at for at in locations if not is_project_copy(at, project_dir)]
    if len(outside) == len(locations):
        return outside
    return [at for at in outside if _is_package(Path(at))]


def other_copy_message(root: str, location: str, project_dir: Path) -> str:
    return (
        f"import-linter would analyse {root!r} from {location}, which is not the copy "
        f"scanned under {project_dir}, so its verdict would be about other code. Point PATH "
        "at the directory that contains the package, or remove the other copy (an install "
        "or another checkout) from the Python path."
    )


def find_spec(root: str) -> ModuleSpec | None:
    """`find_spec`, with a name it cannot resolve at all read as not found."""
    try:
        return importlib.util.find_spec(root)
    except (ImportError, ValueError):
        return None


def import_locations(root: str) -> tuple[str, ...]:
    """The directories importing `root` would load it from; empty if it cannot."""
    spec = find_spec(root)
    return tuple(spec.submodule_search_locations or ()) if spec is not None else ()


def is_project_copy(location: str, project_dir: Path) -> bool:
    """Whether `location` is under `project_dir` and not installed into a virtualenv there."""
    path = Path(location)
    return any(_is_source_under(candidate, project_dir) for candidate in (path, path.resolve()))


def _is_source_under(path: Path, project_dir: Path) -> bool:
    if not path.is_relative_to(project_dir):
        return False
    below = path.relative_to(project_dir).parts
    # Every directory between PATH and the package, PATH itself left out.
    between = [project_dir.joinpath(*below[:end]) for end in range(1, len(below))]
    return _INSTALL_DIRS.isdisjoint(below) and not any(map(_is_virtualenv, between))


def held_dirs(project_dir: Path, root: str) -> list[Path]:
    """The directories that are top-level package `root` in `project_dir`, or around it.

    A subpackage that merely shares the name (`app/adapters/core`) is not one.
    """
    parts = tuple(root.split("."))
    around = [
        directory
        for directory in (project_dir, *project_dir.parents)
        if directory.parts[-len(parts) :] == parts and _is_package(directory)
    ]
    below = [
        directory
        for directory in _directories(project_dir)
        if directory.parts[-len(parts) :] == parts
        and _is_package(directory)
        and not _is_package(directory.parents[len(parts) - 1])
        and _SAMPLE_DIRS.isdisjoint(directory.relative_to(project_dir).parts[: -len(parts)])
    ]
    return around + below


def same_package(location: str, directory: Path) -> bool:
    """The same directory, or one whose `__init__.py` is a link to the other's."""
    pairs = (
        (Path(location), directory),
        (Path(location, "__init__.py"), directory / "__init__.py"),
    )
    return any(_same_file(one, other) for one, other in pairs)


def _same_file(one: Path, other: Path) -> bool:
    try:
        return one.samefile(other)
    except OSError:
        return False


# `os.path`, not `Path`: these answer False for a directory that cannot be read,
# where `Path.exists` raises on Python 3.12.
def _is_package(directory: Path) -> bool:
    return os.path.isfile(directory / "__init__.py")


def _is_virtualenv(directory: Path) -> bool:
    return os.path.isfile(directory / "pyvenv.cfg")


def _directories(top: Path) -> Iterator[Path]:
    """Every directory under `top` that could hold the project's code."""
    for current, names, _ in os.walk(top):
        names[:] = [
            name
            for name in names
            if name not in DEFAULT_IGNORED_DIRS
            and not name.startswith(".")
            and not _is_virtualenv(Path(current, name))
        ]
        yield from (Path(current, name) for name in names)
