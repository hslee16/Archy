"""Semantic variant signals (#242): property, overload, unreadable members and exactness."""

from __future__ import annotations

from pathlib import Path

from archy.duplicates import (
    DuplicateGroup,
    DuplicateMember,
    _variant_reason,
    classify_variants,
    compute_duplicates,
)
from archy.graph import parse_project
from tests.duplicates_helpers import COLLECT_BODY, make_feats, make_pkg, path_group


def test_trivial_property_members_are_classified_as_property_not_trivial():
    """The `property` signal precedes `trivial`, so the reason names the decorator."""
    group = path_group("pkg/a.py", "pkg/b.py")
    prop = make_feats(decorators=("property",), trivial=True)
    assert _variant_reason(group, [prop, prop]) == "property"
    # the same two bodies without the decorator fall through to `trivial`
    assert _variant_reason(group, [make_feats(trivial=True), make_feats(trivial=True)]) == "trivial"
    # a property with a real body is neither
    assert _variant_reason(group, [make_feats(decorators=("property",))] * 2) is None


def test_classify_variants_overload_reason(tmp_path: Path):
    # @overload stubs cluster by shape but are type surface, not duplication.
    # Precedence: overload wins even though the bodies are also trivial.
    # The `line=` args on the members below must be the `def` lines: a=3, b=6.
    src = tmp_path / "m.py"
    src.write_text(
        "from typing import overload\n"
        "@overload\n"
        "def a(x):\n    return x\n"
        "@overload\n"
        "def b(x):\n    return x\n"
    )
    members = (
        DuplicateMember(module="m", qualified_name="a", path=str(src), line=3),
        DuplicateMember(module="m", qualified_name="b", path=str(src), line=6),
    )
    group = DuplicateGroup(shape_hash="h", size=10, member_count=2, redundancy=10, members=members)
    [out] = classify_variants([group])
    assert out.variant_reason == "overload"
    assert out.category == "variant"


def test_classify_variants_unreadable_member_abstains(tmp_path: Path):
    # A cross-module cluster whose files cannot be read stays a plain duplicate.
    members = (
        DuplicateMember(module="a", qualified_name="f", path="/does/not/exist.py", line=1),
        DuplicateMember(module="b", qualified_name="g", path="/also/missing.py", line=1),
    )
    group = DuplicateGroup(shape_hash="h", size=10, member_count=2, redundancy=10, members=members)
    [out] = classify_variants([group])
    assert out.category == "duplicate"
    assert out.variant_reason is None


def test_demoted_test_cluster_still_flagged_exact(tmp_path: Path):
    # A byte-identical clone that lives wholly in test files is demoted as
    # `test`, but `exact` is still computed so the reader sees it is copy-paste.
    pkg = make_pkg(tmp_path)
    tests = pkg / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")

    (tests / "test_a.py").write_text(COLLECT_BODY.format(n="alpha"))
    (tests / "test_b.py").write_text(COLLECT_BODY.format(n="beta"))
    modules, results = parse_project(tmp_path)
    [out] = classify_variants(compute_duplicates(modules, results, min_size=5))
    assert out.category == "variant"
    assert out.variant_reason == "test"
    assert out.exact is True


def test_exact_marks_byte_identical_not_parameterized(tmp_path: Path):
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(COLLECT_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(COLLECT_BODY.format(n="beta"))
    param = "def {n}(xs):\n    t = 0\n    for x in xs:\n        t = t + {k}\n    return t\n"
    (pkg / "c.py").write_text(param.format(n="gamma", k="1"))  # same shape,
    (pkg / "d.py").write_text(param.format(n="delta", k="9"))  # differ by a literal
    modules, results = parse_project(tmp_path)
    groups = {
        frozenset(m.qualified_name for m in g.members): g
        for g in classify_variants(compute_duplicates(modules, results, min_size=5))
    }
    assert groups[frozenset({"alpha", "beta"})].exact is True
    assert groups[frozenset({"gamma", "delta"})].exact is False
