"""The directories import-linter's engine does not read, which a verdict names (#528).

archy:owns        unscanned_dirs
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from archy.contracts_copies import find_spec


def unscanned_dirs(root_packages: Iterable[str]) -> tuple[str, ...]:
    """Dotted names of directories grimp skips inside each regular root package.

    Mirrors grimp's own rule (`adaptors/modulefinder.py`: "we won't include
    'orphans'"): once inside a regular package, a directory with no
    `__init__.py` is pruned together with everything below it. Reimplemented as
    a filesystem walk because comparing against archy's graph would flag
    tests, examples and `roots:` layouts that import-linter was never asked to
    cover, and standalone `archy contracts` never builds that graph.

    Only a directory whose subtree holds a `.py` file is reported, so a data or
    docs directory stays quiet. A root with no `__init__.py` is a namespace
    package and is left to import-linter. Must run inside `ProjectImports`,
    with the roots served, so the root is located as import-linter locates it.
    """
    found: list[str] = []
    for root in root_packages:
        top = _regular_package_dir(root)
        if top is not None:
            found.extend(_orphan_dirs(top, root))
    return tuple(found)


def _regular_package_dir(root: str) -> Path | None:
    """The directory of `root`'s `__init__.py`; None for anything but a regular package."""
    spec = find_spec(root)
    if spec is None or spec.origin is None:
        return None
    if not spec.submodule_search_locations:
        return None
    return Path(spec.origin).parent


def _orphan_dirs(directory: Path, dotted: str) -> list[str]:
    found: list[str] = []
    for child in sorted(p for p in directory.iterdir() if p.is_dir()):
        if child.name.startswith(".") or child.name == "__pycache__":
            continue
        name = f"{dotted}.{child.name}"
        if (child / "__init__.py").exists():
            found.extend(_orphan_dirs(child, name))
        elif any(child.rglob("*.py")):
            found.append(name)
    return found
