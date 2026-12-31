"""The value-class census: which classes are declared value types, and how many are frozen.

A class counts through any project base it derives from, not only the bases it names
(#1607). Enums and Protocols are not value classes: nothing about them can be frozen.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterable, Iterator

from archy.conventions_classes import ClassIndex, ClassKey
from archy.conventions_collect import _assign_targets, _ModuleFacts
from archy.conventions_models import ModelCensus
from archy.conventions_namespace import _base_name, _dotted
from archy.source_files import parse_expression

# Matched on the last dotted segment, so `pydantic.BaseModel` and a re-exported
# `BaseModel` are the same family.
_VALUE_BASES = frozenset(
    {"BaseModel", "BaseSettings", "NamedTuple", "RootModel", "SQLModel", "TypedDict"}
)
# `Optional[X]` and the rest say something about a field of type X.
_FIELD_WRAPPERS = frozenset({"Annotated", "ClassVar", "Final", "Optional"})


def _last_segment(node: ast.expr) -> str:
    return _dotted(node).rsplit(".", 1)[-1]


def _model_config_value(stmt: ast.stmt) -> ast.expr | None:
    """What a `model_config = ...` statement assigns, else None."""
    if not isinstance(stmt, ast.Assign | ast.AnnAssign):
        return None
    targets = _assign_targets(stmt)
    if not any(isinstance(t, ast.Name) and t.id == "model_config" for t in targets):
        return None
    return stmt.value


def _settings(value: ast.expr) -> Iterator[tuple[str, ast.expr]]:
    """The named settings of `ConfigDict(...)` or of a dict literal."""
    if isinstance(value, ast.Call):
        # A `**spread` has no name to report.
        yield from ((kw.arg, kw.value) for kw in value.keywords if kw.arg is not None)
    elif isinstance(value, ast.Dict):
        for key, item in zip(value.keys, value.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                yield key.value, item


def _config_settings(cls: ast.ClassDef) -> list[tuple[str, ast.expr]]:
    values = (_model_config_value(stmt) for stmt in cls.body)
    return [s for value in values if value is not None for s in _settings(value)]


def _is_true(value: ast.expr) -> bool:
    """The literal `True` only: a name or a truthy constant says nothing certain."""
    return isinstance(value, ast.Constant) and value.value is True


def _dataclass_decorator(cls: ast.ClassDef) -> ast.expr | None:
    for decorator in cls.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if _last_segment(target) == "dataclass":
            return decorator
    return None


def _dataclass_frozen(decorator: ast.expr) -> bool:
    """`frozen=` on the decorator, else in a pydantic dataclass's `config`."""
    keywords = decorator.keywords if isinstance(decorator, ast.Call) else []
    said = [kw.value for kw in keywords if kw.arg == "frozen"]
    configs = (_settings(kw.value) for kw in keywords if kw.arg == "config")
    said = said or [value for config in configs for name, value in config if name == "frozen"]
    return any(map(_is_true, said))


def _own_frozen(cls: ast.ClassDef) -> bool | None:
    """What `cls` itself says about being frozen, None when it says nothing."""
    decorator = _dataclass_decorator(cls)
    if decorator is not None:
        return _dataclass_frozen(decorator)
    # A class keyword overrides `model_config`, as in pydantic.
    said = [kw.value for kw in cls.keywords if kw.arg == "frozen"]
    said = said or [value for name, value in _config_settings(cls) if name == "frozen"]
    return _is_true(said[-1]) if said else None


def _parsed(text: str) -> ast.expr | None:
    try:
        return parse_expression(text)
    except (SyntaxError, ValueError):
        return None


def _unwrapped_once(node: ast.expr) -> ast.expr | None:
    """The type inside a string, a wrapper or `X | None`, else None."""
    match node:
        case ast.Constant(value=str(text)):
            return _parsed(text)
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[inner, *_]) | inner) if (
            _last_segment(head) in _FIELD_WRAPPERS
        ):
            return inner
        case (
            ast.BinOp(left=inner, op=ast.BitOr(), right=ast.Constant(value=None))
            | ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=inner)
        ):
            return inner
    return None


def _field_type(annotation: ast.expr) -> str:
    """The last dotted segment of a field's type, without its parameters."""
    while (inner := _unwrapped_once(annotation)) is not None:
        annotation = inner
    return _last_segment(_unsubscripted(annotation))


def _collection_fields(cls: ast.ClassDef) -> tuple[int, int]:
    """How many annotated fields of `cls` are tuples and how many are lists."""
    types = [_field_type(stmt.annotation) for stmt in cls.body if isinstance(stmt, ast.AnnAssign)]
    tuples = sum(name in ("tuple", "Tuple") for name in types)
    return tuples, sum(name in ("list", "List") for name in types)


def _declared_bases(cls: ast.ClassDef) -> list[str]:
    """The last dotted segment of each base class expression, non-empty only.

    A list, so a base named twice is counted twice by the census. Which class a
    base means is a different question: see `conventions_classes`.

    `Generic[T]` is left out. It says a class takes a parameter, not what kind
    of class it is, and counted it would outrank the bases that do say.
    """
    names = (_base_name(b).rsplit(".", 1)[-1] for b in cls.bases)
    return [name for name in names if name and name != "Generic"]


def _unsubscripted(base: ast.expr) -> ast.expr:
    """`Base` for `Base[int]`: the class is what is derived from."""
    return base.value if isinstance(base, ast.Subscript) else base


class _Lineage:
    """Each class with the project classes it derives from, depth first and the last
    base first, which is the order pydantic lets settings win in.
    """

    def __init__(self, facts: Iterable[_ModuleFacts]) -> None:
        facts = tuple(facts)
        self._index = ClassIndex(facts)
        self.classes = [(f.qualname, cls) for f in facts for cls in f.all_classes]

    def of(self, module: str, cls: ast.ClassDef) -> list[ast.ClassDef]:
        found: list[ast.ClassDef] = []
        seen: set[ClassKey] = set()
        stack = [((module, cls.name), cls)]
        while stack:
            key, current = stack.pop()
            if key in seen:
                continue
            seen.add(key)
            found.append(current)
            bases = (self._index.base_of(key[0], current, b) for b in current.bases)
            stack.extend((base, self._index.nodes[base]) for base in bases if base is not None)
        return found


def _is_value_class(lineage: list[ast.ClassDef]) -> bool:
    return any(
        _dataclass_decorator(cls) is not None
        or any(_base_name(base).rsplit(".", 1)[-1] in _VALUE_BASES for base in cls.bases)
        for cls in lineage
    )


def _is_frozen(lineage: list[ast.ClassDef]) -> bool:
    if any("NamedTuple" in _declared_bases(cls) for cls in lineage):
        return True
    said = (_own_frozen(lineage[0]), *map(_inherited_frozen, lineage[1:]))
    return next((frozen for frozen in said if frozen is not None), False)


def _inherited_frozen(cls: ast.ClassDef) -> bool | None:
    """What a base passes on: a dataclass that is not frozen says nothing about its
    subclasses' other bases.
    """
    own = _own_frozen(cls)
    return None if own is False and _dataclass_decorator(cls) is not None else own


def _by_count(counts: Counter[str]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _model_census(facts: Iterable[_ModuleFacts]) -> ModelCensus:
    lineages = _Lineage(facts)
    bases: Counter[str] = Counter()
    for _, cls in lineages.classes:
        bases.update(_declared_bases(cls))
    values = [
        lineage
        for module, cls in lineages.classes
        if _is_value_class(lineage := lineages.of(module, cls))
    ]
    fields = [_collection_fields(lineage[0]) for lineage in values]
    return ModelCensus(
        total_classes=len(lineages.classes),
        value_classes=len(values),
        frozen_classes=sum(map(_is_frozen, values)),
        base_counts=_by_count(bases),
        config_flags=_by_count(
            Counter(name for lineage in values for name, _ in _config_settings(lineage[0]))
        ),
        tuple_fields=sum(tuples for tuples, _ in fields),
        list_fields=sum(lists for _, lists in fields),
    )
