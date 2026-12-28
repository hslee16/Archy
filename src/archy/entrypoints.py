"""Derive a project's entrypoints: the modules written to be run directly.

A `required:` rule whose `source` is `@entrypoints` binds every module this
derives, so a script added outside every glob the author thought to write is
governed the moment it lands (#387 item 3). An explicit glob cannot do that:
it covers only the entrypoints someone already knew about.

Three signals, each a fact Python itself acts on rather than a naming guess:

- a top-level `if __name__ == "__main__":` guard (`python path/to/file.py`,
  `python -m pkg.mod`);
- a `__main__.py` module (`python -m pkg`);
- a console or GUI script target in a `pyproject.toml` (`[project.scripts]`,
  `[project.gui-scripts]`, `[tool.poetry.scripts]`), which the installer turns
  into an executable that imports that module.

Each derived module carries the reason it was derived, so a violation can say
why the rule applied to a module the author never named.

archy:owns        Pyproject, declared_targets, derive_entrypoints, read_pyprojects,
                  repo_root
archy:mirrored-by repo_root -> archy.contracts, archy.layers_config,
                  archy.mcp_runs_core, archy.mcp_tools_common
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import cast

import tomli
from pydantic import BaseModel, ConfigDict

from archy.source_files import read_source_text

MAIN_GUARD = 'top-level `if __name__ == "__main__":` guard'
MAIN_MODULE = "`__main__.py` module"


class Pyproject(BaseModel):
    """One `pyproject.toml` as it was read: its text, or why there is none."""

    model_config = ConfigDict(frozen=True)

    path: Path
    text: str | None = None
    error: str = ""


def derive_entrypoints(
    root: Path,
    guarded: Iterable[str],
    modules: Mapping[str, Path],
    pyprojects: Iterable[Pyproject] | None = None,
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Return `(entrypoints, errors)`.

    `entrypoints` maps each internal module qualname to the reason it is an
    entrypoint; when several signals apply, the first in the module docstring's
    order wins. `guarded` names the modules whose parse found a main guard, and
    `modules` maps every internal qualname to its file. `pyprojects` is what
    `read_pyprojects` found; given it, this reads nothing from disk.

    Script targets are read from every `pyproject.toml` between a module's
    directory and the repository root, not only the scan root's: `archy check
    src` must see the scripts the project root declares, and a monorepo's
    sub-projects each carry their own.

    A target that matches no scanned module is skipped, not reported. It is
    usually legitimate: an `exclude:`d directory, a script that re-exports a
    third-party tool (`alembic.config:main`), or a test fixture's own
    pyproject. Refusing the verdict there left the rule with no way to pass.

    `errors` is non-empty when a `pyproject.toml` that is read cannot be parsed
    as TOML. That is reported rather than swallowed, because dropping its
    script targets would let a rule pass over exactly the modules they name.
    """
    found = {qualname: MAIN_GUARD for qualname in sorted(guarded) if qualname in modules}
    for qualname in sorted(modules):
        if qualname == "__main__" or qualname.endswith(".__main__"):
            found.setdefault(qualname, MAIN_MODULE)

    if pyprojects is None:
        pyprojects = read_pyprojects(root, modules.values())
    errors = _add_script_targets(found, pyprojects, modules)
    return dict(sorted(found.items())), errors


def _add_script_targets(
    found: dict[str, str], pyprojects: Iterable[Pyproject], modules: Mapping[str, Path]
) -> tuple[str, ...]:
    """Add the modules `pyprojects` name as scripts to `found`; return the errors."""
    top_level = {qualname.split(".", 1)[0] for qualname in modules}
    declared = [(pyproject.path, *_script_targets(pyproject)) for pyproject in pyprojects]
    for path, targets, _ in declared:
        for name, target in targets:
            module = _resolve_target(target, modules, top_level)
            if module is not None:
                found.setdefault(module, f"console script `{name}` in {path.name}")
    return tuple(error for _, _, error in declared if error)


def declared_targets(
    modules: Mapping[str, Path], pyprojects: Iterable[Pyproject]
) -> frozenset[str]:
    """The internal modules any `pyproject.toml` names by string: scripts and entry points.

    Wider than `derive_entrypoints`, which leaves plugin entry points out and reports
    one reason per module. A move has to edit every one of these.
    """
    top_level = {qualname.split(".", 1)[0] for qualname in modules}
    targets = (target for pyproject in pyprojects for target in _all_targets(pyproject))
    resolved = (_resolve_target(target, modules, top_level) for target in targets)
    return frozenset(module for module in resolved if module is not None)


def _all_targets(pyproject: Pyproject) -> list[str]:
    scripts, error = _script_targets(pyproject)
    if error or pyproject.text is None:
        return []
    data = tomli.loads(pyproject.text)
    groups = [
        _table(_table(data.get("project")).get("entry-points")),
        _table(_table(_table(data.get("tool")).get("poetry")).get("plugins")),
    ]
    plugins = [
        t for group in groups for table in group.values() for t in _table_targets(_table(table))
    ]
    return [target for _, target in (*scripts, *plugins)]


def read_pyprojects(root: Path, paths: Iterable[Path]) -> tuple[Pyproject, ...]:
    """Everything `derive_entrypoints` needs from disk for the modules at `paths`."""
    # One path per directory is all the walk upward needs, and it resolves each.
    per_directory = {path.parent: path for path in paths}.values()
    return tuple(_read_pyproject(p) for p in _pyprojects(root, per_directory))


def _read_pyproject(path: Path) -> Pyproject:
    try:
        return Pyproject(path=path, text=read_source_text(path))
    except (OSError, UnicodeDecodeError) as exc:
        return Pyproject(path=path, error=str(exc))


# Directories that mark a repository root. `.git` alone missed Mercurial,
# Jujutsu, Subversion and Sapling checkouts, where the walk then climbed to `/`.
_REPO_MARKERS = (".git", ".hg", ".jj", ".svn", ".sl")


def _pyprojects(root: Path, paths: Iterable[Path]) -> list[Path]:
    """Every `pyproject.toml` from each module's directory up to the repo root.

    The repo root is the nearest directory at or above the scan root holding a
    VCS marker. With none (an exported tree, a Docker build context without
    `.git`), the scan root itself is the ceiling: climbing to `/` would let a
    stray `pyproject.toml` in a parent directory bind or break this project.
    """
    scan_root = root.resolve()
    ceiling = repo_root(scan_root) or scan_root
    seen: set[Path] = set()
    for path in paths:
        current = path.resolve().parent
        while current not in seen and current.is_relative_to(ceiling):
            seen.add(current)
            current = current.parent
    return sorted(d / "pyproject.toml" for d in seen if (d / "pyproject.toml").is_file())


def repo_root(start: Path) -> Path | None:
    """The nearest directory at or above `start` holding a VCS marker, else None."""
    resolved = start.resolve()
    return next((d for d in (resolved, *resolved.parents) if _is_repo_root(d)), None)


def _is_repo_root(directory: Path) -> bool:
    return any((directory / marker).exists() for marker in _REPO_MARKERS)


def _resolve_target(target: str, modules: Mapping[str, Path], top_level: set[str]) -> str | None:
    """The internal qualname a dotted script target refers to, if any.

    An exact match first. Failing that, and only when the target's first
    segment is NOT one of this project's own top-level names, drop leading
    segments while at least two remain: under a namespace package (no
    `__init__.py` in `acme/`) the installer imports `acme.tool.cli` where archy
    names the same file `tool.cli`. If `acme` IS a scanned package, the target
    is simply stale, and stripping it would blame an unrelated `tool.cli`. Two
    segments is the floor so a bare `cli` never captures `other.cli`.
    """
    if target in modules:
        return target
    parts = target.split(".")
    if parts[0] in top_level:
        return None
    for start in range(1, len(parts) - 1):
        candidate = ".".join(parts[start:])
        if candidate in modules:
            return candidate
    return None


def _unreadable(path: Path, why: object) -> str:
    return f"{path} could not be read, so its script targets are missing: {why}"


def _script_targets(pyproject: Pyproject) -> tuple[list[tuple[str, str]], str | None]:
    """`(script name, target module)` pairs declared in `pyproject`, or an error."""
    if pyproject.text is None:
        return [], _unreadable(pyproject.path, pyproject.error)
    try:
        data = tomli.loads(pyproject.text)
    except (ValueError, RecursionError) as exc:
        return [], _unreadable(pyproject.path, exc)
    targets: list[tuple[str, str]] = []
    for table in _script_tables(data):
        targets.extend(_table_targets(_table(table)))
    return sorted(targets), None


def _table_targets(table: Mapping[str, object]) -> Iterator[tuple[str, str]]:
    """`(script name, target module)` for each entry of one script table."""
    for name, spec in table.items():
        reference = _script_reference(spec)
        # `pkg.mod:func`, optionally `pkg.mod:obj.attr [extra]`.
        module = reference.split(":", 1)[0].strip() if reference else ""
        if module:
            yield str(name), module


def _script_tables(data: Mapping[str, object]) -> list[object]:
    """The tables of a parsed `pyproject.toml` that declare scripts."""
    project = _table(data.get("project"))
    poetry = _table(_table(data.get("tool")).get("poetry"))
    return [project.get("scripts"), project.get("gui-scripts"), poetry.get("scripts")]


def _table(value: object) -> Mapping[str, object]:
    """`value` if it is a TOML table, else an empty one."""
    # The isinstance narrows `object` to `Mapping[Never, Never]`, on which
    # `.get` cannot be called; TOML tables always have string keys.
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def _script_reference(spec: object) -> str | None:
    """The `module:callable` reference a script entry names, if it names one.

    Poetry's table form (`{reference = "pkg.cli:main", type = "console",
    extras = [...]}`) is a console script like the string form; only
    `type = "file"` names a file rather than a module.
    """
    if isinstance(spec, str):
        return spec
    if not isinstance(spec, Mapping):
        return None
    table = _table(spec)
    if table.get("type", "console") == "console":
        reference = table.get("reference")
        if isinstance(reference, str):
            return reference
    return None
