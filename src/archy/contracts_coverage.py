"""Whether a contract's module expressions matched anything, so it could have failed.

archy:owns        expression_coverage
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from grimp import ImportGraph
    from importlinter.domain.imports import ModuleExpression


def expression_coverage(contract: object, graph: ImportGraph) -> tuple[tuple[str, ...], bool]:
    """`(expressions matching no module, whether the contract could not fail)`.

    A contract whose `source_modules` (or any other populated module-expression
    field) resolves to nothing holds no matter what the code does, and
    import-linter reports it as kept. That is #435: the verdict is
    indistinguishable from a contract that was evaluated and held.

    Fields are read off the contract class's declared `*Field` descriptors, so
    every contract type that names modules is covered without this function
    knowing any of them.

    `LayersContract.layers` is deliberately not reached: its names sit inside
    `Layer` objects rather than a flat expression collection, and it needs no
    coverage here because import-linter already validates it. A required layer
    whose module is absent aborts the run (`Missing layer in container 'x'`),
    which `archy.contracts._drive_import_linter` turns into a `ContractsConfigError`; an
    OPTIONAL layer, written `(name)`, is absent by design and flagging it would
    be wrong. `containers` is a flat expression field and is covered normally.
    """
    from importlinter.domain.imports import ModuleExpression

    unmatched: list[str] = []
    matched_nothing = False
    for name in _module_expression_fields(type(contract)):
        value = getattr(contract, name, None)
        expressions = [e for e in _as_iterable(value) if isinstance(e, ModuleExpression)]
        if not expressions:
            # An optional field the config never populated governs nothing and
            # claims nothing. A REQUIRED field that is empty (a derived rule
            # naming a layer with `modules: []`, #1223) is the opposite: the
            # contract has nothing to check, so it cannot fail.
            matched_nothing = matched_nothing or _is_required(type(contract), name)
            continue
        counts = _match_counts(graph, expressions)
        unmatched.extend(str(expression) for expression, count in counts if count == 0)
        if not any(count for _, count in counts):
            matched_nothing = True
    return tuple(dict.fromkeys(unmatched)), matched_nothing


def _is_required(contract_type: type, field_name: str) -> bool:
    """True when the contract class declares `field_name` as a required field."""
    return bool(getattr(getattr(contract_type, field_name, None), "required", False))


def _match_counts(
    graph: ImportGraph, expressions: list[ModuleExpression]
) -> list[tuple[ModuleExpression, int]]:
    """Each expression with its module count, leaving out any that cannot be resolved."""
    from importlinter.domain.helpers import module_expression_to_modules

    counts: list[tuple[ModuleExpression, int]] = []
    for expression in expressions:
        try:
            count = len(module_expression_to_modules(graph, expression))
        except Exception:  # not listed as unmatched; if all fail, the field matched nothing
            continue
        counts.append((expression, count))
    return counts


def _module_expression_fields(contract_type: type) -> tuple[str, ...]:
    """Names of the contract's fields that hold module expressions.

    Read from the class's `*Field` descriptors rather than a hardcoded list, so
    a new contract type in import-linter is covered the day it lands.
    """
    from importlinter.domain.fields import ModuleExpressionField

    names: list[str] = []
    for klass in contract_type.__mro__:
        for name, field in vars(klass).items():
            subfield = getattr(field, "subfield", None)
            if isinstance(field, ModuleExpressionField) or isinstance(
                subfield, ModuleExpressionField
            ):
                names.append(name)
    return tuple(dict.fromkeys(names))


def _as_iterable(value: object) -> tuple[object, ...]:
    if isinstance(value, (set, frozenset, list, tuple)):
        return tuple(value)
    return (value,) if value is not None else ()
