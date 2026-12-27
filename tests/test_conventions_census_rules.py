"""Boundaries of the family and gate censuses that `bench/mutate.py` found unpinned."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_conventions
from tests.conventions_helpers import _families, _project


def test_registry_names_are_slugs_of_one_to_forty_characters(tmp_path: Path):
    firsts = ['""', '"x"', f'"{"y" * 40}"', f'"{"z" * 41}"', '"has space"', "7", "ANY"]
    rows = "".join(f"A{i} = Entry({first})\n" for i, first in enumerate(firsts))
    project = _project(tmp_path, {"m.py": "ANY = 1\n" + rows})
    (entry,) = compute_conventions(project).registries
    assert entry.count == len(firsts)
    assert entry.literal_names == ("x", "y" * 40)


def test_registry_keyword_defaults_read_named_literal_keywords_only(tmp_path: Path):
    row = 'Entry(level="low", size=len("a"), **{})'
    project = _project(tmp_path, {"m.py": "".join(f"{n} = {row}\n" for n in "ABC")})
    (entry,) = compute_conventions(project).registries
    assert [(c.name, c.values) for c in entry.keyword_defaults] == [("level", ("'low'",))]


def test_registry_and_naming_examples_stop_at_four(tmp_path: Path):
    source = "".join(f"{n} = Entry()\nclass {n}x{n}Rule: pass\n" for n in "ABCDE")
    report = compute_conventions(_project(tmp_path, {"m.py": source}))
    (entry,) = report.registries
    (family,) = _families(report)
    assert entry.examples == ("A", "B", "C", "D")
    assert family.count == 5
    assert family.examples == ("AxARule", "BxBRule", "CxCRule", "DxDRule")


def test_shared_constants_skip_dunders_chains_and_computed_values(tmp_path: Path):
    body = (
        '    code = 1\n    __version__ = 1\n    Base.attr = 3\n    a = b = 2\n    size = len("a")\n'
    )
    source = "class Base:\n    pass\n" + "".join(
        f"class {n}(Base):\n{body}" for n in ("One", "Two")
    )
    (family,) = compute_conventions(_project(tmp_path, {"m.py": source})).bases
    assert [c.name for c in family.shared_constants] == ["code"]


def test_helper_families_need_both_a_stem_and_a_tail(tmp_path: Path):
    source = "".join(f"def {n}(): pass\n" for n in ("alpha", "beta", "go_", "go_x", "do_a", "do_b"))
    report = compute_conventions(_project(tmp_path, {"m.py": source}))
    assert [(s.stem, s.surfaces) for s in report.surfaces if s.kind == "helper"] == [
        ("do", ("a", "b"))
    ]


def test_a_consumer_family_holds_at_most_five_modules(tmp_path: Path):
    files = {"core.py": "def five(): pass\ndef six(): pass\n"}
    for i in range(6):
        names = "five, six" if i < 5 else "six"
        files[f"user{i}.py"] = f"from pkg.core import {names}\n"
    report = compute_conventions(_project(tmp_path, files))
    consumers = {s.stem: s.surface_count for s in report.surfaces if s.kind == "consumer"}
    assert consumers == {"five": 5}


@pytest.mark.parametrize(
    ("declarations", "parameter", "flag"),
    [
        ('"--strict/--no-strict"', "strict", "--strict/--no-strict"),
        ('"--dry-run / --no-dry-run"', "dry_run", "--dry-run / --no-dry-run"),
        ('"-t", "--to", "--target"', "to", "--to"),
        ('"-V"', "v", "-V"),
        ('"--fail-under"', "fail_under", "--fail-under"),
    ],
)
def test_gate_control_uses_click_option_names(
    tmp_path: Path, declarations: str, parameter: str, flag: str
):
    source = (
        "import sys\n"
        "import click\n"
        "@click.command()\n"
        f"@click.option({declarations})\n"
        f"def check({parameter}):\n"
        f"    if {parameter}:\n"
        "        sys.exit(1)\n"
    )
    (gate,) = compute_conventions(_project(tmp_path, {"cli.py": source})).gates
    assert gate.control == f"flag:{flag}"


def test_explicit_dest_overrides_the_first_long_option_and_non_strings_are_ignored(tmp_path: Path):
    source = (
        "import sys\n"
        "import click\n"
        "NAME = 'x'\n"
        "@click.command()\n"
        '@click.option("--fail", "--fail-on-any", "failing", 3, NAME)\n'
        "def check(failing):\n"
        "    if failing:\n"
        "        sys.exit(1)\n"
    )
    (gate,) = compute_conventions(_project(tmp_path, {"cli.py": source})).gates
    assert gate.control == "flag:--fail"


def test_an_exit_in_an_except_handler_is_a_gate(tmp_path: Path):
    source = (
        "import sys\n"
        "def load(strict):\n"
        "    if strict:\n"
        "        try:\n"
        "            pass\n"
        "        except OSError:\n"
        "            sys.exit(2)\n"
    )
    (gate,) = compute_conventions(_project(tmp_path, {"cli.py": source})).gates
    assert (gate.code, gate.control) == (2, "param:strict")
