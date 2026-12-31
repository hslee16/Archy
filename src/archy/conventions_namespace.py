"""What each name means at a module's top level, in source order (#758).

Only module scope binds here: an import inside a function says nothing about
what a class statement at the top sees. Where two branches bind one name, the
first (the `if` body, the `try` body) is tried first and the others kept as
alternates, except under `if TYPE_CHECKING`, where the `else` is the one that
runs.

What cannot be proven is bound to None, never guessed (#1027): a `del`, a
`for` or `with` target, tuple assignment, a `match` capture, and arms of a
`version_info` test or `match` cases that disagree.

archy:owns        Namespace, module_namespace
archy:mirrored-by _base_name -> archy.conventions_census, archy.conventions_classes,
                  archy.conventions_shadows, _dotted -> archy.conventions_census,
                  archy.conventions_families, archy.conventions_gates
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Iterator
from functools import singledispatch

from pydantic import BaseModel, Field

# `(module, level, package) -> dotted base`, "" when it walks past the root.
RelativeResolver = Callable[[str | None, int, str], str]


def _dotted(node: ast.expr) -> str:
    """Render a dotted name, keeping only the suffix after a non-name root."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _base_name(base: ast.expr) -> str:
    """The dotted name of the class a base expression derives from.

    `Repository` for `Repository[User]`, and for `Repository[K, V][str]`: a
    parameterised generic is still that class (#1859). Every reader of
    `cls.bases` goes through here.
    """
    while isinstance(base, ast.Subscript):
        base = base.value
    return _dotted(base)


class Namespace(BaseModel):
    """Local name to the dotted thing it means; None when that cannot be followed."""

    names: dict[str, str | None] = Field(default_factory=dict)
    # Other things a branch could make the name mean, tried when the first
    # leads nowhere (a C extension with a Python fallback).
    alternates: dict[str, list[str]] = Field(default_factory=dict)
    # What a name meant before a `class` statement took it over.
    replaced: dict[str, str | None] = Field(default_factory=dict)
    # Modules taken `*` from, in order.
    stars: list[str] = Field(default_factory=list)
    # How many stars had been taken when a name was last bound: any later star
    # that provides the name rebinds it.
    bound_at: dict[str, int] = Field(default_factory=dict)
    # What the base names of each class run at module level (class bodies
    # included) meant then, keyed `(class name, line)`. A later rebinding does not count.
    views: dict[tuple[str, int], Namespace] = Field(default_factory=dict)


class _Scope(BaseModel):
    """Where a statement binds: the module, and whether an earlier branch has priority."""

    module: str
    package: str
    relative: RelativeResolver
    space: Namespace
    # Inside `if` or `try`, so an earlier binding may still be the one that runs.
    conditional: bool = False
    fill_only: bool = False
    # Inside arms no priority can choose between: disagreement means unknown.
    exclusive: bool = False

    def forget(self, name: str) -> None:
        self.space.names[name] = None
        self.space.bound_at[name] = len(self.space.stars)
        self.space.alternates.pop(name, None)

    def unfollow(self, name: str) -> None:
        """Rebound to something not followed. In an `except` or `else` the
        earlier branch keeps priority, as it does over a plain assignment."""
        if self.fill_only:
            self.bind(name, None)
        else:
            self.forget(name)

    def bind(self, name: str, target: str | None) -> None:
        names = self.space.names
        bound = name in names
        disagrees = bound and names[name] != target
        if self.exclusive and disagrees:
            self.forget(name)
        elif bound and self.conditional:
            self._bind_branch(name, target)
        else:
            names[name] = target
            self.space.bound_at[name] = len(self.space.stars)
            self.space.alternates.pop(name, None)

    def _bind_branch(self, name: str, target: str | None) -> None:
        """A second branch's meaning: one stays first, the other is kept to try."""
        names = self.space.names
        kept, other = (names[name], target) if self.fill_only else (target, names[name])
        names[name] = kept
        if kept == target:
            self.space.bound_at[name] = len(self.space.stars)
        if other is not None and other != kept:
            self.space.alternates.setdefault(name, []).append(other)

    def branch(self, *, fill_only: bool) -> _Scope:
        update = {"conditional": True, "fill_only": self.fill_only or fill_only}
        return self.model_copy(update=update)

    def undecidable(self) -> _Scope:
        return self.model_copy(update={"exclusive": True})


def module_namespace(
    body: list[ast.stmt], module: str, *, is_package: bool, relative: RelativeResolver
) -> Namespace:
    parent = module.rsplit(".", 1)[0] if "." in module else ""
    package = module if is_package else parent
    scope = _Scope(module=module, package=package, relative=relative, space=Namespace())
    _bind_all(body, scope)
    return scope.space


def _bind_all(statements: Iterable[ast.stmt], scope: _Scope) -> None:
    for statement in statements:
        _bind(statement, scope)


@singledispatch
def _bind(node: ast.AST, scope: _Scope) -> None:
    """Statements that bind nothing a base could name."""


@_bind.register(ast.ClassDef)
def _bind_class(node: ast.ClassDef, scope: _Scope) -> None:
    for cls in _run_by(node):
        scope.space.views[(cls.name, cls.lineno)] = _view(cls, scope.space)
    if node.name in scope.space.names:
        scope.space.replaced.setdefault(node.name, scope.space.names[node.name])
    scope.bind(node.name, f"{scope.module}.{node.name}")


def _run_by(node: ast.ClassDef) -> Iterator[ast.ClassDef]:
    """`node` and the classes in its body, all run by this one statement (a
    function body runs later). A nested `class Error(Error)` is left out: it is
    resolved with itself excluded."""
    yield node
    pending: list[ast.AST] = list(node.body)
    while pending:
        current = pending.pop()
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(current, ast.ClassDef) and current.name not in _heads(current):
            yield current
        pending.extend(
            child
            for child in ast.iter_child_nodes(current)
            if isinstance(child, ast.stmt | ast.excepthandler | ast.match_case)
        )


def _heads(node: ast.ClassDef) -> set[str]:
    """The names the bases of `node` start with."""
    return {_base_name(base).partition(".")[0] for base in node.bases} - {""}


def _view(node: ast.ClassDef, space: Namespace) -> Namespace:
    """The namespace as the bases of `node` see it: only the names they start with."""
    held = [h for h in _heads(node) if h in space.names]
    return Namespace(
        names={h: space.names[h] for h in held},
        alternates={h: list(space.alternates[h]) for h in held if h in space.alternates},
        bound_at={h: space.bound_at.get(h, 0) for h in held},
        stars=list(space.stars),
    )


@_bind.register(ast.Import)
def _bind_import(node: ast.Import, scope: _Scope) -> None:
    for alias in node.names:
        top = alias.name.split(".")[0]
        scope.bind(alias.asname or top, alias.name if alias.asname else top)


@_bind.register(ast.ImportFrom)
def _bind_import_from(node: ast.ImportFrom, scope: _Scope) -> None:
    base = scope.relative(node.module, node.level, scope.package)
    for alias in node.names:
        if alias.name == "*":
            scope.space.stars.append(base)
        else:
            scope.bind(alias.asname or alias.name, f"{base}.{alias.name}" if base else None)


@_bind.register(ast.Assign)
@_bind.register(ast.AnnAssign)
def _bind_assignment(node: ast.Assign | ast.AnnAssign, scope: _Scope) -> None:
    if node.value is None:
        return
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    target = _aliased(node.value, scope.space)
    _forget_targets((t for t in targets if not isinstance(t, ast.Name)), scope)
    for name in (t.id for t in targets if isinstance(t, ast.Name)):
        # `Setting = Meta("Setting", (Setting,), {})` remakes the class in place.
        own = scope.space.names.get(name) == f"{scope.module}.{name}"
        if not (own and isinstance(node.value, ast.Call)):
            scope.bind(name, target)


def _aliased(value: ast.expr, space: Namespace) -> str | None:
    """`Base = errors.Error` follows; anything else, builtins included, does not."""
    head, _, rest = _dotted(value).partition(".")
    target = space.names.get(head)
    if target is None:
        return None
    return f"{target}.{rest}" if rest else target


def _forget_targets(targets: Iterable[ast.expr], scope: _Scope) -> None:
    """Names that `del` or unpacking leaves meaning something not followed."""
    for target in targets:
        for node in ast.walk(target):
            # `a.b = 1` only loads `a`.
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                scope.unfollow(node.id)


@_bind.register(ast.Delete)
def _bind_delete(node: ast.Delete, scope: _Scope) -> None:
    _forget_targets(node.targets, scope)


@_bind.register(ast.For)
def _bind_for(node: ast.For, scope: _Scope) -> None:
    _forget_targets([node.target], scope)
    _bind_branches(node, scope)


@_bind.register(ast.Match)
def _bind_match(node: ast.Match, scope: _Scope) -> None:
    for case in node.cases:
        for pattern in ast.walk(case.pattern):
            # `case x`, `case [*x]`, `case {**x}`.
            name = getattr(pattern, "name", None) or getattr(pattern, "rest", None)
            if name:
                scope.forget(name)
        _bind_all(case.body, scope.branch(fill_only=False).undecidable())


@_bind.register(ast.If)
@_bind.register(ast.While)
def _bind_branches(node: ast.If, scope: _Scope) -> None:
    # A loop, not recursion: a generated `elif` chain nests as deep as it is long.
    here = scope
    while True:
        first, other = node.body, node.orelse
        if _is_type_checking(node):
            first, other = other, first
        if _is_version_test(node):
            here = here.undecidable()
        _bind_all(first, here.branch(fill_only=False))
        here = here.branch(fill_only=True)
        if len(other) != 1 or not isinstance(other[0], ast.If):
            _bind_all(other, here)
            return
        node = other[0]


def _is_type_checking(node: ast.AST) -> bool:
    test = getattr(node, "test", None)
    return test is not None and _dotted(test).rsplit(".", 1)[-1] == "TYPE_CHECKING"


def _is_version_test(node: ast.AST) -> bool:
    """Which arm runs depends on the interpreter, which is not known here."""
    test = getattr(node, "test", None)
    if test is None:
        return False
    refs = (n for n in ast.walk(test) if isinstance(n, ast.Name | ast.Attribute))
    return any(_dotted(n).rpartition(".")[2] == "version_info" for n in refs)


@_bind.register(ast.With)
def _bind_with(node: ast.With, scope: _Scope) -> None:
    _forget_targets((i.optional_vars for i in node.items if i.optional_vars), scope)
    _bind_all(node.body, scope)


@_bind.register(ast.Try)
def _bind_try(node: ast.Try, scope: _Scope) -> None:
    _bind_all([*node.body, *node.orelse], scope.branch(fill_only=False))
    fallback = scope.branch(fill_only=True)
    for handler in node.handlers:
        _bind_all(handler.body, fallback)
    _bind_all(node.finalbody, scope)
