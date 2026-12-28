"""Make the analysed project findable to import-linter without running any of it.

archy:owns        ProjectImports
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterable, Sequence
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder
from pathlib import Path
from types import ModuleType

from archy.contracts_options import ALLOW_CUSTOM_TYPES_ENV


class _NeverLoad(Loader):
    """The loader of a module that may be located and never executed."""

    def create_module(self, spec: ModuleSpec) -> ModuleType | None:
        raise ImportError(f"{spec.name} is part of the analysed project, which archy does not run")

    def exec_module(self, module: ModuleType) -> None:
        raise ImportError(f"{module.__name__} is part of the analysed project")


class _LocateOnly(MetaPathFinder):
    """Find the named top-level packages in the project, giving them no usable loader.

    Only the configured roots are served, so a `mmap.py` or `rich/` in the project
    stays invisible to whatever the engine imports while it runs.
    """

    def __init__(self, entries: list[str]) -> None:
        self._entries = entries
        self.names: set[str] = set()
        # What the running process already imported is its own code, not ours to block.
        self.loaded: frozenset[str] = frozenset()

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        top = fullname.partition(".")[0]
        if top not in self.names or top in self.loaded:
            return None
        search = [*self._entries, *sys.path] if path is None else list(path)
        spec = PathFinder.find_spec(fullname, search)
        if spec is None:
            return None
        if spec.has_location:
            if not self._is_project(spec.origin):
                return None
            spec.loader = _NeverLoad()
            return spec
        locations = list(spec.submodule_search_locations or ())
        if not any(map(self._is_project, locations)):
            return None
        # A plain list: the live namespace path is recomputed from `sys.path`,
        # which does not hold the project.
        spec.submodule_search_locations = locations
        return spec

    def _is_project(self, location: str | None) -> bool:
        return location is not None and any(
            Path(location).is_relative_to(entry) for entry in self._entries
        )


class ProjectImports:
    """While active, `project_dir` and `project_dir/src` hold importable packages.

    By default they can only be located. Custom contract types are project code
    that has to run, so opting into them puts both on `sys.path` instead.
    """

    def __init__(self, project_dir: Path) -> None:
        candidates = (project_dir / "src", project_dir)
        self._entries = [str(entry) for entry in candidates if entry.is_dir()]
        self._finder = _LocateOnly(self._entries)
        self._added: list[str] = []
        self._before: frozenset[str] = frozenset()

    def _forget(self) -> None:
        """Unload the namespace packages this run imported.

        They point into this project, and the next one in the same process (the
        MCP server) would be located through them.
        """
        for name in set(sys.modules) - self._before:
            top = name.partition(".")[0]
            if top in self._finder.names and top not in self._finder.loaded:
                del sys.modules[name]

    def serve(self, roots: Iterable[str]) -> None:
        """Make these root packages findable."""
        self._finder.names.update(root.partition(".")[0] for root in roots)

    def __enter__(self) -> ProjectImports:
        if os.environ.get(ALLOW_CUSTOM_TYPES_ENV) == "1":
            self._added = [entry for entry in self._entries if entry not in sys.path]
            sys.path[:0] = self._added
        else:
            self._before = frozenset(sys.modules)
            self._finder.loaded = frozenset(name.partition(".")[0] for name in self._before)
            sys.meta_path.insert(0, self._finder)
        return self

    def __exit__(self, *exc: object) -> None:
        if self._finder in sys.meta_path:
            sys.meta_path.remove(self._finder)
            self._forget()
        for entry in self._added:
            with contextlib.suppress(ValueError):
                sys.path.remove(entry)
        self._added = []
