"""Where a project directory holds a root package, read from the filesystem (#1278).

Scanned module names depend on `roots:`, `exclude:` and where PATH sits, so a guard
built on them skipped the very package it was meant to compare. Directories do not.

archy:owns        held_dirs, same_package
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


def held_dirs(project_dir: Path, root: str) -> list[Path]:
    """The directories that are package `root` in `project_dir`, or around it."""
    parts = tuple(root.split("."))
    around = [
        directory
        for directory in (project_dir, *project_dir.parents)
        if directory.parts[-len(parts) :] == parts and (directory / "__init__.py").is_file()
    ]
    below = [
        directory
        for directory in _directories(project_dir)
        if directory.parts[-len(parts) :] == parts
        and _is_the_projects(directory, project_dir, parts)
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


def _directories(top: Path) -> Iterator[Path]:
    """Every directory under `top` that could hold the project's code."""
    for current, names, _ in os.walk(top):
        names[:] = [
            name
            for name in names
            if name not in DEFAULT_IGNORED_DIRS
            and not name.startswith(".")
            and not Path(current, name, "pyvenv.cfg").exists()
        ]
        yield from (Path(current, name) for name in names)


def _is_the_projects(directory: Path, project_dir: Path, parts: tuple[str, ...]) -> bool:
    above = directory.relative_to(project_dir).parts[: -len(parts)]
    return _SAMPLE_DIRS.isdisjoint(above) and any(directory.rglob("*.py"))
