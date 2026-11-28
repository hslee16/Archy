"""The `conventions` and `brief` text sections that no test ran (#702).

Reports are built by hand, so each expected line is worked out from the inputs
above it and nothing depends on scan order or the hash seed (#875).
"""

from __future__ import annotations

from archy.cli_render_check import _brief_to_text
from archy.cli_render_conventions import _conventions_to_text, _module_view_to_text
from archy.conventions_models import (
    BaseFamily,
    ConventionsReport,
    DocGap,
    ExportGap,
    Gate,
    ModelCensus,
    ModulePartition,
    ModuleView,
    RegistryEntry,
    SharedConstant,
)

# Set by 3 of the family's members: 2 say 1 and 1 says 2.
EXIT_CODE = SharedConstant(
    name="exit_code", setters=3, values=("1", "2"), distribution=(("1", 2), ("2", 1))
)
# One member of five ends in "Error": 20%, below the 80% at which a name is the rule.
MIXED = BaseFamily(
    base="Problem",
    count=6,
    home_module="pkg.errors",
    home_count=6,
    members=("Bad", "Broken", "Gone", "Lost", "Problem", "UsageError"),
    suffixes=("Bad", "Broken", "Error", "Gone", "Lost", "Problem"),
    shared_constants=(EXIT_CODE,),
)
# Every member ends in "Error".
UNIFORM = BaseFamily(
    base="BaseError",
    count=3,
    home_module="pkg.io",
    home_count=3,
    members=("BaseError", "ReadError", "WriteError"),
    suffixes=("Error",),
)
REGISTRY = RegistryEntry(
    constructor="ErrorCode",
    count=80,
    home_module="pkg.codes",
    home_count=79,
    examples=("A", "B"),
    keyword_defaults=(
        SharedConstant(
            name="default_enabled",
            setters=13,
            values=("False",),
            distribution=(("False", 13),),
        ),
    ),
    literal_names=("a", "b"),
)


def _report(**sections: object) -> ConventionsReport:
    empty = {
        "root": "/p",
        "modules_scanned": 4,
        "modules_unparsed": 0,
        "naming": (),
        "surfaces": (),
        "gates": (),
        "errors": (),
        "models": ModelCensus(
            total_classes=0,
            value_classes=0,
            frozen_classes=0,
            base_counts=(),
            config_flags=(),
            tuple_fields=0,
            list_fields=0,
        ),
    }
    return ConventionsReport.model_validate({**empty, **sections})


def _section(text: str, heading: str) -> list[str]:
    """The lines under the heading starting `## {heading}`, up to the blank one."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith(f"## {heading}"))
    body = lines[start:]
    end = next((i for i, line in enumerate(body) if not line), len(body))
    return body[:end]


PAD = " " * 28


def test_kinds_say_when_the_name_is_not_the_rule():
    text = _conventions_to_text(_report(bases=(MIXED, UNIFORM)), top_n=8)

    assert _section(text, "kinds") == [
        "## kinds - classes grouped by what they derive from (2)",
        f"  {'Problem':<28}   6 @ pkg.errors  <- name is NOT the rule (17% share a suffix)",
        f"  {PAD}     e.g. Bad, Broken, Gone, Lost, Problem",
        f"  {PAD}     exit_code = 1x2, 2x1  (3 of 6 set it)",
        f"  {'BaseError':<28}   3 @ pkg.io",
        f"  {PAD}     e.g. BaseError, ReadError, WriteError",
    ]


def test_registries_count_who_passes_an_argument():
    text = _conventions_to_text(_report(registries=(REGISTRY,)), top_n=8)

    assert _section(text, "registries") == [
        "## registries - values declared by repeated construction (1)",
        f"  {'ErrorCode':<28}  80 @ pkg.codes (79)",
        f"  {PAD}     names: a, b",
        f"  {PAD}     default_enabled = Falsex13  (13 of 80 pass it)",
    ]


def test_empty_kinds_and_registries_say_none():
    text = _conventions_to_text(_report(), top_n=8)

    assert _section(text, "kinds")[1] == (
        "  (none: no base defined in this project has enough subclasses)"
    )
    assert _section(text, "registries")[1] == "  (none)"
    assert "## export gaps" not in text
    assert "## doc gaps" not in text


EXPORT_GAP = ExportGap(
    export_module="pkg", family="Problem", exported=4, defined=6, missing=("Gone", "Lost")
)
DOC_GAP = DocGap(doc_root="docs", family="Problem", documented=5, defined=6, missing=("Lost",))


def test_gaps_name_what_is_missing_and_from_where():
    text = _conventions_to_text(_report(export_gaps=(EXPORT_GAP,), doc_gaps=(DOC_GAP,)), top_n=8)

    assert _section(text, "export gaps") == [
        "## export gaps (1) - defined but not re-exported beside their siblings",
        f"  {'pkg':<28} Problem: 4/6  missing Gone, Lost",
    ]
    assert _section(text, "doc gaps") == [
        "## doc gaps (1) - public members their own docs do not name",
        f"  {'docs/':<28} Problem: 5/6  missing Lost",
    ]


def test_brief_notes_the_weak_name_the_shared_constant_and_the_gaps():
    report = _report(
        bases=(MIXED,),
        export_gaps=(EXPORT_GAP,),
        doc_gaps=(DOC_GAP,),
        docs_scanned=2,
        partition=ModulePartition(production=4, tests=3, shadowed=1, nonsource=2),
    )

    text = _brief_to_text(report, None, None, None, top_n=8)

    assert (
        "#   4 module(s), 2 doc file(s); set aside: 3 test, 2 non-source, 1 duplicating a parent"
        in text
    )
    assert f"  {'Problem':<26}   6 @ pkg.errors  <- name is NOT the rule (17%)" in text
    assert f"  {' ' * 26}     exit_code = 1x2, 2x1  (3 of 6 set it)" in text
    assert "  🔴 pkg: Problem 4/6, missing Gone, Lost" in text
    assert "  🔴 docs/: Problem 5/6, missing Lost" in text
    assert "  (no archy.yaml discovered, so no layer rule governs anything)" in text


def test_brief_says_when_a_config_was_found_but_is_invalid():
    text = _brief_to_text(_report(), None, None, None, top_n=8, coverage_error="layers overlap")

    assert "  archy.yaml found but invalid: layers overlap" in text
    assert "no archy.yaml discovered" not in text


def test_module_view_says_when_a_module_declares_no_exports():
    view = ModuleView(
        module="pkg.a",
        status="censused",
        classes=(),
        functions=(),
        imports_internal=(),
        imported_by=(),
        exports=None,
        suffix_families=(),
        gates=(),
    )

    assert "  exports       (no __all__ and no explicit re-exports)" in _module_view_to_text(view)


def test_module_view_lists_each_exit_with_its_code_and_control():
    gates = (
        Gate(
            module="pkg.a",
            function="main",
            kind="gate",
            code=1,
            control="flag:--strict",
            is_command=True,
            category="gate",
        ),
        Gate(
            module="pkg.a",
            function="load",
            kind="ClickException",
            code=None,
            control="hardcoded",
            is_command=False,
            category="error",
        ),
    )
    view = ModuleView(
        module="pkg.a",
        status="censused",
        classes=(),
        functions=("load", "main"),
        imports_internal=(),
        imported_by=(),
        exports=(),
        suffix_families=(),
        gates=gates,
    )

    lines = _module_view_to_text(view).split("\n")

    start = lines.index("  exits")
    assert lines[start + 1 : start + 3] == [
        f"  {'pkg.a:main':<34} {'gate(1)':<18} flag:--strict  [command]",
        f"  {'pkg.a:load':<34} {'ClickException(?)':<18} hardcoded",
    ]


def test_a_registry_declared_without_literal_names_has_no_names_line():
    bare = REGISTRY.model_copy(update={"literal_names": (), "keyword_defaults": ()})

    text = _conventions_to_text(_report(registries=(bare,)), top_n=8)

    assert _section(text, "registries")[1:] == [f"  {'ErrorCode':<28}  80 @ pkg.codes (79)"]
