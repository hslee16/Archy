"""Families a project repeats: naming, base classes, registries, mirrored surfaces, models."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from collections.abc import Iterable

from archy.conventions_classes import ClassIndex, ClassKey
from archy.conventions_collect import _assign_targets, _assigned_names, _ModuleFacts
from archy.conventions_models import (
    BaseFamily,
    ModelCensus,
    NamingFamily,
    NamingHome,
    RegistryEntry,
    SharedConstant,
    SurfaceFamily,
    camel_suffix,
)
from archy.conventions_namespace import _dotted

# Base names that mark a class as a declared value type rather than a plain
# object. Matched on the last dotted segment, so `pydantic.BaseModel` and a
# re-exported `BaseModel` are the same family.
_VALUE_BASES = frozenset(
    {"BaseModel", "TypedDict", "NamedTuple", "Enum", "IntEnum", "StrEnum", "Protocol"}
)


_TYPING_PLUMBING = frozenset(
    {"TypeVar", "ParamSpec", "TypeVarTuple", "NewType", "TypeAlias", "NamedTuple", "Generic"}
)


def _home_module(by_module: Counter[str]) -> tuple[str, int]:
    """The module hosting the most members of a family, and how many it hosts.

    One definition for all three family kinds, so "where does a new one go"
    cannot come out differently depending on which report asked (#415).

    Ties go to the module whose name sorts first. Not `Counter.most_common`,
    whose tie order is insertion order: `_base_families` builds its counter from
    a `set` of class names, so that order is string-hash order and changed with
    `PYTHONHASHSEED`, and one repo got a different home on each run (#875).
    Name order is not a judgement about which module is the better home; it
    only makes the answer a function of the project, not of the process.

    Callers pass a non-empty counter. `_base_families` is the only one that can
    produce an empty one (its members may all be missing from `home_of`), and it
    guards before calling.
    """
    return min(by_module.items(), key=lambda item: (-item[1], item[0]))


def _base_families(facts: Iterable[_ModuleFacts], *, min_count: int) -> tuple[BaseFamily, ...]:
    """Group classes by what they are a kind of, following inheritance to the root.

    Two decisions carry this function.

    *Transitive, not direct.* ``click`` defines twelve exceptions under
    ``ClickException``, but only ``UsageError`` and two others name it
    directly; the rest arrive through ``UsageError``. A direct-edge census
    reports the intermediate class as the family and misses the real one --
    the same edge-versus-path distinction that ``check`` and ``contracts``
    draw, applied to inheritance instead of imports.

    *Only bases defined in this repository.* A convention has to be the
    project's own. This is also what keeps the section readable: ``ABC``,
    ``Protocol``, ``TypedDict``, ``Generic`` and ``Exception`` are language
    plumbing that every project uses identically, they out-count every real
    family, and they say nothing an agent could act on. Requiring a local
    definition removes them without a stop-list to maintain.

    A family is rooted at one class, not one name: see `conventions_classes`.
    """
    return tuple(family for family, _ in _rooted_families(ClassIndex(facts), facts, min_count))


def _rooted_families(
    index: ClassIndex, facts: Iterable[_ModuleFacts], min_count: int
) -> list[tuple[BaseFamily, frozenset[ClassKey]]]:
    """Each family with the classes in it, for checks that must not match on name."""
    out: list[tuple[BaseFamily, frozenset[ClassKey]]] = []
    for root, keys in _family_members(index, _parents(index, facts)).items():
        names = {name for _, name in keys}
        if len(names) < min_count:
            continue
        # One home per member name, so `home_count` never exceeds `count`.
        homes = {name: module for module, name in sorted(keys, reverse=True)}
        home, home_count = _home_module(Counter(homes.values()))
        family = BaseFamily(
            base=root[1],
            count=len(names),
            home_module=home,
            home_count=home_count,
            members=tuple(sorted(names)),
            suffixes=tuple(sorted({camel_suffix(n) for n in names})),
            shared_constants=_shared_constants(
                [index.nodes[k] for k in sorted(keys, key=lambda k: (k[1], k[0]))],
                min_count=min_count,
            ),
        )
        out.append((family, frozenset(keys)))
    out.sort(key=lambda pair: (-pair[0].count, pair[0].base, pair[0].home_module))
    return out


def _parents(index: ClassIndex, facts: Iterable[_ModuleFacts]) -> dict[ClassKey, set[ClassKey]]:
    parents: dict[ClassKey, set[ClassKey]] = defaultdict(set)
    for f in facts:
        for cls in f.all_classes:
            found = (index.base_of(f.qualname, cls, base) for base in cls.bases)
            parents[f.qualname, cls.name] |= {key for key in found if key is not None}
    return parents


def _ancestors(parents: dict[ClassKey, set[ClassKey]], key: ClassKey) -> set[ClassKey]:
    seen: set[ClassKey] = set()
    stack = list(parents.get(key, ()))
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(parents.get(cur, ()))
    return seen


def _family_members(
    index: ClassIndex, parents: dict[ClassKey, set[ClassKey]]
) -> dict[ClassKey, set[ClassKey]]:
    members: dict[ClassKey, set[ClassKey]] = defaultdict(set)
    for key in index.nodes:
        for root in _ancestors(parents, key):
            # The class that names the family belongs to it. Without this the
            # root's own declarations are invisible, and the root is exactly
            # where a family states its defaults: `click` sets
            # `exit_code = 1` on `ClickException` and `2` on `UsageError`,
            # which is the whole severity convention and reads as a single
            # unexplained override if the base is left out.
            members[root] |= {key, root}
    return members


def _shared_constants_from(
    seen: dict[str, list[str]], *, min_count: int
) -> tuple[SharedConstant, ...]:
    """Collected literal values, as a census ordered by how many sites set each name.

    Shared by the class-attribute and registry-keyword censuses. The ordering is
    the load-bearing part: values by frequency then name, names by setter count
    then name, so a caller reading the first row is reading the majority.
    """
    out = []
    for name, values in seen.items():
        if len(values) < min_count:
            continue
        dist = Counter(values)
        out.append(
            SharedConstant(
                name=name,
                setters=len(values),
                values=tuple(sorted(dist)),
                distribution=tuple(sorted(dist.items(), key=lambda kv: (-kv[1], kv[0]))),
            )
        )
    out.sort(key=lambda c: (-c.setters, c.name))
    return tuple(out)


def _literal_assignment(node: ast.stmt) -> tuple[str, ast.Constant] | None:
    """`(name, literal)` for `name = <literal>`, annotated or not, else None.

    A chained or unpacking target is not read, and neither is a dunder.
    """
    if not isinstance(node, ast.Assign | ast.AnnAssign):
        return None
    targets = _assign_targets(node)
    if len(targets) != 1 or not isinstance(node.value, ast.Constant):
        return None
    target = targets[0]
    if not isinstance(target, ast.Name) or target.id.startswith("__"):
        return None
    return target.id, node.value


def _shared_constants(classes: list[ast.ClassDef], *, min_count: int) -> tuple[SharedConstant, ...]:
    """Class-level constants several members of a family assign literally.

    Only literals are reported. A computed default says nothing an agent
    can copy, and including it would turn a fact into a guess.
    """
    seen: dict[str, list[str]] = defaultdict(list)
    found = (_literal_assignment(node) for cls in classes for node in cls.body)
    for name, literal in filter(None, found):
        seen[name].append(repr(literal.value))
    return _shared_constants_from(seen, min_count=min_count)


def _registries(facts: Iterable[_ModuleFacts], *, min_count: int) -> tuple[RegistryEntry, ...]:
    """Module-level ``NAME = Ctor(...)`` families. See RegistryEntry."""
    out = [
        _registry_entry(ctor, rows, min_count=min_count)
        for ctor, rows in _constructor_calls(facts).items()
        if len(rows) >= max(min_count, 3)
    ]
    out.sort(key=lambda r: (-r.count, r.constructor))
    return tuple(out)


def _registry_entry(
    ctor: str, rows: list[tuple[str, str, ast.Call]], *, min_count: int
) -> RegistryEntry:
    """One constructor's rows of (name, module, call) as a census entry."""
    home, home_count = _home_module(Counter(module for _, module, _ in rows))
    calls = [call for _, _, call in rows]
    slugs = {slug for call in calls if (slug := _first_arg_slug(call))}
    # `min_count`, not the registry's own floor of 3: a keyword passed by
    # two members of a larger family is precisely the interesting case --
    # the minority that opts out of a default is what the split is about.
    defaults = _shared_constants_from(_literal_keywords(calls), min_count=min_count)
    return RegistryEntry(
        constructor=ctor,
        count=len(rows),
        home_module=home,
        home_count=home_count,
        examples=tuple(sorted({n for n, _, _ in rows})[:4]),
        keyword_defaults=defaults,
        literal_names=tuple(sorted(slugs)),
    )


def _literal_keywords(calls: list[ast.Call]) -> dict[str, list[str]]:
    """The literal values passed for each named keyword across `calls`."""
    found: dict[str, list[str]] = defaultdict(list)
    for keyword in (kw for call in calls for kw in call.keywords):
        if keyword.arg and isinstance(keyword.value, ast.Constant):
            found[keyword.arg].append(repr(keyword.value.value))
    return found


def _registry_call(node: ast.Assign | ast.AnnAssign) -> tuple[str, ast.Call] | None:
    """(constructor, call) for a module-level ``NAME = Ctor(...)``, else None."""
    call = node.value
    if not isinstance(call, ast.Call):
        return None
    ctor = _dotted(call.func).split(".")[-1]
    if not ctor or not ctor[:1].isupper():
        return None
    # Type-system plumbing is declared this way in every typed project
    # and is identical everywhere, so it out-counts real registries while
    # telling an agent nothing about this repository.
    return None if ctor in _TYPING_PLUMBING else (ctor, call)


def _constructor_calls(
    facts: Iterable[_ModuleFacts],
) -> dict[str, list[tuple[str, str, ast.Call]]]:
    """Module-level ``NAME = Ctor(...)`` rows of (name, module, call), by constructor."""
    calls: dict[str, list[tuple[str, str, ast.Call]]] = defaultdict(list)
    for f in facts:
        for node in f.body_assignments:
            found = _registry_call(node)
            if found is None:
                continue
            ctor, call = found
            for name in _assigned_names(node):
                calls[ctor].append((name, f.qualname, call))
    return calls


def _first_arg_slug(call: ast.Call) -> str | None:
    """The call's first argument when it is a short, copyable string, else None."""
    if not call.args:
        return None
    first = call.args[0]
    if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
        return None
    # 🔴 Slugs only. `mypy.message_registry` declares 102 entries whose
    # first argument is a full diagnostic sentence, and a census that
    # echoed them would emit tens of kilobytes of prose -- spending the
    # context this command exists to save. A name an agent could copy is
    # short and has no spaces; anything else is content, not convention.
    text = first.value
    return text if 0 < len(text) <= 40 and " " not in text else None


def _naming_families(facts: Iterable[_ModuleFacts], *, min_count: int) -> tuple[NamingHome, ...]:
    by_home: dict[str, list[NamingFamily]] = defaultdict(list)
    for family in _suffix_families(facts, min_count):
        by_home[family.home_module].append(family)
    homes = [NamingHome(module=module, families=tuple(rows)) for module, rows in by_home.items()]
    # Biggest naming surface first, then most distinct families, then name:
    # the module an agent is most likely to be adding a class to.
    homes.sort(key=lambda h: (-h.total, -h.family_count, h.module))
    return tuple(homes)


def _suffix_families(facts: Iterable[_ModuleFacts], min_count: int) -> list[NamingFamily]:
    """Classes grouped by CamelCase suffix, largest family first."""
    members: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for f in facts:
        for cls in f.classes:
            members[camel_suffix(cls.name)].append((cls.name, f.qualname))
    families = [
        _suffix_family(suffix, rows) for suffix, rows in members.items() if len(rows) >= min_count
    ]
    families.sort(key=lambda f: (-f.count, f.suffix))
    return families


def _suffix_family(suffix: str, rows: list[tuple[str, str]]) -> NamingFamily:
    """One suffix's rows of (class name, module) as a family."""
    by_module = Counter(module for _, module in rows)
    home, home_count = _home_module(by_module)
    return NamingFamily(
        suffix=suffix,
        count=len(rows),
        home_module=home,
        home_count=home_count,
        modules=tuple(sorted(by_module)),
        examples=tuple(sorted({name for name, _ in rows})[:4]),
    )


def _surface_families(
    facts: Iterable[_ModuleFacts], *, min_count: int, max_consumers: int = 5
) -> tuple[SurfaceFamily, ...]:
    """Three mirror shapes: consumers of one type, per-surface helpers, and
    one name in many modules.

    A helper family is keyed on the function name minus its final
    underscore segment, so `_hotspots_to_text` / `_hotspots_to_json` group
    under `_hotspots_to` with surfaces `json`, `text`. Requiring at least
    two DISTINCT trailing segments is what separates a real per-surface
    family from an accidental prefix collision.

    🔴 A CONSUMER FAMILY EXISTS BECAUSE NAME STEMS DO NOT CROSS MODULES.
    In this project the CLI renders layer violations through
    `_violations_to_text` and `_violations_to_json`, which share a stem and
    group correctly -- and the MCP surface renders the same result through
    `_run_check`, which shares nothing with them. A stem-keyed census is
    structurally blind to the third surface, and that surface is the one
    half-wired features actually miss. What the three have in common is not
    a name: it is the symbol they consume. So a consumer family is keyed on
    a definition and lists the internal modules that import it.

    Ranking puts cross-module families first, ahead of larger same-module
    ones. A family confined to one file is wired or not in a single edit; a
    family spanning several is the one that gets half-wired, which is the
    question this section is asked. Sorting by member count alone buried
    `_violations_to` at rank 38 of 50, behind a 13-member family of
    one-helper-per-MCP-tool that no caller needs to keep in step.
    """
    facts = list(facts)
    out = [
        *_helper_families(facts, min_count),
        *_consumer_families(facts, min_count, max_consumers),
        *_mirrored_families(facts, min_count),
    ]
    # Cross-module first, then by size. See the docstring: a same-module family is
    # wired in one edit; a cross-module one is what gets half-wired.
    out.sort(key=lambda s: (0 if s.kind == "helper" else -1, -s.surface_count, s.kind, s.stem))
    return tuple(out)


def _helper_families(facts: list[_ModuleFacts], min_count: int) -> list[SurfaceFamily]:
    return [
        SurfaceFamily(kind="helper", stem=stem, module=f.qualname, surfaces=tuple(sorted(tails)))
        for f in facts
        for stem, tails in _name_variants(f).items()
        if len(tails) >= min_count
    ]


def _name_variants(facts: _ModuleFacts) -> dict[str, set[str]]:
    """One module's function names as `stem -> trailing segments`."""
    variants: dict[str, set[str]] = defaultdict(set)
    for fn in facts.all_functions:
        stem, _, tail = fn.name.rpartition("_")
        # A name with no underscore has an empty stem, so it is skipped too.
        if stem and tail:
            variants[stem].add(tail)
    return variants


def _definition_homes(facts: list[_ModuleFacts]) -> dict[str, set[str]]:
    """Every module that defines each class or function name.

    🔴 EVERY module that defines the name, not the first one seen. Keying on
    the bare name and taking the first definition is a WRONG ANSWER, not a
    missing one: with `foo` defined in both `pkg.a` and `pkg.b`, an importer
    of `pkg.b.foo` was reported as consuming `pkg.a`, pointing an agent at a
    module it must not edit. Private helpers often share a name across modules.
    """
    defined_in: dict[str, set[str]] = defaultdict(set)
    for f in facts:
        for node in f.classes:
            defined_in[node.name].add(f.qualname)
        for node in f.functions:
            defined_in[node.name].add(f.qualname)
    return defined_in


def _import_home(source: str, candidates: set[str]) -> str | None:
    """The module a ``from source import name`` resolves to, or None if unclear."""
    if source in candidates:
        return source
    if len(candidates) == 1:
        # A relative import, or one written through a re-export. The
        # name has one definition project-wide, so there is nothing to
        # get wrong.
        return next(iter(candidates))
    # Ambiguous and unresolved. Saying nothing beats naming the
    # wrong module, which is the failure this section causes most.
    return None


def _consumers(facts: list[_ModuleFacts]) -> dict[tuple[str, str], set[str]]:
    """The modules importing each definition, keyed by (home, name).

    Never by name alone. Two modules can define the same name and each be
    imported unambiguously; merging them into one family reports half its
    consumers against the wrong home, which is the same wrong answer one level up.
    """
    defined_in = _definition_homes(facts)
    consumers: dict[tuple[str, str], set[str]] = defaultdict(set)
    for f in facts:
        for source, name in f.internal_imports:
            candidates = defined_in.get(name)
            home = _import_home(source, candidates) if candidates else None
            # A module importing from itself is not a surface.
            if home is not None and home != f.qualname:
                consumers[(home, name)].add(f.qualname)
    return consumers


def _consumer_families(
    facts: list[_ModuleFacts], min_count: int, max_consumers: int
) -> list[SurfaceFamily]:
    # 🔴 A co-update set is SMALL BY NATURE, and the cap is what separates one
    # from a popular utility. Sixteen modules import `build_graph`; forgetting
    # one of them is not a failure mode, that is just infrastructure. Two or
    # three modules rendering the same result IS the failure mode -- it is how
    # a feature ships wired to the CLI and not to the MCP payload. Without the
    # cap this section ranks the most-imported helper first and never reaches
    # the sets it exists to name.
    return [
        SurfaceFamily(kind="consumer", stem=name, module=home, surfaces=tuple(sorted(modules)))
        for (home, name), modules in sorted(_consumers(facts).items())
        if min_count <= len(modules) <= max_consumers
    ]


def _mirrored_families(facts: list[_ModuleFacts], min_count: int) -> list[SurfaceFamily]:
    homes: dict[str, set[str]] = defaultdict(set)
    for f in facts:
        for cls in f.classes:
            homes[cls.name].add(f.qualname)
    return [
        SurfaceFamily(kind="mirrored", stem=name, module="", surfaces=tuple(sorted(modules)))
        for name, modules in homes.items()
        if len(modules) >= min_count
    ]


def _model_config_call(stmt: ast.stmt) -> ast.Call | None:
    """The `ConfigDict(...)` call of a `model_config = ...` statement, else None."""
    if not isinstance(stmt, ast.Assign | ast.AnnAssign):
        return None
    targets = _assign_targets(stmt)
    if not any(isinstance(t, ast.Name) and t.id == "model_config" for t in targets):
        return None
    return stmt.value if isinstance(stmt.value, ast.Call) else None


def _is_frozen_true(kw: ast.keyword) -> bool:
    return kw.arg == "frozen" and isinstance(kw.value, ast.Constant) and kw.value.value is True


def _frozen_config(cls: ast.ClassDef) -> tuple[bool, list[str]]:
    """Read a pydantic `model_config = ConfigDict(...)` assignment off a class."""
    calls = (_model_config_call(stmt) for stmt in cls.body)
    keywords = [kw for call in calls if call is not None for kw in call.keywords]
    # A `**spread` has no name to report.
    flags = [kw.arg for kw in keywords if kw.arg is not None]
    return any(map(_is_frozen_true, keywords)), flags


def _collection_fields(cls: ast.ClassDef) -> tuple[int, int]:
    """How many annotated fields of `cls` are tuples and how many are lists."""
    tuples = lists = 0
    for stmt in cls.body:
        if not isinstance(stmt, ast.AnnAssign) or stmt.annotation is None:
            continue
        head = ast.unparse(stmt.annotation).split("[", 1)[0].strip()
        if head.endswith(("tuple", "Tuple")):
            tuples += 1
        elif head.endswith(("list", "List")):
            lists += 1
    return tuples, lists


def _declared_bases(cls: ast.ClassDef) -> list[str]:
    """The last dotted segment of each base class expression, non-empty only.

    A list, so a base named twice is counted twice by the census. Which class a
    base means is a different question: see `conventions_classes`.
    """
    return [name for b in cls.bases if (name := _dotted(b).rsplit(".", 1)[-1])]


def _model_census(facts: Iterable[_ModuleFacts]) -> ModelCensus:
    total = 0
    value = 0
    frozen = 0
    bases: Counter[str] = Counter()
    config_flags: Counter[str] = Counter()
    tuples = 0
    lists = 0

    for f in facts:
        for cls in f.all_classes:
            total += 1
            declared = _declared_bases(cls)
            bases.update(declared)
            if not any(n in _VALUE_BASES for n in declared):
                continue
            value += 1
            was_frozen, flags = _frozen_config(cls)
            frozen += int(was_frozen)
            config_flags.update(flags)
            more_tuples, more_lists = _collection_fields(cls)
            tuples += more_tuples
            lists += more_lists

    return ModelCensus(
        total_classes=total,
        value_classes=value,
        frozen_classes=frozen,
        base_counts=tuple(sorted(bases.items(), key=lambda kv: (-kv[1], kv[0]))),
        config_flags=tuple(sorted(config_flags.items(), key=lambda kv: (-kv[1], kv[0]))),
        tuple_fields=tuples,
        list_fields=lists,
    )
