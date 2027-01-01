"""Lists inside a conventions row are bounded over MCP and say what was cut (#1970)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.conventions_models import (
    BaseFamily,
    DocGap,
    ExportGap,
    Gate,
    ModelCensus,
    NamingFamily,
    NamingHome,
    RankedConventions,
    SharedConstant,
    SurfaceFamily,
)
from archy.mcp import create_server
from tests.mcp_helpers import call_tool


def _names(prefix: str, size: int) -> tuple[str, ...]:
    return tuple(f"{prefix}{i:02}" for i in range(size))


def _family(tmp_path: Path) -> Path:
    """A family of 30 (a base and 29 subclasses), and 20 functions that each exit."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    classes = "".join(f"class Kind{i:02}Error(Base): ...\n" for i in range(29))
    (pkg / "kinds.py").write_text(f"class Base: ...\n{classes}")
    exits = "".join(
        f"def check{i:02}(findings):\n    if findings:\n        sys.exit({i + 1})\n"
        for i in range(20)
    )
    (pkg / "gates.py").write_text(f"import sys\n{exits}")
    keywords = ", ".join(f"k{k:02}={{i}}" for k in range(5))
    codes = "".join(f'C{i} = Code("c{i:02}", {keywords.format(i=i)})\n' for i in range(15))
    (pkg / "codes.py").write_text(f"class Code: ...\n{codes}")
    return tmp_path


def _call(root: Path, tool: str, **arguments: object) -> dict:
    _content, wire = call_tool(create_server(), tool, {"path": str(root)} | arguments)
    assert wire is not None
    report = wire.get("result", wire)
    return report.get("conventions", report)


def test_a_long_family_is_listed_in_part_and_counted_whole(tmp_path: Path):
    report = _call(_family(tmp_path), "archy_conventions")

    (base,) = report["bases"]
    assert (base["count"], len(base["members"]), base["members_omitted"]) == (30, 12, 18)
    # 29 of all 30 members end in `Error`, not 11 of the 12 listed.
    assert base["suffix_agreement"] == pytest.approx(29 / 30)
    assert "uncut" not in base


def test_gates_are_cut_to_top_n_and_the_summaries_still_cover_them_all(tmp_path: Path):
    report = _call(_family(tmp_path), "archy_conventions", top_n=5)

    assert (len(report["gates"]), report["totals"]["gates"]) == (5, 20)
    assert report["gate_codes"] == list(range(1, 21))
    assert report["gate_modules"] == ["pkg.gates"]


def test_a_larger_top_n_reaches_everything(tmp_path: Path):
    report = _call(_family(tmp_path), "archy_conventions", top_n=100)

    assert len(report["gates"]) == 20
    (base,) = report["bases"]
    assert (len(base["members"]), base["members_omitted"]) == (30, 0)


def test_the_brief_is_cut_too(tmp_path: Path):
    report = _call(_family(tmp_path), "archy_brief")

    assert len(report["gates"]) == 8
    (base,) = report["bases"]
    assert (len(base["members"]), base["members_omitted"]) == (10, 20)


def test_the_cli_lists_everything(tmp_path: Path):
    root = _family(tmp_path)

    out = CliRunner().invoke(main, ["conventions", str(root), "--format", "json"]).stdout

    report = json.loads(out)
    assert len(report["gates"]) == 20
    (base,) = report["bases"]
    assert (len(base["members"]), base["members_omitted"]) == (30, 0)


def test_a_cut_base_family_keeps_the_agreement_of_all_its_members():
    members = (*_names("A", 5), "OneError", "TwoError", "ThreeError")
    family = BaseFamily(
        base="Base",
        count=8,
        home_module="m",
        home_count=8,
        members=members,
        suffixes=_names("s", 7),
        shared_constants=tuple(
            SharedConstant(
                name=name,
                setters=2,
                values=_names("v", 9),
                distribution=tuple((v, 1) for v in _names("v", 9)),
            )
            for name in _names("C", 4)
        ),
    )

    row = family.shortened(5, 3).model_dump()

    assert row["suffix_agreement"] == family.suffix_agreement
    assert (len(row["members"]), row["members_omitted"]) == (5, 3)
    assert (len(row["suffixes"]), row["suffixes_omitted"]) == (5, 2)
    assert (len(row["shared_constants"]), row["shared_constants_omitted"]) == (3, 1)
    constant = row["shared_constants"][0]
    assert (len(constant["values"]), constant["values_omitted"]) == (5, 4)
    assert (len(constant["distribution"]), constant["distribution_omitted"]) == (5, 4)


def test_a_cut_naming_home_keeps_its_totals():
    family = NamingFamily(
        suffix="Error",
        count=7,
        home_module="m",
        home_count=7,
        modules=_names("m", 7),
        examples=("A",),
    )
    home = NamingHome(module="m", families=(family,) * 4)

    row = home.shortened(5, 3).model_dump()

    assert (row["total"], row["family_count"], row["families_omitted"]) == (28, 4, 1)
    assert len(row["families"]) == 3
    assert (len(row["families"][0]["modules"]), row["families"][0]["modules_omitted"]) == (5, 2)


def test_a_cut_surface_keeps_its_count():
    surface = SurfaceFamily(kind="mirrored", stem="X", module="m", surfaces=_names("s", 9))

    row = surface.shortened(5).model_dump()

    assert (row["surface_count"], len(row["surfaces"]), row["surfaces_omitted"]) == (9, 5, 4)


@pytest.mark.parametrize("gap", [ExportGap, DocGap])
def test_a_cut_gap_says_how_many_are_missing(gap: type[ExportGap] | type[DocGap]):
    place = {"export_module": "m"} if gap is ExportGap else {"doc_root": "docs"}
    whole = gap.model_validate(
        place
        | {"family": "F", "exported": 1, "documented": 1, "defined": 9}
        | {"missing": _names("n", 8)}
    )

    row = whole.shortened(5).model_dump()

    assert (len(row["missing"]), row["missing_omitted"]) == (5, 3)


def test_the_model_census_is_cut_and_keeps_its_dominant_base():
    census = ModelCensus(
        total_classes=9,
        value_classes=0,
        frozen_classes=0,
        base_counts=tuple((name, 1) for name in _names("B", 7)),
        config_flags=tuple((name, 1) for name in _names("f", 6)),
        tuple_fields=0,
        list_fields=0,
    )

    row = census.shortened(5).model_dump()

    assert row["dominant_base"] == "B00"
    assert (len(row["base_counts"]), row["base_counts_omitted"]) == (5, 2)
    assert (len(row["config_flags"]), row["config_flags_omitted"]) == (5, 1)


def test_registry_rows_are_cut_and_keep_every_name_unless_summarised(tmp_path: Path):
    root = _family(tmp_path)

    (full,) = _call(root, "archy_conventions")["registries"]
    (brief,) = _call(root, "archy_brief")["registries"]

    assert (len(full["keyword_defaults"]), full["keyword_defaults_omitted"]) == (3, 2)
    constant = full["keyword_defaults"][0]
    assert (len(constant["values"]), constant["values_omitted"]) == (12, 3)
    assert (len(full["literal_names"]), full["literal_names_omitted"]) == (15, 0)
    assert (len(brief["literal_names"]), brief["literal_names_omitted"]) == (6, 9)


def _gates(count: int) -> tuple[Gate, ...]:
    return tuple(
        Gate(
            module=f"m{i:02}",
            function="f",
            category="finding",
            kind="sys.exit",
            code=1,
            control="hardcoded",
            is_command=False,
        )
        for i in range(count)
    )


def _report(**sections: object) -> RankedConventions:
    census = ModelCensus(
        total_classes=0,
        value_classes=0,
        frozen_classes=0,
        base_counts=(),
        config_flags=(),
        tuple_fields=0,
        list_fields=0,
    )
    empty = RankedConventions(
        root="r",
        modules_scanned=0,
        modules_unparsed=0,
        naming=(),
        surfaces=(),
        gates=(),
        errors=(),
        models=census,
        top_n=2,
        totals={},
    )
    return empty.model_copy(update=sections)


def test_every_uncensused_section_is_cut_to_top_n():
    names = _names("n", 12)
    gap = ExportGap(export_module="m", family="F", exported=1, defined=13, missing=names)
    doc = DocGap(doc_root="d", family="F", documented=1, defined=13, missing=names)
    report = _report(gates=_gates(5), errors=_gates(5), export_gaps=(gap,) * 5, doc_gaps=(doc,) * 5)

    cut = report.bounded()

    assert (len(cut.gates), len(cut.errors)) == (2, 2)
    assert (len(cut.export_gaps), len(cut.doc_gaps)) == (2, 2)
    assert (len(cut.export_gaps[0].missing), cut.export_gaps[0].missing_omitted) == (10, 2)
    assert (len(cut.doc_gaps[0].missing), cut.doc_gaps[0].missing_omitted) == (10, 2)


def test_gate_modules_are_bounded_and_counted():
    report = _report(gates=_gates(30))

    cut = report.bounded().model_dump()

    assert (len(cut["gate_modules"]), cut["gate_modules_omitted"]) == (10, 20)
    assert report.model_dump()["gate_modules_omitted"] == 0
