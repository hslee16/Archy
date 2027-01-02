"""Reading a project's modules into the facts every census works from.

archy:owns        censused_modules
archy:mirrored-by _ModuleFacts -> archy.conventions, archy.conventions_census,
                  archy.conventions_docs, archy.conventions_families,
                  _assign_targets -> archy.conventions_census,
                  archy.conventions_families
"""

from __future__ import annotations

import ast
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path

from archy.conventions_exports import Exports, read_exports
from archy.conventions_gates import _function_exits
from archy.conventions_models import Gate, UnparsedModule
from archy.conventions_shadows import Shadows, local_shadows
from archy.graph_models import Module
from archy.graph_parse import unread_parse
from archy.graph_reexports import _build_reexports
from archy.graph_resolve import (
    _in_tests_home,
    _initless_sibling,
    _seen_by,
    _src_layout_base,
    resolve_from_import,
    resolve_relative_import,
)
from archy.parse_models import ParseResult
from archy.parser import parse_file
from archy.source_files import RefusedFileError, parse_python, read_source


class _ModuleFacts:
    """Everything one parsed module contributes to the conventions report."""

    def __init__(self, qualname: str) -> None:
        self.qualname = qualname
        # Definitions bound at module scope, including control-flow blocks.
        self.classes: list[ast.ClassDef] = []
        self.functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        # Inheritance families, model styles, helper surfaces and exit gates
        # also need nested definitions.
        self.all_classes: list[ast.ClassDef] = []
        self.all_functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        # Module-level assignments only, not `ast.walk`: a registry is a
        # top-level declaration, and a same-shaped call inside a function
        # body is a local variable that means nothing about house style.
        self.body_assignments: list[ast.Assign | ast.AnnAssign] = []
        # None means the module declares no `__all__` at all, which is a
        # different fact from declaring an empty one.
        self.exports: frozenset[str] | None = None
        # False when `__all__` is built in a way not read statically (#755).
        self.exports_complete = True
        # `__all__` as written, without the redundant-alias convention: what
        # `import *` actually obeys.
        self.declared: Exports | None = None
        # The MODULES this one imports, dotted and absolute, with relative form
        # resolved. Deliberately separate from `import_froms` below, which
        # holds SYMBOLS whose meaning is not decided here:
        # "does `risk` import `hotspots`" is a question about modules, and
        # answering it from symbols alone would miss both `import pkg.mod` and
        # every relative import in the project.
        self.imported_modules: set[str] = set()
        # One entry per `from X import ...`: the resolved base, the (name,
        # local-name) pairs, and whether the import was relative. The names stay
        # unresolved: whether a name is a submodule, a re-export or a symbol
        # depends on the project's module set; see `_resolved_imports`.
        self.import_froms: list[tuple[str, tuple[tuple[str, str], ...], bool]] = []
        # The module's top-level statements, for what a name means at that scope.
        self.body: list[ast.stmt] = []
        # Whether this module is a package's `__init__.py`. Only those can
        # re-export, so only those contribute to the re-export map.
        self.is_package = False
        # Read from inside the functions, whose bodies are dropped afterwards.
        self.exits: list[Gate] = []
        self.shadows: Shadows = {}

    def whole_exports(self) -> frozenset[str] | None:
        """`__all__` only when it was read in full, so absence from it means something."""
        return self.exports if self.exports_complete else None


def _collect(tree: ast.Module, qualname: str, *, is_package: bool = False) -> _ModuleFacts:
    facts = _ModuleFacts(qualname)
    facts.is_package = is_package
    facts.body = tree.body
    _collect_definitions(tree, facts)
    _collect_imports(tree, facts, qualname, is_package)
    _collect_assignments(tree, facts)
    declared = facts.declared = read_exports(tree)
    if declared is not None:
        facts.exports = declared.names
        facts.exports_complete = declared.complete
    else:
        reexports = _redundant_alias_reexports(tree)
        if reexports:
            facts.exports = frozenset(reexports)
    _read_function_bodies(facts)
    return facts


def _read_function_bodies(facts: _ModuleFacts) -> None:
    """Take what the censuses need from inside functions, then drop the bodies.

    They are most of each tree, and keeping every module's alive made
    `conventions` peak at over 1 GB on a large project (#1986). Nothing after
    this may read the body of a function.
    """
    facts.exits = [
        site for fn in facts.all_functions for site in _function_exits(facts.qualname, fn)
    ]
    # Nothing local shadows at module scope.
    top = set(facts.classes)
    nested = (cls for cls in facts.all_classes if cls not in top)
    facts.shadows = local_shadows(facts.body, nested)
    for fn in facts.all_functions:
        fn.body = []


def _collect_definitions(tree: ast.Module, facts: _ModuleFacts) -> None:
    _collect_all_definitions(tree, facts)
    _collect_module_definitions(tree, facts)


def _collect_all_definitions(tree: ast.Module, facts: _ModuleFacts) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            facts.all_classes.append(node)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            facts.all_functions.append(node)


def _collect_module_definitions(tree: ast.Module, facts: _ModuleFacts) -> None:
    # Control-flow blocks (including match cases) do not introduce a scope.
    # Stop at definitions so methods and local definitions cannot become
    # module names, while keeping the full tree in the all_* lists.
    pending: deque[ast.AST] = deque([tree])
    while pending:
        node = pending.popleft()
        if isinstance(node, ast.ClassDef):
            facts.classes.append(node)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            facts.functions.append(node)
        else:
            pending.extend(ast.iter_child_nodes(node))


def _collect_imports(
    tree: ast.Module, facts: _ModuleFacts, qualname: str, is_package: bool
) -> None:
    # The package a relative import is relative to. For a package's own
    # `__init__.py` that is the qualname itself, because Python sets
    # `__package__ == __name__` there; stripping a level as if it were a plain
    # submodule resolves `from . import x` one level too shallow, and the bogus
    # name is then filtered out as unknown -- a silent false negative in the
    # aggregating `__init__.py` that is the commonest place to see one.
    pkg = qualname if is_package else (qualname.rsplit(".", 1)[0] if "." in qualname else "")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                facts.imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            _collect_import_from(node, facts, pkg)


def _collect_import_from(node: ast.ImportFrom, facts: _ModuleFacts, pkg: str) -> None:
    base = _resolve_relative(node.module, node.level, pkg)
    if base:
        # `from X import a, b` is statically ambiguous: the names may be
        # submodules or symbols in X's namespace. Which one cannot be
        # decided here, because it depends on what the project defines,
        # so the statement is recorded whole and resolved by
        # `_resolved_imports` once the module set is known. `node.module`
        # is carried because `from . import sibling` imports the sibling
        # and must never fall back to the containing package.
        facts.import_froms.append(
            (
                base,
                tuple((a.name, a.asname or a.name) for a in node.names if a.name != "*"),
                bool(node.level),
            )
        )


def _assign_targets(node: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    """The target nodes of an assignment: each of `a = b = ...`, or the annotated one."""
    return list(node.targets) if isinstance(node, ast.Assign) else [node.target]


def _assigned_names(node: ast.Assign | ast.AnnAssign) -> list[str]:
    """The plain names a module-level assignment binds."""
    return [t.id for t in _assign_targets(node) if isinstance(t, ast.Name)]


def _collect_assignments(tree: ast.Module, facts: _ModuleFacts) -> None:
    for node in tree.body:
        if not isinstance(node, ast.Assign | ast.AnnAssign):
            continue
        facts.body_assignments.append(node)


def _redundant_alias_reexports(tree: ast.Module) -> set[str]:
    """Names a module re-exports with the redundant-alias form, absent `__all__`.

    `click` publishes its API with `from .x import Y as Y` and no `__all__` at
    all -- the PEP 484 explicit re-export form, which type checkers treat as
    public. Reading only `__all__` would report that such a package exports
    nothing, so a missing member would never surface. Only the redundant-alias
    form counts: a plain `from .x import Y` is an implementation import, not a
    promise.
    """
    return {
        alias.asname
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname and alias.asname == alias.name
    }


def _resolve_relative(module: str | None, level: int, pkg: str) -> str:
    """`graph.resolve_relative_import` in this module's vocabulary.

    The decision is not duplicated here; only the empty-string convention this
    file's callers expect, where the graph uses None for an import that walks
    past the project root.
    """
    return resolve_relative_import(module, level, pkg) or ""


# --------------------------------------------------------------------------
# Which modules the house style actually lives in.
#
# A census over every file a project ships answers a different question
# from the one an agent is asking. Test modules carry their own strong and
# deliberately throwaway conventions -- ``test_*`` functions, ``Foo`` and
# ``MyModel`` fixtures -- and there are usually more of them than of the
# thing being described, so they win every count they are entered in.
# Measured across four projects, the top mirrored "surface" was a test
# fixture in four cases out of four.
#
# Vendored copies are worse than noisy, because they are plausible. They
# duplicate the parent package's module names by construction, so the
# duplicate outranks the original on volume and the census names the dead
# copy as home.
_TEST_PARTS = frozenset({"tests", "test", "testing", "_test", "_tests"})


def _is_nonsource_module(qualname: str) -> bool:
    """Modules under a dot-directory: tooling that ships in the repo but is not
    the library. `pydantic` keeps a GitHub Action in `.github/actions/`, whose
    classes were outranking `pydantic`'s own on a `BaseModel` census."""
    return qualname.startswith(".") or any(part.startswith(".") for part in qualname.split("."))


def _is_test_module(qualname: str) -> bool:
    parts = qualname.split(".")
    if _TEST_PARTS & set(parts):
        return True
    # A directory name is not always a Python identifier: `mypyc/test-data/`
    # holds typeshed fixtures that redefine `RuntimeError` and `LookupError`,
    # and they were being reported as this project's own kind families.
    if any(part.startswith(("test-", "test_", "tests-", "_test")) for part in parts[:-1]):
        return True
    leaf = parts[-1]
    return leaf.startswith("test_") or leaf.endswith("_test") or leaf == "conftest"


def _shadow_roots(
    qualnames: Iterable[str], *, min_modules: int = 5, ratio: float = 0.5
) -> frozenset[str]:
    """Subpackages that re-implement their own parent, found by overlap.

    Derived rather than pattern-matched on purpose. Hardcoding ``v1`` would
    catch ``pydantic`` and nothing else, and would be wrong for a project
    whose ``v1`` is the live one. A subtree that restates half its parent's
    module names under a second prefix is a copy whatever it is called.
    """
    names = list(qualnames)
    by_prefix = _inner_names_by_prefix(names)
    shadows = set()
    for prefix, inner in by_prefix.items():
        if len(inner) < min_modules:
            continue
        overlap = len(inner & _names_outside_prefix(prefix, names))
        if overlap / len(inner) >= ratio:
            shadows.add(prefix)
    return frozenset(shadows)


def _inner_names_by_prefix(names: list[str]) -> dict[str, set[str]]:
    """`{pkg.sub: {names below it, with that prefix stripped}}` for names 3+ deep."""
    by_prefix: dict[str, set[str]] = defaultdict(set)
    for q in names:
        parts = q.split(".")
        if len(parts) >= 3:
            by_prefix[".".join(parts[:2])].add(".".join(parts[2:]))
    return by_prefix


def _names_outside_prefix(prefix: str, names: list[str]) -> set[str]:
    """Names under the same top-level package as `prefix` but not under `prefix`."""
    root = prefix.split(".")[0]
    return {
        q[len(root) + 1 :]
        for q in names
        if not q.startswith(prefix + ".") and q.startswith(root + ".")
    }


class _LazyParses(Mapping[str, ParseResult]):
    """The graph's parse of a module, made when first asked for."""

    def __init__(self, modules: list[Module]) -> None:
        self._paths = {m.qualname: m.path for m in modules}
        self._parsed: dict[str, ParseResult] = {
            m.qualname: unread for m in modules if (unread := unread_parse(m)) and m.skipped
        }

    def __getitem__(self, qualname: str) -> ParseResult:
        if qualname not in self._parsed:
            self._parsed[qualname] = parse_file(self._paths[qualname])
        return self._parsed[qualname]

    def __iter__(self) -> Iterator[str]:
        return iter(self._paths)

    def __len__(self) -> int:
        return len(self._paths)


def _reexport_maps(modules: list[Module], known: frozenset[str]) -> dict[str, dict[str, str]]:
    """For each package, the module each name its `__init__` re-exports lives in.

    Without this, `from archy.install import run_install` resolves to the package
    `archy.install`, and the module that really defines `run_install`
    (`archy.install.runner`) never appears, a FALSE NEGATIVE on archy's own
    source that `archy impact` gets right.

    The graph's own builder, not a copy of it: a lookup that contradicts the
    dependency graph is worse than no lookup.
    """
    censused = [m for m in modules if m.qualname in known]
    return _build_reexports(censused, _LazyParses(censused), set(known)).targets


def _resolved_imports(
    facts: _ModuleFacts,
    known: frozenset[str],
    reexports: dict[str, dict[str, str]],
    *,
    internal: set[str],
) -> set[str]:
    """The project modules `facts` imports, resolved against what exists.

    Absolute bases are read as an init-less sibling, then given the graph's
    src-layout rewrite, before `graph.resolve_from_import` resolves the names.
    Relative bases are already absolute and must not be rewritten. Sharing
    these decisions avoids the drift this lookup had before (#414, #419,
    #1273, #1930). `internal` is every module, parsed or not, as the graph has
    it: an unparsed `__init__` still makes its directory a package.
    """

    def absolute(written: str, names: Iterable[str] = ()) -> str:
        sibling = _initless_sibling(written, facts.qualname, internal, names=names)
        return _src_layout_base(sibling, known)

    resolved = {absolute(m) for m in facts.imported_modules} & known
    for raw_base, names, is_relative in facts.import_froms:
        base = raw_base if is_relative else absolute(raw_base, [n for n, _ in names])
        seen = {base: _seen_by(facts.qualname, base, known, reexports)}
        resolved |= set(resolve_from_import(base, (n for n, _ in names), known, seen))
    return resolved - {facts.qualname}


def _unparsed_reason(exc: BaseException) -> str:
    """One-line reason naming the exception and, for SyntaxError, its locus."""
    if isinstance(exc, SyntaxError):
        where = f" (line {exc.lineno})" if exc.lineno is not None else ""
        msg = exc.msg or str(exc)
        return f"{type(exc).__name__}: {msg}{where}"
    return f"{type(exc).__name__}: {exc}"


def _try_collect_detailed(
    module: Module,
    *,
    root: Path | None = None,
) -> tuple[_ModuleFacts | None, UnparsedModule | None]:
    """Parse one module, or an UnparsedModule naming why it was skipped.

    Advisory command: an unreadable or half-written file is a fact to report,
    never a reason to fail. `_collect_all` is the one place that calls this, so
    the two surfaces that census a project cannot drift on WHICH failures are
    tolerated -- a narrower except tuple in one of them would turn a
    work-in-progress file into a crash on only one of the two surfaces.
    """
    try:
        # Bytes, not read_text("utf-8"): ast.parse honours the PEP 263 cookie,
        # so a Latin-1 module is parsed instead of being reported as unparsed
        # (#649).
        if module.skipped:
            raise RefusedFileError(module.skipped)
        tree = parse_python(read_source(module.path))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError) as exc:
        rel: str
        if root is not None:
            try:
                # A skipped link is named where it sits, not by its target.
                file = module.path if module.skipped else module.path.resolve()
                rel = str(file.relative_to(root.resolve()))
            except ValueError:
                rel = str(module.path)
        else:
            rel = str(module.path)
        skipped = UnparsedModule(
            module=module.qualname,
            path=rel,
            reason=_unparsed_reason(exc),
            python=sys.version.split()[0],
        )
        return None, skipped
    return _collect(tree, module.qualname, is_package=module.is_package), None


def _classify_module(
    qualname: str,
    shadows: frozenset[str],
    *,
    include_tests: bool,
    tests_option: str = "--include-tests",
) -> tuple[str, str]:
    """Which partition bucket `qualname` falls in, and why, in ONE check order.

    Both the ranked census and the single-module lookup have to answer this,
    and they used to answer it separately. The copies drifted in check order,
    so a test module inside a shadow root was counted as a test by one and
    reported as shadowed by the other: the same module, two different answers
    about why it was set aside. A lookup whose whole purpose is being trusted
    in the negative cannot afford to disagree with the census it sits beside,
    so the order lives here once and neither caller gets its own.
    """
    if _is_nonsource_module(qualname):
        return "nonsource", "set aside: under a dot-directory, not library source"
    if not include_tests and _is_test_module(qualname):
        # `tests_option` is the caller's own spelling: a CLI flag or an MCP argument.
        return "test", f"set aside: a test module -- pass {tests_option} to census it"
    if shadows:
        # _inner_names_by_prefix groups shadows by the first two components.
        root_of = ".".join(qualname.split(".", 2)[:2])
        if root_of in shadows:
            return "shadowed", f"set aside: in {root_of}, which duplicates its parent"
    return "censused", "censused"


def censused_modules(qualnames: Iterable[str], *, include_tests: bool = False) -> frozenset[str]:
    """The subset of `qualnames` the census actually looked at.

    A third caller of `_classify_module`, for the same reason the other two
    share it: a surface that reports on modules the census set aside is
    reporting about a population the census never measured. `--emit-headers`
    got this wrong first time and wrote a derived block into all 143 modules,
    tests included, while the census had looked at 79 of them.
    """
    names = list(qualnames)
    shadows = _shadow_roots(names)
    return frozenset(
        name
        for name in names
        if _classify_module(name, shadows, include_tests=include_tests)[0] == "censused"
    )


def _collect_all(
    modules: Iterable[Module], root: Path
) -> tuple[list[_ModuleFacts], list[UnparsedModule]]:
    """Parse every module; the facts of those that parsed and a record of those that did not.

    One loop for `compute_conventions` and `compute_module_view`, so the two cannot
    drift on how a module that fails to parse is recorded (#874).
    """
    facts: list[_ModuleFacts] = []
    skipped: list[UnparsedModule] = []
    modules = list(modules)
    names = {m.qualname for m in modules}
    for module in modules:
        collected, miss = _try_collect_detailed(module, root=root)
        if collected is None:
            assert miss is not None
            skipped.append(miss)
        else:
            facts.append(_read_own_tests(collected, module.tests_homes, names))
    return facts, skipped


def _read_own_tests(facts: _ModuleFacts, homes: tuple[str, ...], names: set[str]) -> _ModuleFacts:
    """The graph's reading of `tests.x` in a renamed member tree, so the two agree."""
    if not homes:
        return facts
    facts.imported_modules = {_in_tests_home(m, homes, names) for m in facts.imported_modules}
    facts.import_froms = [
        (base if relative else _in_tests_home(base, homes, names), imported, relative)
        for base, imported, relative in facts.import_froms
    ]
    return facts
