"""The value objects `archy conventions` returns: families, gates, census, gaps, the report.

archy:owns        BaseFamily, ConventionsReport, DocGap, ExportGap, Gate, ModelCensus,
                  ModulePartition, ModuleView, NamingFamily, NamingHome,
                  RankedConventions, RegistryEntry, SharedConstant, SurfaceFamily,
                  UnparsedModule, camel_suffix, ranked
archy:mirrored-by BaseFamily -> archy.cli_render_common, archy.conventions_docs,
                  archy.conventions_families,
                  ConventionsReport -> archy.cli_conventions, archy.cli_render_check,
                  archy.cli_render_conventions, archy.conventions, archy.headers,
                  Gate -> archy.cli_render_common, archy.conventions_collect,
                  archy.conventions_gates, archy.headers,
                  ModuleView -> archy.cli_render_conventions, archy.conventions,
                  archy.mcp_runs_brief, RankedConventions -> archy.mcp_payloads,
                  archy.mcp_runs_brief, RegistryEntry -> archy.conventions_docs,
                  archy.conventions_families,
                  SharedConstant -> archy.cli_render_common,
                  archy.conventions_families,
                  SurfaceFamily -> archy.conventions_families, archy.headers,
                  UnparsedModule -> archy.conventions, archy.conventions_collect,
                  camel_suffix -> archy.conventions, archy.conventions_families,
                  ranked -> archy.cli_render_conventions, archy.mcp_runs_brief
"""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field, computed_field

# A CamelCase name splits into an acronym run (`DSM`, `MCP`) or a single
# capitalized word. The trailing element is the family: `DSMDiff` -> `Diff`,
# `ReachViolation` -> `Violation`, `Hotspot` -> `Hotspot`.
_CAMEL_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*")


class NamingFamily(BaseModel):
    """A cluster of class names sharing a CamelCase suffix.

    `home_module` is the module holding the most members, which is the
    answer to "where does a new one go"; `concentration` says how much to
    trust that answer.
    """

    model_config = ConfigDict(frozen=True)

    suffix: str
    count: int
    home_module: str
    home_count: int
    modules: tuple[str, ...]
    examples: tuple[str, ...]
    # `len(modules)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut - len(self.modules)

    def shortened(self, keep: int) -> NamingFamily:
        return self.model_copy(update={"modules": self.modules[:keep], "uncut": len(self.modules)})

    # `computed_field`, not a plain property: these payloads go over the MCP
    # wire via `model_dump()`, which silently drops properties. A consumer
    # reading `home_module` without `concentration` cannot tell a convention
    # from a coincidence.
    @computed_field
    @property
    def concentration(self) -> float:
        return self.home_count / self.count if self.count else 0.0


class NamingHome(BaseModel):
    """One module and the naming families it is the home of.

    Grouped this way on purpose. Ranked as a flat list of suffixes, a big
    generic family (`*Payload`, 13) buries a small sharply-located one
    (`*Violation`, 3 in `layers.py`) even though the second is the more
    useful answer: an agent is about to add a class to a PARTICULAR module,
    so the module is the right key. Concentration-weighting alone does not
    fix it -- `*Payload` is 13/13 in one module, so it is perfectly
    concentrated too and still outranks `*Violation`.
    """

    model_config = ConfigDict(frozen=True)

    module: str
    families: tuple[NamingFamily, ...]
    # (total, family_count) before `shortened` cut the families.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def families_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.families)

    def shortened(self, keep: int, rows: int) -> NamingHome:
        return self.model_copy(
            update={
                "families": tuple(f.shortened(keep) for f in self.families[:rows]),
                "uncut": (self.total, self.family_count),
            }
        )

    @computed_field
    @property
    def total(self) -> int:
        """Classes across every family this module hosts."""
        return sum(f.count for f in self.families) if self.uncut is None else self.uncut[0]

    @computed_field
    @property
    def family_count(self) -> int:
        return len(self.families) if self.uncut is None else self.uncut[1]


class SurfaceFamily(BaseModel):
    """A set of definitions that mirror each other and must move together.

    `kind='helper'`  -- one function per output surface in a single module
                        (`_x_to_text` / `_x_to_json`), `surfaces` are the
                        differing trailing segments.
    `kind='mirrored'` -- one CLASS name defined in several modules,
                        `surfaces` are those modules.
    `kind='consumer'` -- one definition imported by several modules, which is
                        the shape a stem-keyed census cannot see: `module` is
                        the defining module and `surfaces` are the importers.
                        A name defined in more than one module is omitted
                        unless the import says which one it came from, because
                        naming the wrong home is worse than naming none.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    stem: str
    module: str
    surfaces: tuple[str, ...]
    # `len(surfaces)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def surface_count(self) -> int:
        return len(self.surfaces) if self.uncut is None else self.uncut

    @computed_field
    @property
    def surfaces_omitted(self) -> int:
        return self.surface_count - len(self.surfaces)

    def shortened(self, keep: int) -> SurfaceFamily:
        return self.model_copy(
            update={"surfaces": self.surfaces[:keep], "uncut": self.surface_count}
        )


class Gate(BaseModel):
    """One site where the program exits non-zero.

    `category` separates the two things a non-zero exit can mean, because
    they answer different questions and conflating them makes the count
    useless:

    `gate`   -- a FINDING failed. Written as an explicit exit code
                (`sys.exit(1)`, `raise SystemExit(2)`, `ctx.exit(1)`,
                `quit(1)`, `os.abort()`), because
                the code itself is the result being communicated. An exit
                with status 0 (`sys.exit(0)`, `sys.exit()`, a bare `raise
                SystemExit`) is success, so it is not a gate.
    `error`  -- the USER did something wrong (bad config, missing file,
                unavailable extra). Written as a raised framework exception
                (`ClickException`, `UsageError`, `Abort`), which delegates
                the exit code to the framework.

    That split is a heuristic over HOW the exit is written, not a
    declaration the source makes; a project that raises its own exception
    subclass for findings would land in neither bucket cleanly. It
    reproduces the intended split exactly on Click projects, which write
    findings as `sys.exit(n)` precisely so the code is controllable.

    The census reads an exit that is a whole statement, a returned one
    (`return sys.exit(1)`), a short-circuited one (`ok or sys.exit(1)`) and
    a conditional expression's. It does not read argparse's
    `parser.error(...)`, which exits 2: `.error` is a logger's method name
    too. An exit inside an assignment or an `assert`, or nested deeper in an
    expression (an argument, a parenthesised operand), is not read, nor is one
    passed as a callback, so the list is a floor.

    `control` is the lever: `flag:--strict` (a CLI option feeds the guard),
    `config:<attr>` (a config/result attribute does), `param:<name>` (a
    function argument does, with no flag found), or `hardcoded` (the exit
    is unconditional or guarded by something with no named lever). The
    nearest test that names a lever wins: the operands that short-circuit
    the exit (or the test of its conditional expression), then the `if` or
    `case` it sits under, then a guard clause
    above it (`if not strict: return`). A short circuit, a conditional
    expression's test and a guard clause are read more strictly than an
    `if`: only a flag, a parameter other than
    `self` and `cls`, or a field read from such a parameter is taken, so
    `self.strict and sys.exit(1)` is `hardcoded` where `if self.strict:`
    names `config:self.strict`.

    `code` is the literal exit status when the source states one. `None`
    means it is not a literal -- either computed
    (`sys.exit(0 if ok else 1)`), left to the framework, which is itself
    the answer to "what code does this project fail with", or `os.abort()`,
    which ends the process on a signal and has no status.
    """

    model_config = ConfigDict(frozen=True)

    module: str
    function: str
    category: str
    kind: str
    code: int | None
    control: str
    is_command: bool

    @computed_field
    @property
    def optional(self) -> bool:
        """True when a caller can turn this gate off without editing code."""
        return self.control.startswith(("flag:", "param:", "config:"))


class ModelCensus(BaseModel):
    """Base-class and field-style census over every class in the project.

    archy reads project source only, so a class whose only value base is defined
    outside the project is counted in `value_classes` when that base is named
    `BaseModel`, `BaseSettings`, `NamedTuple`, `RootModel`, `SQLModel` or
    `TypedDict`, and not under any other name.
    """

    model_config = ConfigDict(frozen=True)

    total_classes: int
    value_classes: int
    frozen_classes: int
    base_counts: tuple[tuple[str, int], ...]
    config_flags: tuple[tuple[str, int], ...]
    tuple_fields: int
    list_fields: int
    # (base_counts, config_flags) before `shortened` cut them.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def base_counts_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.base_counts)

    @computed_field
    @property
    def config_flags_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.config_flags)

    def shortened(self, keep: int) -> ModelCensus:
        return self.model_copy(
            update={
                "base_counts": self.base_counts[:keep],
                "config_flags": self.config_flags[:keep],
                "uncut": (len(self.base_counts), len(self.config_flags)),
            }
        )

    @computed_field
    @property
    def dominant_base(self) -> str | None:
        return self.base_counts[0][0] if self.base_counts else None

    @computed_field
    @property
    def frozen_ratio(self) -> float:
        return self.frozen_classes / self.value_classes if self.value_classes else 0.0

    @computed_field
    @property
    def tuple_ratio(self) -> float:
        total = self.tuple_fields + self.list_fields
        return self.tuple_fields / total if total else 0.0


class SharedConstant(BaseModel):
    """A class-level constant that several members of one family set.

    This is the gate-vs-advisory question in its declarative form. In
    ``click`` every exception carries ``exit_code``, and its two literal
    values (1 and 2) *are* the severity convention -- stated nowhere in
    prose and invisible to an exit-site census, because the single
    ``sys.exit`` that consumes it lives in generic dispatch code.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    setters: int
    values: tuple[str, ...]
    distribution: tuple[tuple[str, int], ...]
    # (values, distribution) before `shortened` cut them.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def values_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.values)

    @computed_field
    @property
    def distribution_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.distribution)

    def shortened(self, keep: int) -> SharedConstant:
        return self.model_copy(
            update={
                "values": self.values[:keep],
                "distribution": self.distribution[:keep],
                "uncut": (len(self.values), len(self.distribution)),
            }
        )


class BaseFamily(BaseModel):
    """Classes grouped by the base they derive from, not by how they are spelled.

    A suffix family answers "what do I call it"; a base family answers
    "what is it a kind of", and the two disagree more often than not. In
    ``click`` twelve exception classes derive from ``ClickException``
    while only three carry an ``Error`` suffix, so a suffix census reports
    a weak convention where a strong one exists.
    """

    model_config = ConfigDict(frozen=True)

    base: str
    count: int
    home_module: str
    home_count: int
    members: tuple[str, ...]
    suffixes: tuple[str, ...]
    shared_constants: tuple[SharedConstant, ...] = ()
    # (members, suffixes, shared_constants, suffix_agreement) before `shortened`.
    uncut: tuple[int, int, int, float] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def members_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.members)

    @computed_field
    @property
    def suffixes_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.suffixes)

    @computed_field
    @property
    def shared_constants_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[2] - len(self.shared_constants)

    def shortened(self, keep: int, rows: int) -> BaseFamily:
        return self.model_copy(
            update={
                "members": self.members[:keep],
                "suffixes": self.suffixes[:keep],
                "shared_constants": tuple(c.shortened(keep) for c in self.shared_constants[:rows]),
                "uncut": (
                    len(self.members),
                    len(self.suffixes),
                    len(self.shared_constants),
                    self.suffix_agreement,
                ),
            }
        )

    @computed_field
    @property
    def concentration(self) -> float:
        return self.home_count / self.count if self.count else 0.0

    @computed_field
    @property
    def suffix_agreement(self) -> float:
        """Share of members carrying the family's most common suffix. Low
        agreement is the signal that the base, not the name, is the rule."""
        if self.uncut is not None:
            return self.uncut[3]
        if not self.members:
            return 0.0
        return Counter(camel_suffix(m) for m in self.members).most_common(1)[0][1] / len(
            self.members
        )


# How many of a registry's literal names the summaries show: CLI `conventions` and
# `brief`, and MCP `archy_brief`. A project can declare dozens (mypy has 79 error
# codes), and a few are enough to see the shape. `archy_conventions` returns them
# all. Shared so the summaries cannot drift apart (#614).
REGISTRY_LITERAL_NAMES_SHOWN = 6
# The fewest entries a list inside a row keeps over MCP (#1970).
ROW_NAMES_SHOWN = 10
ROW_ROWS_SHOWN = 3


class RegistryEntry(BaseModel):
    """A constructor called repeatedly at module level to declare values.

    Not every project declares its findings as classes. ``mypy`` declares
    79 error codes as module-level ``X = ErrorCode(...)`` assignments, so
    a census that walks only ``ClassDef`` sees none of them -- and the
    keyword that decides whether a new code is on by default
    (``default_enabled``) is a keyword argument here, not a class
    attribute and not an exit site.
    """

    model_config = ConfigDict(frozen=True)

    constructor: str
    count: int
    home_module: str
    home_count: int
    examples: tuple[str, ...]
    keyword_defaults: tuple[SharedConstant, ...]
    literal_names: tuple[str, ...]
    # `len(literal_names)` before a summary capped it (#614).
    uncut_names: int | None = Field(default=None, exclude=True)
    # `len(keyword_defaults)` before `shortened` cut them.
    uncut_defaults: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def literal_names_omitted(self) -> int:
        return 0 if self.uncut_names is None else self.uncut_names - len(self.literal_names)

    @computed_field
    @property
    def keyword_defaults_omitted(self) -> int:
        if self.uncut_defaults is None:
            return 0
        return self.uncut_defaults - len(self.keyword_defaults)

    def capped(self, names: int | None) -> RegistryEntry:
        return self.model_copy(
            update={
                "literal_names": self.literal_names[:names],
                "uncut_names": len(self.literal_names),
            }
        )

    def shortened(self, keep: int, rows: int) -> RegistryEntry:
        """`literal_names` stays as it is: `archy_conventions` lists them all (#614)."""
        return self.model_copy(
            update={
                "keyword_defaults": tuple(c.shortened(keep) for c in self.keyword_defaults[:rows]),
                "uncut_defaults": len(self.keyword_defaults),
            }
        )


class ExportGap(BaseModel):
    """Family members absent from the ``__all__`` that governs them.

    The generic form of the most-replicated defect in this project's own
    history: a new type wired into some surfaces and not others. An
    ``__all__`` list is a literal, so the diff against a family is
    derived, never guessed.
    """

    model_config = ConfigDict(frozen=True)

    export_module: str
    family: str
    exported: int
    defined: int
    missing: tuple[str, ...]
    # `len(missing)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def missing_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut - len(self.missing)

    def shortened(self, keep: int) -> ExportGap:
        return self.model_copy(update={"missing": self.missing[:keep], "uncut": len(self.missing)})


class DocGap(BaseModel):
    """Family members named nowhere in the project's own documentation.

    The last surface a census can reach, and the one two of four surveyed
    projects keep half their answer in. ``mypy`` splits its error codes
    across ``error_code_list.rst`` and ``error_code_list2.rst`` by whether
    they are on by default, so the docs *are* the gate convention;
    ``pytest`` ships ``PytestFDWarning`` exported and with no ``autoclass``
    entry, which is the same half-wired defect as a missing re-export.

    Prose is matched, never parsed. A name is "documented" if it appears
    as a directive target (``.. autoclass::``, ``::: pkg.Thing``) or
    inside a code span. That admits a passing mention as documentation,
    which is the conservative direction: this section should under-report
    rather than send an agent to write docs that already exist.
    """

    model_config = ConfigDict(frozen=True)

    doc_root: str
    family: str
    documented: int
    defined: int
    missing: tuple[str, ...]
    # `len(missing)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def missing_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut - len(self.missing)

    def shortened(self, keep: int) -> DocGap:
        return self.model_copy(update={"missing": self.missing[:keep], "uncut": len(self.missing)})


class UnparsedModule(BaseModel):
    """A module the census discovered but could not parse.

    Carried by name so a ModuleView can refuse the COMPLETE claim when any
    exist: an importer that failed to parse is invisible to `imported_by`,
    and silence there would read as "nobody imports this" (#666).
    """

    model_config = ConfigDict(frozen=True)

    module: str
    path: str
    reason: str
    python: str


class ModuleView(BaseModel):
    """Everything the census knows about ONE module, complete and unranked.

    🔴 THIS EXISTS TO ANSWER NEGATIVES, WHICH A RANKED DIGEST CANNOT.
    Twenty-four pieces of real agent reasoning were scored against the ordinary
    report -- every one chosen because a census could in principle answer it --
    and it scored zero. Both blind readers gave the same reason: the report says
    `150; showing 12`, so absence from the list proves nothing. The questions
    being asked were of the form "does `risk` import `hotspots`" and "does ANY
    of graph/cycles/score reach `layers`", and a top-N ranking is the wrong
    shape for both.

    So every list here is COMPLETE for the module named when
    ``census_complete`` is true, and truncating any of them would defeat the
    point. The exception is ``exports`` when ``exports_complete`` is false:
    either ``__all__`` is built in a way not read statically, so the names
    listed are only those that were (#755), or the module did not parse and
    ``exports`` is null. When some modules could not be parsed,
    or a directory could not be listed (#1253), ``census_complete`` is false;
    ``unparsed_modules`` names each parse skip and ``unreadable_dirs`` each
    unlistable directory, so absence from `imported_by` is not mistaken for a
    negative (#666). `status`
    matters for the same reason: a module that was set aside must say so, or
    its absence reads as "nothing to report" when the truth is "not looked at".
    """

    model_config = ConfigDict(frozen=True)

    module: str
    status: str
    classes: tuple[str, ...]
    functions: tuple[str, ...]
    imports_internal: tuple[str, ...]
    imported_by: tuple[str, ...]
    exports: tuple[str, ...] | None
    exports_complete: bool = True
    suffix_families: tuple[str, ...]
    gates: tuple[Gate, ...]
    census_complete: bool = True
    unparsed_modules: tuple[UnparsedModule, ...] = ()
    # Directories the scan could not list (#1253): a module inside one is not in any list.
    unreadable_dirs: tuple[str, ...] = ()

    @computed_field
    @property
    def unparsed_files(self) -> tuple[str, ...]:
        """The paths in `unparsed_modules`, under the name other tools use (#1966)."""
        return tuple(miss.path for miss in self.unparsed_modules)


class ModulePartition(BaseModel):
    """What was censused and what was set aside, with the reason.

    Reporting the partition is load-bearing rather than cosmetic. Before
    it existed, ``pydantic``'s naming home came back as
    ``pydantic.v1.errors`` -- the vendored legacy copy, 93 classes -- in
    place of the live ``pydantic.errors`` with 6. That is a *wrong*
    answer rather than a missing one, and an agent acting on it would add
    its class to a deprecated shim.
    """

    model_config = ConfigDict(frozen=True)

    production: int
    tests: int
    shadowed: int
    nonsource: int = 0
    shadow_roots: tuple[str, ...] = ()


class ConventionsReport(BaseModel):
    """The whole derived house style for one project."""

    model_config = ConfigDict(frozen=True)

    root: str
    modules_scanned: int
    modules_unparsed: int
    unparsed_modules: tuple[UnparsedModule, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    naming: tuple[NamingHome, ...]
    surfaces: tuple[SurfaceFamily, ...]
    gates: tuple[Gate, ...]
    errors: tuple[Gate, ...]
    models: ModelCensus
    bases: tuple[BaseFamily, ...] = ()
    registries: tuple[RegistryEntry, ...] = ()
    export_gaps: tuple[ExportGap, ...] = ()
    doc_gaps: tuple[DocGap, ...] = ()
    docs_scanned: int = 0
    partition: ModulePartition | None = None

    @computed_field
    @property
    def gate_modules(self) -> tuple[str, ...]:
        """Modules that fail the build on a FINDING. Everything else is
        advisory -- user-error exits live in `errors` and say nothing about
        whether a new finding should gate."""
        return tuple(sorted({g.module for g in self.gates}))

    @computed_field
    @property
    def gate_codes(self) -> tuple[int, ...]:
        """The literal exit statuses this project fails findings with."""
        return tuple(sorted({g.code for g in self.gates if g.code is not None}))

    @computed_field
    @property
    def unparsed_files(self) -> tuple[str, ...]:
        """The paths in `unparsed_modules`, under the name other tools use (#1966)."""
        return tuple(miss.path for miss in self.unparsed_modules)


class RankedConventions(ConventionsReport):
    """`ConventionsReport` bounded to `top_n` rows in its ranked sections.

    Says how much it dropped (`totals`) rather than handing back a short list
    that looks complete. `gates`, `errors`, `export_gaps` and `doc_gaps` are
    never cut: a partial inventory of exit gates or of forgotten exports reads
    as a finished checklist.
    """

    top_n: int
    totals: dict[str, int]
    # Every gate, once `bounded` cut `gates`: the two summaries below cover all.
    uncut_gates: tuple[Gate, ...] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def gate_modules(self) -> tuple[str, ...]:
        """Modules that fail the build on a finding, those of unlisted gates too."""
        modules = self._every_gate_module()
        if self.uncut_gates is None:
            return modules
        return modules[: max(ROW_NAMES_SHOWN, self.top_n)]

    @computed_field
    @property
    def gate_modules_omitted(self) -> int:
        return len(self._every_gate_module()) - len(self.gate_modules)

    @computed_field
    @property
    def gate_codes(self) -> tuple[int, ...]:
        """The literal exit statuses of every gate, counting gates not listed."""
        return tuple(sorted({g.code for g in self._every_gate() if g.code is not None}))

    def _every_gate_module(self) -> tuple[str, ...]:
        return tuple(sorted({g.module for g in self._every_gate()}))

    def _every_gate(self) -> tuple[Gate, ...]:
        return self.gates if self.uncut_gates is None else self.uncut_gates

    def bounded(self) -> RankedConventions:
        """The MCP answer (#1970): every list cut, each saying what it left out.

        A list inside a row keeps `max(ROW_NAMES_SHOWN, top_n)` entries, so a
        larger `top_n` reaches all of them. `totals` covers the cut sections.
        """
        keep = max(ROW_NAMES_SHOWN, self.top_n)
        # Rows inside a row, each with names of its own, so far fewer of them.
        rows = max(ROW_ROWS_SHOWN, self.top_n // 4)
        return self.model_copy(
            update={
                "naming": tuple(home.shortened(keep, rows) for home in self.naming),
                "surfaces": tuple(s.shortened(keep) for s in self.surfaces),
                "models": self.models.shortened(keep),
                "bases": tuple(b.shortened(keep, rows) for b in self.bases),
                "registries": tuple(r.shortened(keep, rows) for r in self.registries),
                "gates": self.gates[: self.top_n],
                "errors": self.errors[: self.top_n],
                "export_gaps": tuple(g.shortened(keep) for g in self.export_gaps[: self.top_n]),
                "doc_gaps": tuple(g.shortened(keep) for g in self.doc_gaps[: self.top_n]),
                "uncut_gates": self.gates,
            }
        )


def ranked(
    report: ConventionsReport, *, top_n: int, names: int | None = REGISTRY_LITERAL_NAMES_SHOWN
) -> RankedConventions:
    """The one truncation behind the CLI's JSON, `archy_conventions` and `archy_brief`.

    `names` caps each registry's `literal_names`; None keeps them all (#614).
    """
    fields = {name: getattr(report, name) for name in ConventionsReport.model_fields}
    fields.update(
        naming=report.naming[:top_n],
        surfaces=report.surfaces[:top_n],
        bases=report.bases[:top_n],
        registries=tuple(r.capped(names) for r in report.registries[:top_n]),
    )
    sections = ("naming", "surfaces", "gates", "errors", "bases", "registries")
    sections += ("export_gaps", "doc_gaps")
    totals = {name: len(getattr(report, name)) for name in sections}
    return RankedConventions(**fields, top_n=top_n, totals=totals)


def camel_suffix(name: str) -> str:
    """The trailing CamelCase segment of `name`, or `name` if it has one part."""
    parts = _CAMEL_PART.findall(name)
    return parts[-1] if parts else name
