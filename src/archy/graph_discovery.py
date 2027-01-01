"""Finding a project's Python files and naming each one: package roots, qualnames, ignore rules.

archy:owns        ScanWarning, SkippedFileWarning, UnmatchedExcludeWarning,
                  UnparsedFileWarning, UnreadableDirectoryWarning,
                  UnreadableSymlinkWarning, discover_modules, discover_with_unreadable,
                  is_ignored_path, is_unprintable_name, unmatched_excludes,
                  unreadable_directories, validate_extra_roots, warn_unparsed
archy:mirrored-by ScanWarning -> archy.cli_app, archy.graph,
                  UnmatchedExcludeWarning -> archy.graph, archy.health,
                  UnreadableDirectoryWarning -> archy.graph, archy.health,
                  _relative_paths -> archy.graph, archy.graph_assemble,
                  discover_modules -> archy.cli_conventions, archy.cli_install,
                  archy.graph, archy.mcp_runs_core, bench.index_replay,
                  is_ignored_path -> archy.graph, archy.health, archy.simulate_move,
                  archy.watcher, is_unprintable_name -> archy.contracts_sources,
                  archy.health, unmatched_excludes -> archy.cli_check,
                  archy.cli_history, archy.graph, archy.health, archy.mcp_runs_check,
                  unreadable_directories -> archy.graph, archy.health
"""

from __future__ import annotations

import difflib
import errno
import os
import stat
import warnings
from collections.abc import Iterable, Iterator
from fnmatch import fnmatch
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.graph_models import (
    _EXTENSION_SUFFIXES_BY_LENGTH,
    DEFAULT_IGNORED_DIRS,
    HARD_IGNORED_DIRS,
    SOFT_IGNORED_DIRS,
    IfPresent,
    LayerConfigError,
    Module,
    QualnameCollisionError,
    ScanTooLargeError,
)
from archy.graph_ref_scan import current_ref
from archy.source_files import refusal, require_enterable


def validate_extra_roots(
    root: Path,
    extra_roots: Iterable[str],
    *,
    config_path: Path | None = None,
) -> None:
    """Validate configured namespace-package roots before graph discovery."""
    project = root.resolve()
    origin = f" in {config_path}" if config_path is not None else ""

    for entry in extra_roots:
        label = f"`roots` entry {entry!r}{origin}"
        resolved = _resolve_extra_root(entry, project, label)
        if not resolved.is_dir():
            raise LayerConfigError(f"{label} is not a directory: {resolved}")
        if resolved == project:
            raise LayerConfigError(
                f"{label} is the scan root itself; remove it from `roots` "
                "(the scan root is already included)."
            )
        if not resolved.is_relative_to(project):
            raise LayerConfigError(
                f"{label} resolves outside the project directory {project}: {resolved}"
            )


def _resolve_extra_root(entry: str, project: Path, label: str) -> Path:
    """The strictly resolved path of a configured root, or a `LayerConfigError`."""
    candidate = Path(entry)
    if not candidate.is_absolute():
        candidate = project / candidate
    try:
        return candidate.resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        raise LayerConfigError(
            f"{label} does not exist "
            f"(resolved to {candidate.absolute()}); "
            "create the directory or remove this entry."
        ) from None
    except OSError as exc:
        raise LayerConfigError(f"could not resolve {label}: {candidate}: {exc}") from exc
    except ValueError as exc:
        # A NUL in the entry is a `ValueError` from the path call, not an
        # `OSError` (#1873). The label already quotes the entry.
        raise LayerConfigError(f"could not resolve {label}: {exc}") from exc


def discover_modules(
    root: Path,
    *,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    extra_roots: Iterable[str] = (),
    max_modules: int | None = None,
) -> list[Module]:
    """Discover internal modules under `root` (the FS-walk half of `build_graph`).

    Exposed so the persistent index (`archy.index`) can enumerate the module set
    and decide which files to (re)parse without committing to a parse up front.
    """
    modules, _unreadable = discover_with_unreadable(
        root, ignored_dirs=ignored_dirs, extra_roots=extra_roots, max_modules=max_modules
    )
    return modules


def discover_with_unreadable(
    root: Path,
    *,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    extra_roots: Iterable[str] = (),
    max_modules: int | None = None,
) -> tuple[list[Module], tuple[str, ...]]:
    """`discover_modules` plus the unreadable directories it already walked to find (#814).

    A caller that needs both (the graph builders) would otherwise walk the tree a
    second time through `unreadable_directories`, and the answer is the same walk.
    """
    modules, unreadable = _discover(root, frozenset(ignored_dirs), tuple(extra_roots))
    if max_modules is not None and _over_limit(len(modules), max_modules):
        raise ScanTooLargeError(len(modules), root, max_modules)
    return modules, unreadable


def _over_limit(count: int, limit: int) -> bool:
    """True when a positive `limit` is exceeded by `count`; zero or less means no limit."""
    return limit > 0 and count > limit


def _relative_paths(resolved_root: Path, modules: list[Module]) -> dict[str, str]:
    """`{qualname: repo-relative POSIX path}` for every module under `resolved_root` (#522).

    An import edge's `lines` are line numbers in the IMPORTING module's file, so a
    finding looks its source module up here to say which file those lines are in.
    Relative to the scan root, so a src layout yields `src/pkg/b.py` and a
    package's own module is its `__init__.py`. The caller resolves the root,
    because module paths are, and a relative root (`archy check .`) or a symlinked
    checkout would otherwise never match; this reads nothing from disk. A module
    outside the root is left out, and a finding
    for it prints as before.

    Graph-level, not a per-node attribute, for the reason `assemble_graph` gives
    for its `entrypoints` entry (in `archy.graph_assemble`): a node attribute would
    reach every node of `archy graph --format json`. It also keeps `cycles` and
    `layers` free of an import of `archy.graph`, which would deepen every chain
    through them.
    """
    paths: dict[str, str] = {}
    for m in modules:
        try:
            paths[m.qualname] = m.path.relative_to(resolved_root).as_posix()
        except ValueError:
            continue
    return paths


class ScanWarning(UserWarning):
    """Something the scan could not read in full; the CLI prints each as one stderr line."""


# Shared with `archy health`, which walks on its own (#1253).
UNREADABLE_MESSAGE = (
    "cannot read directory {name!r}, so no result covers what is in it; "
    "make it readable or add it to `exclude:`"
)

UNREADABLE_SYMLINK_MESSAGE = "cannot scan symlink {name!r} ({reason}); fix or remove it"


class UnreadableDirectoryWarning(ScanWarning):
    """A directory the scan could not list, so whatever is in it is missing."""


class UnreadableSymlinkWarning(ScanWarning):
    """A symlink the scan could not follow, so the file behind it is missing."""


class SkippedFileWarning(ScanWarning):
    """A file or directory left unread, or out of the scan altogether."""


class UnmatchedExcludeWarning(ScanWarning):
    """An `exclude:` entry that left nothing out (#1577)."""


class UnparsedFileWarning(ScanWarning):
    """Files that did not parse cleanly, so edges from them may be missing (#1187)."""


_UNPARSED_NAMED = 10


UNPRINTABLE_MESSAGE = (
    "did not scan {name!r}: its name holds a line break or other control character, "
    "or reads as a log command, so it cannot be reported safely; rename it"
)


def is_unprintable_name(name: str) -> bool:
    """Whether a file or directory name could forge lines in archy's output.

    Names reach reports and CI logs as they are, and a GitHub Actions runner reads
    a line starting `::`, or holding `##[`, as a command. No import can name such a
    file, so leaving it out loses no edge.
    """
    return (
        any(ord(c) < 32 or 127 <= ord(c) < 160 or c in "\u2028\u2029" for c in name)
        or name.lstrip().startswith("::")
        or "##[" in name
    )


def warn_unparsed(files: tuple[str, ...]) -> None:
    """One warning naming `files`, the first few of a long list; none when it is empty."""
    if not files:
        return
    ref = current_ref()
    where = "" if ref is None else f" at {ref}"
    more = len(files) - _UNPARSED_NAMED
    tail = f", and {more} more" if more > 0 else ""
    warnings.warn(
        f"{len(files)} file(s){where} did not parse cleanly, so edges may be missing: "
        f"{', '.join(files[:_UNPARSED_NAMED])}{tail}",
        UnparsedFileWarning,
        stacklevel=3,
    )


def unreadable_directories(
    root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Directories the scan would read but cannot list or enter, relative to `root` (#1032).

    `rglob` skips them, or their files fail to open, without a word, so a clean
    verdict would otherwise cover a smaller project than the one asked about.
    Directories the scan ignores are not entered, let alone reported.
    """
    return _walk_directories(root, ignored, extra_roots).unreadable


class _Walk(BaseModel):
    model_config = ConfigDict(frozen=True)

    unreadable: tuple[str, ...]
    names: frozenset[str]  # of every directory listed on the way
    unprintable: tuple[str, ...]  # paths left out for their name


def _walk_directories(root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...]) -> _Walk:
    """What the scan's walk could not list or will not name."""
    root = root.resolve()
    unreadable: set[str] = set()
    names: set[str] = set()
    unprintable: list[str] = []

    def refused(folder: str) -> None:
        unreadable.add(Path(folder).relative_to(root).as_posix())

    def failed(error: OSError) -> None:
        # A directory that vanished mid-walk, or a `root` that is a file, is not
        # a directory that was refused.
        if error.filename and not isinstance(error, (FileNotFoundError, NotADirectoryError)):
            refused(error.filename)

    for folder, subfolders, files in os.walk(root, onerror=failed):
        if _hides_entries(folder, subfolders, files):
            refused(folder)
            subfolders.clear()
            continue
        names.update(subfolders)
        unprintable.extend(_unnameable(root, folder, subfolders, files))
        subfolders[:] = [
            name
            for name in subfolders
            if not is_unprintable_name(name)
            and not is_ignored_path(
                Path(folder, name, "_.py"), ignored, root, extra_roots=extra_roots
            )
        ]
    return _Walk(
        unreadable=tuple(sorted(unreadable)),
        names=frozenset(names),
        unprintable=tuple(sorted(unprintable)),
    )


def _unnameable(root: Path, folder: str, subfolders: list[str], files: list[str]) -> Iterator[str]:
    """The entries of `folder` the scan will not name, relative to `root`."""
    for name in (*subfolders, *files):
        if not is_unprintable_name(name):
            continue
        if name.endswith((".py", ".pyi")) or name in subfolders:
            yield Path(folder, name).relative_to(root).as_posix()


def unmatched_excludes(
    root: Path,
    *,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    extra_roots: Iterable[str] = (),
) -> tuple[str, ...]:
    """One sentence per `exclude:` entry no directory is named after (#1577).

    Empty for a ref's checkout, and for a `root` without `archy.yaml`.
    """
    ignored = frozenset(ignored_dirs)
    if not ignored - DEFAULT_IGNORED_DIRS:
        return ()
    names = _walk_directories(root, ignored, tuple(extra_roots)).names
    return _unmatched_messages(root, ignored, names)


def _unmatched_messages(
    root: Path, ignored: frozenset[str], names: frozenset[str]
) -> tuple[str, ...]:
    # An `exclude_if_present:` entry may match nothing; that is what it is for.
    required = (name for name in ignored if not isinstance(name, IfPresent))
    missing = sorted(set(required) - DEFAULT_IGNORED_DIRS - names)
    # Entries are written for the config's directory: a scan of a part of it, or of
    # a ref's checkout, need not hold them all.
    if not missing or current_ref() is not None:
        return ()
    if not (root / "archy.yaml").is_file():
        return ()
    missing = _nowhere_under(root, set(missing))
    # A name that is already excluded is no correction.
    candidates = names - ignored
    return tuple(_unmatched_message(entry, candidates) for entry in missing)


def _nowhere_under(root: Path, entries: set[str]) -> list[str]:
    """The `entries` no directory is called, skipped trees included.

    The scan's walk stops at what it skips, so a name inside `build/` or another
    excluded directory is only seen here. Directories the scan always skips are
    named but not entered. None are claimed when a directory cannot
    be listed: it may hold them.
    """
    refused: list[OSError] = []
    for _folder, subfolders, _files in os.walk(root, onerror=refused.append):
        entries.difference_update(subfolders)
        if not entries:
            break
        # A virtualenv or `node_modules` is most of a tree and nothing to exclude from.
        subfolders[:] = [name for name in subfolders if name not in HARD_IGNORED_DIRS]
    return [] if refused else sorted(entries)


# How alike an entry and a directory name must be for the name to be offered.
# `cache` against `archy` scores exactly 0.6, difflib's default bar, and was answered
# with "Did you mean 'archy'?", the package itself (#1868). A transposition in a
# three-letter name (`scr` for `src`) scores 0.667 and is still offered.
_NEAR_ENOUGH = 0.65


def _unmatched_message(entry: str, names: frozenset[str]) -> str:
    by_lower = {name.lower(): name for name in sorted(names) if not name.startswith(".")}
    near = difflib.get_close_matches(
        entry.rsplit(".", 1)[-1].lower(), by_lower, n=1, cutoff=_NEAR_ENOUGH
    )
    hint = f" Did you mean {by_lower[near[0]]!r}?" if near else ""
    return (
        f"`exclude:` entry {entry!r} matches no directory, so it leaves nothing out; "
        f"entries are directory names.{hint} A directory that is only sometimes there "
        "goes under `exclude_if_present:`."
    )


def _hides_entries(folder: str, subfolders: list[str], files: list[str]) -> bool:
    """Listable but not searchable: the names are there and nothing opens."""
    listed = bool(subfolders or files)
    return listed and not os.access(folder, os.X_OK)


def _discover(
    root: Path,
    ignored: frozenset[str],
    extra_roots: tuple[str, ...],
) -> tuple[list[Module], tuple[str, ...]]:
    """Find Python source files and assign dotted module qualnames.

    Package roots are directories containing __init__.py whose parent
    directory does NOT contain one. The conventional `src/<pkg>/__init__.py`
    layout is supported because `src` itself is not a package.

    Compiled extension modules (``*.so`` / ``*.pyd`` via
    ``importlib.machinery.EXTENSION_SUFFIXES``) and ``*.pyi`` stubs with no
    ``.py`` twin are recorded as internal leaf modules so imports of them
    resolve to the leaf rather than collapsing onto the package (#665).
    """
    require_enterable(root)
    validate_extra_roots(root, extra_roots)
    walk = _walk_directories(root, ignored, extra_roots)
    unreadable = walk.unreadable
    for name in walk.unprintable:
        warnings.warn(UNPRINTABLE_MESSAGE.format(name=name), SkippedFileWarning, stacklevel=2)
    for message in _unmatched_messages(root, ignored, walk.names):
        warnings.warn(message, UnmatchedExcludeWarning, stacklevel=2)
    for name in unreadable:
        warnings.warn(
            UNREADABLE_MESSAGE.format(name=name),
            UnreadableDirectoryWarning,
            stacklevel=2,
        )
    package_roots = _find_package_roots(root, ignored, extra_roots)
    modules, outside = _package_modules(root, ignored, package_roots, extra_roots)

    # Test files no package root names (an init-less `tests/` beside a `src/`
    # layout) get their path from the scan root, as a flat layout already gives
    # them. Only test files: `docs/conf.py`, `noxfile.py` and `examples/` are
    # scripts nothing imports, and naming them would move module counts and
    # scores for a reason that has nothing to do with test selection. Last, so a
    # fallback name that equals a real module is reported by
    # `_raise_on_qualname_collision` below rather than replacing it (#529, #531).
    modules.extend(_fallback_test_modules(outside, root))
    modules = _rename_colliding_outsiders(modules, root.resolve())

    _raise_on_qualname_collision(modules, root)
    modules = _fold_file_links(modules)

    seen = {name for m in modules for name in (m.qualname, *m.aliases)}
    scan = _ScanSpec(root=root, ignored=ignored, extra_roots=extra_roots)
    modules.extend(_leaf_modules(scan, package_roots, seen))

    modules.sort(key=lambda m: m.qualname)
    _warn_skipped(modules, root.resolve())
    return modules, unreadable


def _package_modules(
    root: Path, ignored: frozenset[str], package_roots: list[Path], extra_roots: tuple[str, ...]
) -> tuple[list[Module], list[Path]]:
    """Modules a package root names, and the `.py` files none of them does."""
    modules: list[Module] = []
    outside: list[Path] = []
    for py_file in _iter_python_files(root, ignored, extra_roots):
        qualname = _qualname_for(py_file, package_roots)
        if qualname is None:
            outside.append(py_file)
            continue
        modules.append(
            _module_at(qualname, py_file, root, is_package=py_file.name == "__init__.py")
        )
    return modules, outside


def _fallback_test_modules(outside: list[Path], root: Path) -> list[Module]:
    named = ((py_file, _scan_root_qualname(py_file, root)) for py_file in outside)
    return [
        _module_at(qualname, py_file, root) for py_file, qualname in named if qualname is not None
    ]


def _rename_colliding_outsiders(modules: list[Module], resolved_root: Path) -> list[Module]:
    """Give same-named files outside every package their scan-root-relative names (#1932).

    archy invents these names (`tests.test_core` in each member of a flat-layout
    workspace). A member with a clash has its whole `tests` tree renamed, clashing or
    not, so that the files there still find each other. A name shared with a file inside
    a package is left for the refusal (#531). A tree with no clash keeps its names, so
    they can change when a second member joins the scan.
    """
    by_name: dict[str, set[Path]] = {}
    for m in modules:
        by_name.setdefault(m.qualname, set()).add(m.path)
    invented = {
        name
        for name, paths in by_name.items()
        if len(paths) > 1
        and all(p.is_relative_to(resolved_root) for p in paths)
        and not any(_is_in_a_package(p, resolved_root) for p in paths)
    }
    if not invented:
        return modules
    clashing = {_tests_tree(m.path, resolved_root) for m in modules if m.qualname in invented}
    clashing.discard(())
    renamed = []
    for m in modules:
        tree = _tests_tree(m.path, resolved_root)
        if m.qualname not in invented and (
            tree not in clashing or _is_in_a_package(m.path, resolved_root)
        ):
            renamed.append(m)
            continue
        name = ".".join(m.path.relative_to(resolved_root).with_suffix("").parts)
        renamed.append(m.model_copy(update={"qualname": name}))
    homes = _tests_homes(renamed, resolved_root)
    return [_with_tests_home(m, homes, resolved_root) for m in renamed]


def _tests_homes(modules: list[Module], resolved_root: Path) -> dict[tuple[str, ...], str]:
    """Each folder with a package-less `tests` of its own, and the prefix those files carry.

    That prefix is what `tests.x` written below the folder leaves off, whether the tree
    was renamed or not.
    """
    homes = {}
    for m in modules:
        tree = _tests_tree(m.path, resolved_root)
        parts = m.qualname.split(".")
        if tree and "tests" in parts and not _is_in_a_package(m.path, resolved_root):
            homes[tree[:-1]] = ".".join(parts[: parts.index("tests")])
    return homes


def _with_tests_home(m: Module, homes: dict[tuple[str, ...], str], resolved_root: Path) -> Module:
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


def _is_in_a_package(path: Path, resolved_root: Path) -> bool:
    """Whether an `__init__.py` sits beside the file or above it, up to the scan root."""
    for directory in path.parents:
        if (directory / "__init__.py").is_file():
            return True
        if directory == resolved_root:
            return False
    return False


class _ScanSpec(BaseModel):
    """What a scan walks and skips: the root, ignored names and declared extra roots."""

    model_config = ConfigDict(frozen=True)

    root: Path
    ignored: frozenset[str]
    extra_roots: tuple[str, ...]


def _leaf_modules(scan: _ScanSpec, package_roots: list[Path], seen: set[str]) -> list[Module]:
    """Extension and stub leaves whose qualname no `.py` module already holds."""
    leaves: list[Module] = []
    for leaf_path, stem in _iter_extension_and_stub_leaves(
        scan.root, scan.ignored, scan.extra_roots
    ):
        qualname = _qualname_for_stem(leaf_path, stem, package_roots)
        if qualname is None or qualname in seen:
            continue
        leaf = _module_at(qualname, leaf_path, scan.root)
        leaves.append(leaf)
        seen.add(qualname)
    return leaves


def _fold_file_links(modules: list[Module]) -> list[Module]:
    """One module per file: a symlink to a file already scanned is an alias of it (#1576)."""
    by_file: dict[Path, list[Module]] = {}
    for module in sorted(modules, key=_name_preference):
        by_file.setdefault(module.path.resolve(), []).append(module)
    return [module for group in by_file.values() for module in _fold_group(group)]


def _name_preference(module: Module) -> tuple[bool, bool, str]:
    """A name Python can import, then the file's own over a link's, then the first."""
    unimportable = not module.linked and not module.path.stem.isidentifier()
    return (unimportable, module.linked, module.qualname)


def _fold_group(group: list[Module]) -> list[Module]:
    """The modules one file makes, the others' names held as aliases of the first.

    A package is never an alias: it has submodules and relative imports of its own.
    Nor is a file pytest collects by its own name, so `affected` can select it (#1820).
    """
    kept = [m for m in group if m.is_package] or group[:1]
    kept += [m for m in group if m not in kept and _pytest_collects(m)]
    aliases = tuple(m.qualname for m in group if m not in kept)
    if not aliases:
        return kept
    return [kept[0].model_copy(update={"aliases": aliases}), *kept[1:]]


def _pytest_collects(module: Module) -> bool:
    """Whether the file is named `test_*.py`, `*_test.py` or `conftest.py`, as pytest looks for."""
    name = module.path.name
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def _warn_skipped(modules: list[Module], resolved_root: Path) -> None:
    """Name each source file that is left unread; a compiled extension never is read."""
    for module in modules:
        if module.skipped and module.path.suffix in (".py", ".pyi"):
            name = _display_path(module.path, resolved_root)
            warnings.warn(
                f"did not read {name!r} because {module.skipped}, so its imports are missing",
                SkippedFileWarning,
                stacklevel=3,
            )


def _module_at(qualname: str, path: Path, root: Path, *, is_package: bool = False) -> Module:
    """The module at `path`, marked when it is a link or must not be read."""
    return Module(
        qualname=qualname,
        path=_in_tree(path),
        is_package=is_package,
        linked=_is_link(path),
        skipped=refusal(path, inside=root),
    )


def _is_link(path: Path) -> bool:
    """`Path.is_symlink`, but False where it raises: in a directory that cannot be entered."""
    return os.path.islink(path)


def _in_tree(path: Path) -> Path:
    """`path` with its directory resolved and its own name kept, even for a symlink."""
    return path.parent.resolve() / path.name


def _raise_on_qualname_collision(modules: list[Module], root: Path) -> None:
    """Refuse a module set in which two distinct files share a qualname (#531).

    Runs on the `.py` modules and the init-less test fallback, before the
    extension/stub leaves are added: a compiled `foo.so` beside `foo.py` (a
    mypyc build) is one module with two artefacts, not two modules, and the leaf
    loop already skips it by design.
    """
    by_name: dict[str, list[Path]] = {}
    for m in modules:
        by_name.setdefault(m.qualname, []).append(m.path)
    resolved_root = root.resolve()
    collisions = {
        qualname: [_display_path(p, resolved_root) for p in sorted(set(paths))]
        for qualname, paths in by_name.items()
        if len(set(paths)) >= 2
    }
    if collisions:
        raise QualnameCollisionError(collisions)


def _display_path(path: Path, resolved_root: Path) -> str:
    try:
        return path.relative_to(resolved_root).as_posix()
    except ValueError:
        return path.as_posix()


def _extension_module_stem(filename: str) -> str | None:
    """Return the importable module stem for a compiled-extension filename."""
    for suffix in _EXTENSION_SUFFIXES_BY_LENGTH:
        if filename.endswith(suffix):
            return filename[: -len(suffix)]
    # EXTENSION_SUFFIXES is host-local; bare .pyd covers a Windows-built tree
    # scanned on POSIX (and vice versa for non-host tagged .so via the glob).
    if filename.endswith(".pyd"):
        return filename[:-4]
    return None


def _stub_leaves(
    root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...]
) -> dict[tuple[Path, str], Path]:
    chosen: dict[tuple[Path, str], Path] = {}
    for path in sorted(_pruned_rglob(root, "*.pyi", ignored, extra_roots)):
        if is_ignored_path(path, ignored, root, extra_roots=extra_roots):
            continue
        if path.with_suffix(".py").is_file():
            continue
        stem = path.name[:-4]
        # Skip __init__.pyi: mapping it as a leaf would invent pkg.sub.__init__
        # (unlike _qualname_for, which drops a trailing __init__). Package roots
        # still need an __init__.py, so this edge case is rare but misleading.
        if stem == "__init__":
            continue
        chosen.setdefault((path.parent.resolve(), stem), path)
    return chosen


def _extension_leaves(
    root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...]
) -> dict[tuple[Path, str], Path]:
    chosen: dict[tuple[Path, str], Path] = {}
    # WHY: EXTENSION_SUFFIXES lists only this host's tags, so a Windows .pyd
    # (or non-host .so) would be missed on POSIX without these broad globs.
    for pattern in ("*.so", "*.pyd"):
        for path in sorted(_pruned_rglob(root, pattern, ignored, extra_roots)):
            if is_ignored_path(path, ignored, root, extra_roots=extra_roots):
                continue
            stem = _extension_module_stem(path.name)
            if stem is None:
                continue
            chosen[(path.parent.resolve(), stem)] = path
    return chosen


def _iter_extension_and_stub_leaves(
    root: Path,
    ignored: frozenset[str],
    extra_roots: tuple[str, ...],
) -> list[tuple[Path, str]]:
    """Paths that define an internal leaf with no ``.py`` twin.

    Extension binaries win over a sibling ``.pyi`` for the same stem so the
    module is recorded once. A ``.pyi`` whose ``.py`` twin exists is skipped
    here; discovery of the ``.py`` already owns that qualname.
    """
    chosen = _stub_leaves(root, ignored, extra_roots)
    chosen.update(_extension_leaves(root, ignored, extra_roots))
    return sorted(
        ((path, stem) for (_parent, stem), path in chosen.items()),
        key=lambda item: (item[0].as_posix(), item[1]),
    )


def _qualname_under_roots(
    path: Path,
    leaf_parts: list[str],
    package_roots: list[Path],
) -> str | None:
    """Owners-first dotted name for ``path`` with precomputed leaf parts.

    A root that contains the file names it. Without this, a repo-root
    package (benchmarks/, examples/) that sorts before src/mypkg captures
    src/mypkg/a.py as `src.mypkg.a`, and its `mypkg.*` imports go external
    (#516). Files under no root (init-less tests/, top-level scripts) still
    fall back to the first root whose parent holds them.
    """
    abs_path = _in_tree(path)
    pkg_root = _naming_root(abs_path, package_roots)
    if pkg_root is None:
        return None
    # leaf_parts already carries the module stem (or is empty for
    # __init__.py → package), so a bare `".".join` is enough.
    # `settings.local.py` is no submodule of `settings`, and a name with that dot
    # would take `from app.settings import local` (#1940). No import can spell `%`.
    # A leading dot stays, as readers tell a hidden file by it.
    leaves = [leaf[:1] + leaf[1:].replace(".", "%") for leaf in leaf_parts]
    parts = [*abs_path.parent.relative_to(pkg_root.parent).parts, *leaves]
    return ".".join(parts) if parts else pkg_root.name


def _naming_root(abs_path: Path, package_roots: list[Path]) -> Path | None:
    """The first root containing the file, else the first whose parent does.

    Matched against the file's own ancestors: asking each root in turn whether
    it holds the file builds paths for every file and root pair, which
    dominated discovery on a tree with many packages (#814).
    """
    above = set(abs_path.parents)
    # A path can be a root itself: `rglob("*.py")` also yields a package
    # directory named `x.py`.
    holding = above | {abs_path}
    owner = next((r for r in package_roots if r in holding), None)
    if owner is not None:
        return owner
    return next((r for r in package_roots if r.parent in above), None)


def _scan_root_qualname(py_file: Path, root: Path) -> str | None:
    """Dotted name of a test file relative to the scan root, or None if it is not one.

    Also None when any path part is not a valid identifier (`my-tests/test_a.py`),
    because such a name could never be imported and would only add noise.
    """
    try:
        rel = _in_tree(py_file).relative_to(root.resolve())
    except ValueError:
        return None
    parts = rel.with_suffix("").parts
    if not _is_conventional_test_file(rel) or not all(part.isidentifier() for part in parts):
        return None
    return ".".join(parts)


def _is_conventional_test_file(rel: Path) -> bool:
    """`test_*.py`, `*_test.py`, or anything under a `tests/` directory.

    The same default `archy affected` uses to decide what is a test
    (`affected._AUTO_TEST_GLOBS` / `_AUTO_TEST_DIR`); `affected` imports this
    module, so the rule is restated here and a test pins that the two agree.
    A `--filter` glob can call other files tests, but the graph has to decide
    what to scan before any filter exists.
    """
    return rel.name.startswith("test_") or rel.name.endswith("_test.py") or "tests" in rel.parts


def _qualname_for_stem(
    path: Path,
    stem: str,
    package_roots: list[Path],
) -> str | None:
    """Dotted qualname for an extension/stub leaf using an explicit module stem."""
    return _qualname_under_roots(path, [stem], package_roots)


def _is_extension_or_stub_leaf(path: Path) -> bool:
    """True when ``path`` is a discovered binary/stub leaf (empty parse)."""
    name = path.name
    if name.endswith(".pyi"):
        return True
    return _extension_module_stem(name) is not None


def _package_dirs(root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...]) -> set[Path]:
    return {
        path.parent.resolve()
        for path in _pruned_rglob(root, "__init__.py", ignored, extra_roots)
        if not is_ignored_path(path, ignored, root, extra_roots=extra_roots)
    }


def _declared_roots(root: Path, extra_roots: tuple[str, ...]) -> set[Path]:
    candidates = ((root / r).resolve() for r in extra_roots)
    return {candidate for candidate in candidates if candidate.is_dir()}


def _find_package_roots(
    root: Path,
    ignored: frozenset[str],
    extra_roots: tuple[str, ...],
) -> list[Path]:
    """Return absolute paths to top-level package directories under root."""
    package_dirs = _package_dirs(root, ignored, extra_roots)

    # User-declared namespace package roots: treat the directory as a package
    # even without __init__.py, so descendants get qualnames rooted there.
    # Adding it to package_dirs also demotes any already-discovered child
    # packages (their parent is now a package_dir, so they stop being roots),
    # which is exactly the nesting we want.
    package_dirs.update(_declared_roots(root, extra_roots))

    roots = [pkg for pkg in package_dirs if pkg.parent.resolve() not in package_dirs]
    roots.sort()
    return roots


def _pruned_rglob(
    root: Path, pattern: str, ignored: frozenset[str], extra_roots: tuple[str, ...]
) -> list[Path]:
    """`root.rglob(pattern)` that does not descend into directories the scan always refuses (#1199).

    `rglob` walks an excluded directory to the bottom and the caller then drops
    each file one `resolve()` at a time, which cost 13 s on a checkout holding
    50,000 excluded files. Only a directory that bars EVERY path below it is cut,
    by the same per-part rule `is_ignored_path` applies, so callers keep their own
    `is_ignored_path` filter and an answer that differs from `rglob`'s plus that
    filter cannot come from here, apart from unprintable names, which are always left
    out. A hidden directory is kept when a declared root
    lies in it, and a soft-skipped one when it is a package (#518, #743).

    Like `rglob`, this does not follow a symlinked directory, and it also yields a
    directory whose name matches `pattern` (a package called `x.py`).
    """
    walk = _IgnoreWalk(
        user_ignored=ignored - DEFAULT_IGNORED_DIRS, path=root, root=root, extra_roots=extra_roots
    )
    declared = _declared_roots(root, extra_roots)
    found: list[Path] = []
    for folder, subfolders, files in os.walk(root):
        # Matched before cutting: `rglob` yields a cut directory's own name too.
        found.extend(
            Path(folder, name)
            for name in (*subfolders, *files)
            if fnmatch(name, pattern) and not is_unprintable_name(name)
        )
        subfolders[:] = [
            name
            for name in subfolders
            if not is_unprintable_name(name) and not _bars_every_path(walk, folder, name, declared)
        ]
    return found


def _bars_every_path(walk: _IgnoreWalk, folder: str, name: str, declared: set[Path]) -> bool:
    """True when no path below the directory `name` in `folder` can be scanned."""
    if name in HARD_IGNORED_DIRS or name in walk.user_ignored:
        return True
    directory = Path(folder, name)
    if name in SOFT_IGNORED_DIRS and _holds_no_package(directory):
        return True
    if name.startswith("."):
        try:
            resolved = directory.resolve()
        except (OSError, RuntimeError):
            # An unreadable or looping hidden directory cannot hold a declared root.
            return True
        return not any(root.is_relative_to(resolved) for root in declared)
    return False


def _iter_python_files(
    root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...] = ()
) -> Iterable[Path]:
    for path in sorted(_pruned_rglob(root, "*.py", ignored, extra_roots)):
        if _is_directory(path):
            continue
        if _is_unreadable_symlink(path, root):
            continue
        if is_ignored_path(path, ignored, root, extra_roots=extra_roots):
            continue
        yield path


def _is_unreadable_symlink(path: Path, root: Path) -> bool:
    """Warn and return True when `path` is a symlink whose target cannot be resolved."""
    # `Path.is_symlink` raises inside a directory that cannot be searched.
    if not _is_link(path):
        return False
    try:
        path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        warnings.warn(
            UNREADABLE_SYMLINK_MESSAGE.format(name=_display_path(path, root.resolve()), reason=exc),
            UnreadableSymlinkWarning,
            stacklevel=2,
        )
        return True
    return False


def _is_directory(path: Path) -> bool:
    """True for a directory called like a module (`x.py/`), which `rglob` also yields (#1444).

    A path that cannot be probed is not one: it stays, and the parse step skips it if it
    cannot be read (an unreadable parent directory is reported by the walk).
    """
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except OSError:
        return False


def _rel_in_scan(path: Path, resolved_root: Path) -> Path | None:
    return path.relative_to(resolved_root) if path.is_relative_to(resolved_root) else None


def is_ignored_path(
    path: Path, ignored: frozenset[str], root: Path, *, extra_roots: tuple[str, ...] = ()
) -> bool:
    """Return True when the scan must not read ``path``.

    A hard-skipped name is refused at any depth. A soft-skipped name is refused
    only when the directory holding it is not a package, so a first-party
    package that happens to be called ``build`` / ``dist`` / ``venv`` /
    ``site-packages`` is scanned (#518) while build output, which carries no
    ``__init__.py`` at its top level, stays out. A name the caller excludes
    itself is refused unconditionally.

    Hidden directories (``.claude/worktrees/``, ``.nox``) are skipped by default
    so an agent's second checkout cannot collide with this one's modules (#743).
    Explicit ``extra_roots`` admit their hidden ancestors, but not hidden
    descendants or siblings. Hard and user exclusions still take precedence.

    Ancestors of ``root`` itself must not count: a project that merely lives
    under a directory named ``build`` / ``dist`` / ``venv`` would otherwise
    scan as empty when given an absolute path (#517).
    """
    resolved_root = root.resolve()
    try:
        resolved_path = path.resolve()
    except (OSError, RuntimeError):
        # The walk warns about an unreadable symlink before asking; any other
        # caller gets the safe answer.
        return True
    rel = _rel_in_scan(resolved_path, resolved_root)
    if rel is None:
        # A symlink to a file outside the root is judged by where it sits (#1575).
        rel = _rel_in_scan(_in_tree(path), resolved_root)
    current: Path | None = None if rel is None else resolved_root
    if rel is None:
        # Path is outside the scan root (watcher unit tests pass synthetic
        # absolutes). Fall back to the full path so in-path ignored names like
        # ``.venv`` still filter; no directory can be probed from it.
        rel = path
    walk = _IgnoreWalk(
        user_ignored=ignored - DEFAULT_IGNORED_DIRS,
        path=resolved_path,
        root=resolved_root,
        extra_roots=extra_roots,
    )
    for part in rel.parts[:-1]:
        current = None if current is None else current / part
        if walk.refuses(part, current):
            return True
    return False


class _IgnoreWalk(BaseModel):
    """The fixed inputs of one `is_ignored_path` call, so each path part is judged alone."""

    model_config = ConfigDict(frozen=True)

    user_ignored: frozenset[str]
    path: Path
    root: Path
    extra_roots: tuple[str, ...]

    def refuses(self, part: str, current: Path | None) -> bool:
        """True when the ancestor directory `part` (at `current`, if probeable) bars the path."""
        if part in HARD_IGNORED_DIRS or part in self.user_ignored:
            return True
        if self._hidden_and_undeclared(part, current):
            return True
        return part in SOFT_IGNORED_DIRS and _holds_no_package(current)

    def _hidden_and_undeclared(self, part: str, current: Path | None) -> bool:
        if current is None or not part.startswith("."):
            return False
        return not _leads_to_declared_root(current, self.path, self.root, self.extra_roots)


def _leads_to_declared_root(
    hidden: Path, path: Path, root: Path, extra_roots: tuple[str, ...]
) -> bool:
    """True when a declared root is ``hidden`` or below it, and holds ``path``."""
    return any(
        declared.is_relative_to(hidden) and path.is_relative_to(declared)
        for declared in _declared_roots(root, extra_roots)
    )


def _holds_no_package(directory: Path | None) -> bool:
    """True when `directory` is unknown (no probe possible) or has no `__init__.py`.

    A directory that refuses the probe may hold one, so it is not skipped: the
    walk then reports it as unreadable (#1032). `os.stat` rather than
    `is_file`, which raises there up to Python 3.13 and answers False after.
    """
    if directory is None:
        return True
    try:
        mode = os.stat(directory / "__init__.py").st_mode
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError as error:
        # A looping link is no package; anything else may be one we cannot see.
        return error.errno == errno.ELOOP
    return not stat.S_ISREG(mode)


def _qualname_for(py_file: Path, package_roots: list[Path]) -> str | None:
    """Dotted qualname for a ``.py`` file; delegates to ``_qualname_under_roots``."""
    leaf: list[str] = [] if py_file.name == "__init__.py" else [py_file.stem]
    return _qualname_under_roots(py_file, leaf, package_roots)
