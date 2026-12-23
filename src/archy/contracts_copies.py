"""Where a project directory holds a root package, read from the filesystem (#1278).

Scanned module names depend on `roots:`, `exclude:` and where PATH sits, so a guard
built on them skipped the very package it was meant to compare. Directories do not.

archy:owns        held_dirs, is_project_copy, same_package
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from archy.graph_models import DEFAULT_IGNORED_DIRS

# A package of the same name under one of these is a sample of it, not the project's.
_SAMPLE_DIRS = frozenset(
    {"examples", "fixtures", "test", "testdata", "testing", "tests", "vendor", "vendored"}
)
_INSTALL_DIRS = frozenset({"dist-packages", "site-packages"})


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
