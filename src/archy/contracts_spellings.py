"""archy's zero-or-more `**`, written as expressions import-linter reads (#1582).

import-linter's `**` is one or more segments, so `a.**.b` leaves out `a.b`. Both
spellings are written, chosen against the graph import-linter itself checks: it
refuses a literal module it cannot find, and it refuses two sides of a rule that
share modules, which a literal does by taking in everything below it.

That also makes a contract wider than a rule whose pattern takes in no
submodules, which the contract says in a warning (#1586).

archy:owns        Translation, annotated, derived_name, forbidden_contracts,
                  holds_by_absence, translate, trim_descendants, with_reasons
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence

from pydantic import BaseModel, ConfigDict

from archy.contracts_models import ContractCheck
from archy.graph_models import LayerConfigError
from archy.layers_models import ForbidRule, LayerConfig


class Translation(BaseModel):
    """One side of a rule, and what about it could not be written."""

    model_config = ConfigDict(frozen=True)

    expressions: tuple[str, ...]
    notes: tuple[str, ...] = ()


def trim_descendants(pattern: str) -> str:
    """`pkg.**` as `pkg`: import-linter reads a named package with its descendants."""
    return pattern[: -len(".**")] if pattern.endswith(".**") else pattern


def translate(
    patterns: Iterable[str], other_side: Iterable[str], modules: Collection[str]
) -> Translation:
    """Translate archy layer patterns into import-linter module expressions.

    The two dialects disagree on one thing, and it is the one archy tells
    people to write. archy's `pkg.**` means "pkg AND every descendant"
    (`layers._translate_pattern` collapses the dot so the bare parent
    matches); import-linter's `pkg.**` means the descendants ONLY. So
    `shipping.store.**` on a leaf module resolved to the empty set, the
    Forbidden contract had no source modules, and a project with a real
    forbidden transitive path reported a clean pass at exit 0 (#435).

    Dropping the trailing `.**` restores archy's meaning exactly, because
    import-linter's `as_packages` (on by default) already reads a named
    package as itself plus its descendants. Emitting the wildcard as well
    would add nothing and would report `pkg.**` as matching no module every
    time `pkg` is a leaf, which is noise archy itself generated.

    A `**` further in differs the same way, and is written both with and
    without it (#1582). `modules` are import-linter's own; with none, only the
    trailing `.**` is dropped. Nothing else is rewritten. A bare `pkg`
    keeps whatever `as_packages` gives it, which is how every existing config
    already behaves.
    """
    taken = _covered_by_patterns(other_side, modules)
    expressions: list[str] = []
    notes: list[str] = []
    for pattern in patterns:
        written = trim_descendants(pattern)
        refused = [s for s in _spellings(written)[1:] if _covered([s], modules) & taken]
        notes.extend(_overlap_note(spelling, pattern) for spelling in refused)
        kept = [s for s in _spellings(written) if s not in refused and _matching(s, modules)]
        # With no spelling to keep, the pattern is left to be reported as matching nothing.
        expressions.extend(kept or [written])
    return Translation(expressions=tuple(dict.fromkeys(expressions)), notes=tuple(notes))


def _covered_by_patterns(patterns: Iterable[str], modules: Collection[str]) -> set[str]:
    """What one side of a rule takes in, under any of its spellings."""
    spellings = (s for p in patterns for s in _spellings(trim_descendants(p)))
    return _covered(spellings, modules)


def derived_name(rule: ForbidRule) -> str:
    """What the contract derived from a `forbid` rule is called."""
    return f"{rule.from_layer} layer must not reach {rule.to_layer} layer"


def annotated(
    checks: tuple[ContractCheck, ...],
    notes: dict[str, tuple[str, ...]],
    rules: Sequence[ForbidRule],
) -> tuple[ContractCheck, ...]:
    """Each derived contract with its own warnings and its rule's reason on it, so
    every surface shows them."""
    noted = tuple(
        check.model_copy(update={"warnings": check.warnings + notes.get(check.name, ())})
        for check in checks
    )
    return with_reasons(noted, rules)


def holds_by_absence(
    checks: tuple[ContractCheck, ...],
    config: LayerConfig | None,
    written: list[dict[str, object]],
) -> tuple[ContractCheck, ...]:
    """A rule against an open layer with nothing in it holds: nothing imports a
    third-party package, so no path reaches one (#1943)."""
    if config is None:
        return checks
    empty = {str(entry["name"]) for entry in written if not entry["forbidden_modules"]}
    open_layers = {layer.name for layer in config.layers if layer.external}
    held = {derived_name(rule) for rule in config.forbid if rule.to_layer in open_layers} & empty
    return tuple(
        check.model_copy(update={"matched_nothing": False})
        if check.name in held and not check.unmatched_expressions
        else check
        for check in checks
    )


def with_reasons(
    checks: tuple[ContractCheck, ...], rules: Sequence[ForbidRule]
) -> tuple[ContractCheck, ...]:
    """Each rule's `reason` on the contract derived from it (#1796).

    One contract is derived per rule, in the rules' order, and two rules can share
    a name, so the pairing is by position. Results that are not one contract per
    rule, name for name, are left as they are: a reason on the wrong rule is worse
    than none.
    """
    if [check.name for check in checks] != [derived_name(rule) for rule in rules]:
        return checks
    return tuple(
        check.model_copy(update={"reason": rule.reason})
        for check, rule in zip(checks, rules, strict=True)
    )


def forbidden_contracts(
    config: LayerConfig, modules: Collection[str], notes: dict[str, tuple[str, ...]]
) -> list[dict[str, object]]:
    layer_modules = {layer.name: list(layer.patterns) for layer in config.layers}
    contracts: list[dict[str, object]] = []
    for rule in config.forbid:
        source = layer_modules.get(rule.from_layer, [])
        forbidden = layer_modules.get(rule.to_layer, [])
        sources = translate(source, forbidden, modules)
        targets = translate(forbidden, source, modules)
        _reject_shared(rule, sources, targets, modules)
        # No "id": 2.17 rejects a repeated one, or one holding ":", which a
        # repeated rule or a layer name can produce, and archy never reads it.
        name = derived_name(rule)
        said = sources.notes + targets.notes
        said += _wider_notes(source, sources, modules) + _wider_notes(forbidden, targets, modules)
        if said:
            notes[name] = said
        contracts.append(
            {
                "name": name,
                "type": "forbidden",
                "source_modules": list(sources.expressions),
                "forbidden_modules": list(targets.expressions),
            }
        )
    return contracts


def _reject_shared(
    rule: ForbidRule, sources: Translation, targets: Translation, modules: Collection[str]
) -> None:
    """Refuse a rule whose sides share a module, naming the module and the rule.

    import-linter 2.11 refuses such a contract and says neither (#1586). 2.12 to
    2.17 report it kept without checking the pair. From 2.18 the pair is checked,
    leaving out imports inside the part they share. archy refuses on every version,
    so the verdict of a derived contract does not depend on which import-linter is
    installed (#1793).
    """
    shared = _covered(sources.expressions, modules) & _covered(targets.expressions, modules)
    if shared:
        raise LayerConfigError(
            f"forbid {{from: {rule.from_layer}, to: {rule.to_layer}}} cannot be checked "
            f"transitively: {min(shared)} is on both sides, counting submodules. "
            "`archy check` covers its direct imports."
        )


def _wider_notes(
    patterns: list[str], written: Translation, modules: Collection[str]
) -> tuple[str, ...]:
    """A note for each pattern whose contract takes in modules its layer does not."""
    spellings = (s for p in patterns for s in _spellings(p) + _spellings(trim_descendants(p)))
    named = {module for spelling in spellings for module in _matching(spelling, modules)}
    extras = ((pattern, _extra(pattern, written, modules) - named) for pattern in patterns)
    return tuple(_wider_note(pattern, extra) for pattern, extra in extras if extra)


def _extra(pattern: str, written: Translation, modules: Collection[str]) -> set[str]:
    """What the contract takes in for `pattern`, which may be more than its layer."""
    if pattern.endswith(".**"):
        return set()
    # A spelling withheld as overlapping is not in the contract, so it widens nothing.
    return _covered([s for s in _spellings(pattern) if s in written.expressions], modules)


def _wider_note(pattern: str, extra: set[str]) -> str:
    return (
        f"wider than `archy check`: `{pattern}` takes in no submodules in archy, but "
        f"this contract covers them too ({min(extra)}, {len(extra)} in all)."
    )


def _overlap_note(spelling: str, pattern: str) -> str:
    return (
        f"`{spelling}`, which `{pattern}` matches in archy, is not checked: it holds modules "
        "of the rule's other side. `archy check` covers its direct imports."
    )


def _spellings(expression: str) -> list[str]:
    """`expression` as written, then with each middle `**` left out."""
    first, *rest = expression.split(".")
    spellings = [[first]]
    for segment in rest:
        kept = [[*spelling, segment] for spelling in spellings]
        spellings = kept + spellings if segment == "**" else kept
    return list(dict.fromkeys(".".join(spelling) for spelling in spellings))


def _matching(expression: str, modules: Collection[str]) -> list[str]:
    """The modules import-linter's reading of `expression` names (`**` is one or more)."""
    segments = {"**": r"[^.]+(?:\.[^.]+)*", "*": r"[^.]+"}
    pattern = re.compile(r"\.".join(segments.get(s, re.escape(s)) for s in expression.split(".")))
    return [module for module in modules if pattern.fullmatch(module)]


def _covered(expressions: Iterable[str], modules: Collection[str]) -> set[str]:
    """Every module the expressions take in: those they name and all below them."""
    named = {module for expression in expressions for module in _matching(expression, modules)}
    if not named:
        return set()
    covered: set[str] = set()
    for module in modules:
        candidate = module
        while candidate not in named and "." in candidate:
            candidate = candidate.rpartition(".")[0]
        if candidate in named:
            covered.add(module)
    return covered
