"""The checks on contract sources that run before grimp imports or opens anything.

grimp locates each root by importing and opens the files itself, so both refusals
have to be made ahead of it. `archy.contracts` calls these and owns the exception
a refusal becomes.

archy:owns        reject_submodule_root, unread_source
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from importlib.machinery import PathFinder
from pathlib import Path

from archy.contracts_copies import find_spec, import_locations
from archy.graph_discovery import is_unprintable_name
from archy.source_files import refusal


def reject_submodule_root(root: str) -> None:
    """Refuse `pkg.sub` when `pkg` holds code.

    Looking such a name up imports `pkg`, which runs it, and grimp refuses the
    name afterwards anyway. Each parent is located without being imported, in
    whatever form it takes (source, bytecode, extension, plain module).
    """
    parts = root.split(".")
    if len(parts) == 1:
        return
    spec = find_spec(parts[0])
    for depth in range(1, len(parts)):
        if spec is None:
            return
        if spec.has_location or spec.submodule_search_locations is None:
            from grimp.exceptions import NotATopLevelModule

            # The class grimp itself raises, so the refusal reads as it always has.
            raise NotATopLevelModule()
        # The leaf name alone: a dotted one needs the parent in `sys.modules`.
        spec = PathFinder.find_spec(parts[depth], list(spec.submodule_search_locations))


def unread_source(project_dir: Path, roots: Iterable[str]) -> str | None:
    """The refusal for a source that would hang a run, or whose name could forge output.

    grimp opens the files itself and offers no way to skip one, hence a refusal. A
    link to an ordinary file outside the project is left alone, because projects
    share packages that way. Runs inside `ProjectImports`, with the roots served,
    so a package in `lib/` or anywhere else is checked where it is found.
    """
    for path in _candidate_sources(project_dir, roots):
        reason = _unread_reason(path)
        if reason is not None:
            # A name that could forge a line is shown escaped.
            shown = repr(str(path)) if is_unprintable_name(path.name) else path
            return f"contracts not run: {shown}: {reason}"
    return None


def _candidate_sources(project_dir: Path, roots: Iterable[str]) -> Iterator[Path]:
    """Every path grimp may open for `roots`, one package walked at a time."""
    for root in roots:
        parts = root.split(".")
        packages = dict.fromkeys(
            (
                project_dir.joinpath(*parts),
                project_dir.joinpath("src", *parts),
                *map(Path, import_locations(root)),
            )
        )
        for package in packages:
            # A tuple, so the whole package is walked before its first file is judged.
            yield from (package.with_name(f"{package.name}.py"), *_python_files(package))


def _unread_reason(path: Path) -> str | None:
    if is_unprintable_name(path.name):
        return "its name holds a line break or reads as a log command; rename it"
    return None if path.is_dir() else refusal(path)


def _python_files(package: Path) -> Iterator[Path]:
    """Every `.py` file and every directory under `package`, linked ones included."""
    seen: set[str] = set()
    for folder, subfolders, files in os.walk(package, followlinks=True):
        real = str(Path(folder).resolve())
        if real in seen:
            subfolders.clear()
            continue
        seen.add(real)
        yield from (Path(folder, name) for name in files if name.endswith(".py"))
        yield from (Path(folder, name) for name in subfolders)
