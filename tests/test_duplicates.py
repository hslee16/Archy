from __future__ import annotations

import json as _json
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import BaseModel, ValidationError

from archy.cli import main
from archy.complexity import (
    FunctionComplexity,
    FunctionFeatures,
    compute_function_complexity,
    extract_function_features,
    extract_token_bags,
)
from archy.duplicates import (
    DEFAULT_MIN_SIZE,
    DuplicateGroup,
    DuplicateMember,
    NearDuplicates,
    _all_in_tests,
    _all_trivial,
    _all_vendored,
    _any_pair_co_changes,
    _Candidate,
    _cluster_by_similarity,
    _CoChangeFloor,
    _is_exact,
    _is_vendored_path,
    _jaccard,
    _near_miss_group,
    _same_class,
    _variant_reason,
    classify_variants,
    compute_duplicates,
    compute_near_duplicates,
    demote_independent,
)
from archy.graph import Module, parse_project
from archy.parser import ParseResult
from archy.path_kinds import is_test_path

# --------------------------------------------------------------------------- #
# Shape-hash / size unit tests (on the FunctionComplexity enrichment)
# --------------------------------------------------------------------------- #


def _rows(src: bytes) -> dict[str, FunctionComplexity]:
    return {f.qualified_name: f for f in compute_function_complexity(src)}


def test_renamed_identifiers_and_literals_share_a_shape():
    a = _rows(b"def a(x):\n    y = x + 1\n    return y\n")["a"]
    b = _rows(b"def totally_different(zz):\n    w = zz + 999\n    return w\n")["totally_different"]
    assert a.shape_hash == b.shape_hash != ""
    assert a.size == b.size > 0


def test_different_operator_changes_the_shape():
    plus = _rows(b"def a(x):\n    return x + 1\n")["a"]
    minus = _rows(b"def a(x):\n    return x - 1\n")["a"]
    assert plus.shape_hash != minus.shape_hash


def test_size_counts_nodes_not_lines():
    # Same expression, reflowed across lines: shape and size must be identical.
    one_line = _rows(b"def a(xs):\n    return [x for x in xs if x]\n")["a"]
    multi_line = _rows(
        b"def a(xs):\n    return [\n        x\n        for x in xs\n        if x\n    ]\n"
    )["a"]
    assert one_line.shape_hash == multi_line.shape_hash
    assert one_line.size == multi_line.size


def test_nested_def_gets_its_own_shape_and_does_not_inflate_parent():
    src = b"def outer():\n    def inner(x):\n        return x + 1\n    return inner\n"
    rows = _rows(src)
    solo = _rows(b"def inner(x):\n    return x + 1\n")["inner"]
    # Each def's body hashes independently of its enclosing scope, so a nested
    # def matches the same function defined at module level.
    assert rows["outer.inner"].shape_hash == solo.shape_hash
    # ...and the outer body (which only calls/returns inner) differs from it.
    assert rows["outer"].shape_hash != rows["outer.inner"].shape_hash


def test_empty_body_has_no_shape():
    row = _rows(b"def a():\n    ...\n")["a"]
    # `...` is a real (tiny) body, so it hashes but stays small; a genuinely
    # empty def is impossible in Python. Assert the tiny body is well below the
    # default threshold so it is filtered downstream.
    assert row.size < 20


# --------------------------------------------------------------------------- #
# compute_duplicates clustering tests (constructed fixtures, no disk)
# --------------------------------------------------------------------------- #


def _fn(name: str, *, shape: str, size: int, line: int) -> FunctionComplexity:
    return FunctionComplexity(
        name=name.split(".")[-1],
        qualified_name=name,
        line=line,
        cyclomatic=1,
        shape_hash=shape,
        size=size,
    )


def _project(mods: dict[str, list[FunctionComplexity]]):
    modules = [
        Module(qualname=q, path=Path(f"/src/{q.replace('.', '/')}.py"), is_package=False)
        for q in mods
    ]
    parse_results = {
        q: ParseResult(imports=(), has_errors=False, functions=tuple(fns))
        for q, fns in mods.items()
    }
    return modules, parse_results


def test_clusters_matching_shapes_across_modules():
    modules, results = _project(
        {
            "pkg.a": [_fn("f", shape="H1", size=30, line=1)],
            "pkg.b": [_fn("g", shape="H1", size=30, line=5)],
        }
    )
    groups = compute_duplicates(modules, results)
    assert len(groups) == 1
    g = groups[0]
    assert g.shape_hash == "H1"
    assert g.member_count == 2
    assert g.redundancy == 30  # size * (count - 1)
    assert {m.module for m in g.members} == {"pkg.a", "pkg.b"}
    assert g.members[0].path == "/src/pkg/a.py"


def test_min_size_filters_trivial_functions():
    modules, results = _project(
        {
            "pkg.a": [_fn("f", shape="H1", size=10, line=1)],
            "pkg.b": [_fn("g", shape="H1", size=10, line=1)],
        }
    )
    assert compute_duplicates(modules, results, min_size=20) == []
    assert len(compute_duplicates(modules, results, min_size=5)) == 1


def test_singleton_shape_is_not_a_duplicate():
    modules, results = _project({"pkg.a": [_fn("f", shape="H1", size=30, line=1)]})
    assert compute_duplicates(modules, results) == []


def test_groups_ranked_by_redundancy_desc():
    modules, results = _project(
        {
            "pkg.a": [
                _fn("small1", shape="S", size=25, line=1),
                _fn("big1", shape="B", size=40, line=10),
            ],
            "pkg.b": [
                _fn("small2", shape="S", size=25, line=1),
                _fn("big2", shape="B", size=40, line=10),
            ],
        }
    )
    # min_size=20 keeps both clusters (size 25 and 40); this asserts ranking, not the floor.
    groups = compute_duplicates(modules, results, min_size=20)
    assert [g.shape_hash for g in groups] == ["B", "S"]  # 40 redundancy before 25


def test_default_min_size_is_calibrated_to_30():
    # Locked by the FP spot-check (RESEARCH_METRICS.md section 12): trivial-boilerplate
    # false positives cluster below ~30 normalized nodes.
    assert DEFAULT_MIN_SIZE == 30


def test_deterministic_under_permuted_input():
    forward = _project(
        {
            "pkg.a": [_fn("f", shape="H1", size=30, line=3)],
            "pkg.b": [_fn("g", shape="H1", size=30, line=1)],
        }
    )
    reverse = _project(
        {
            "pkg.b": [_fn("g", shape="H1", size=30, line=1)],
            "pkg.a": [_fn("f", shape="H1", size=30, line=3)],
        }
    )
    assert compute_duplicates(*forward) == compute_duplicates(*reverse)


def test_exact_members_order_by_module_then_line_then_name():
    # In pkg.a, line order and name order disagree (zeta is first by line, alpha
    # by name), so a key that compares names before lines puts alpha first.
    # Input is fed out of order so that an unsorted pass fails too.
    modules, results = _project(
        {
            "pkg.b": [_fn("g", shape="H1", size=30, line=5)],
            "pkg.a": [
                _fn("alpha", shape="H1", size=30, line=10),
                _fn("zeta", shape="H1", size=30, line=1),
            ],
        }
    )
    (group,) = compute_duplicates(modules, results)
    assert [(m.module, m.line, m.qualified_name) for m in group.members] == [
        ("pkg.a", 1, "zeta"),
        ("pkg.a", 10, "alpha"),
        ("pkg.b", 5, "g"),
    ]


def test_empty_input_yields_no_groups():
    assert compute_duplicates([], {}) == []


def test_min_members_below_2_is_rejected():
    with pytest.raises(ValueError, match="min_members must be >= 2"):
        compute_duplicates([], {}, min_members=1)


# --------------------------------------------------------------------------- #
# Semantic de-noiser signals (#242): same-class, decorators, triviality
# --------------------------------------------------------------------------- #


def _member(module: str, qualified_name: str) -> DuplicateMember:
    return DuplicateMember(module=module, qualified_name=qualified_name, path="/x.py", line=1)


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (DuplicateMember, "line"),
        (DuplicateGroup, "size"),
        (NearDuplicates, "truncated"),
        (_CoChangeFloor, "min_support"),
    ],
)
def test_the_duplicate_value_types_reject_assignment(model: type[BaseModel], field: str):
    """Frozen is the contract: a group handed to a renderer must not change under it.

    `model_construct` skips validation, so no valid payload is needed to get an instance.
    """
    instance = model.model_construct()

    with pytest.raises(ValidationError):
        setattr(instance, field, 1)


def test_same_class_true_for_methods_of_one_class():
    members = (_member("pkg.a", "Foo.bar"), _member("pkg.a", "Foo.baz"))
    assert _same_class(members) is True


def test_same_class_false_across_different_classes():
    members = (_member("pkg.a", "Foo.bar"), _member("pkg.a", "Qux.bar"))
    assert _same_class(members) is False


def test_same_class_false_for_module_level_functions():
    # Free functions have no parent class, so duplicated helpers stay primary.
    members = (_member("pkg.a", "helper"), _member("pkg.a", "helper2"))
    assert _same_class(members) is False


def test_same_class_false_across_modules():
    members = (_member("pkg.a", "Foo.bar"), _member("pkg.b", "Foo.bar"))
    assert _same_class(members) is False


def test_same_class_false_across_sibling_nested_classes():
    # Both live in `Outer`, but in different inner classes: only the last dot is dropped.
    members = (_member("pkg.a", "Outer.A.m"), _member("pkg.a", "Outer.B.m"))
    assert _same_class(members) is False
    assert _same_class((_member("pkg.a", "Outer.A.m"), _member("pkg.a", "Outer.A.n"))) is True


def _feats(*, decorators=(), trivial=False, body="x") -> FunctionFeatures:
    return FunctionFeatures(decorators=decorators, is_trivial=trivial, concrete_hash=body)


@pytest.mark.parametrize(
    ("feats", "expected"),
    [
        # one unreadable member among otherwise identical bodies is not an exact clone
        ([None, _feats()], False),
        ([_feats(), None], False),
        # no members, or none readable, is not an exact clone either
        ([], False),
        ([None], False),
        ([None, None], False),
        # identical readable bodies are exact; differing ones, or an empty hash, are not
        ([_feats(), _feats()], True),
        ([_feats(body="x"), _feats(body="y")], False),
        ([_feats(body=""), _feats(body="")], False),
    ],
)
def test_is_exact_needs_every_member_readable_and_one_non_empty_hash(feats, expected):
    assert _is_exact(feats) is expected


def test_trivial_property_members_are_classified_as_property_not_trivial():
    """The `property` signal precedes `trivial`, so the reason names the decorator."""
    group = _path_group("pkg/a.py", "pkg/b.py")
    prop = _feats(decorators=("property",), trivial=True)
    assert _variant_reason(group, [prop, prop]) == "property"
    # the same two bodies without the decorator fall through to `trivial`
    assert _variant_reason(group, [_feats(trivial=True), _feats(trivial=True)]) == "trivial"
    # a property with a real body is neither
    assert _variant_reason(group, [_feats(decorators=("property",))] * 2) is None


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


# --------------------------------------------------------------------------- #
# Path-based de-noise signals (#247): test suites, vendored / isolation dirs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "path",
    [
        "pkg/tests/test_x.py",
        "tests/helpers.py",
        "src/pkg/test/thing.py",
        "numpy/random/test_random.py",  # basename convention, not in a tests/ dir
        "pkg/conftest.py",
        "pkg/features_test.py",
    ],
)
def test_is_test_path_true(path: str):
    assert is_test_path(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "pkg/testing.py",  # 'testing' is not 'test'
        "pkg/latest.py",  # substring, not a segment / basename convention
        "src/pkg/core.py",
        "contest/a.py",
    ],
)
def test_is_test_path_false(path: str):
    assert is_test_path(path) is False


@pytest.mark.parametrize(
    "path",
    [
        "pip/_vendor/requests/api.py",
        "ansible/module_utils/basic.py",
        "pkg/third_party/lib.py",
        ".venv/lib/python3.12/site-packages/x.py",
    ],
)
def test_is_vendored_path_true(path: str):
    assert _is_vendored_path(path) is True


def test_is_vendored_path_false():
    assert _is_vendored_path("src/pkg/core.py") is False
    assert _is_vendored_path("pkg/vendor.py") is False  # 'vendor' segment != '_vendor'


def _path_group(*paths: str) -> DuplicateGroup:
    """A cluster whose members live at the given (nonexistent) paths.

    The files need not exist: the path signals are pure-path, and the
    source-reading signals abstain on unreadable files.
    """
    members = tuple(
        DuplicateMember(module=f"m{i}", qualified_name=f"m{i}.f", path=p, line=1)
        for i, p in enumerate(paths)
    )
    return DuplicateGroup(
        shape_hash="h", size=30, member_count=len(members), redundancy=30, members=members
    )


def test_all_test_members_demote_to_variant():
    group = _path_group("pkg/tests/test_a.py", "pkg/tests/test_b.py")
    [out] = classify_variants([group])
    assert out.category == "variant"
    assert out.variant_reason == "test"


def test_all_vendored_members_demote_to_variant():
    group = _path_group("ansible/module_utils/a.py", "ansible/module_utils/b.py")
    [out] = classify_variants([group])
    assert out.category == "variant"
    assert out.variant_reason == "vendored"


@pytest.mark.parametrize(
    "marker,signal,reason",
    [
        ("tests", _all_in_tests, "test"),
        ("test", _all_in_tests, "test"),
        ("third_party", _all_vendored, "vendored"),
        ("site-packages", _all_vendored, "vendored"),
        ("_vendor", _all_vendored, "vendored"),
        ("vendored", _all_vendored, "vendored"),
        ("module_utils", _all_vendored, "vendored"),
    ],
)
def test_variant_path_signals_use_project_relative_paths(tmp_path: Path, marker, signal, reason):
    root = tmp_path / marker / "myproj"
    source = str(root / "app" / "a.py")
    marked = str(root / marker / "b.py")
    plain = _path_group(source, str(root / "app" / "b.py"))
    isolated = _path_group(str(root / marker / "a.py"), marked)
    mixed = _path_group(source, marked)
    outside = _path_group(str(tmp_path / marker / "other" / "a.py"), marked)
    assert signal(plain, [], [], root) is False
    assert signal(isolated, [], [], root) is True
    assert signal(mixed, [], [], root) is False
    assert signal(outside, [], [], root) is True
    [out] = classify_variants([plain], root=root)
    assert out.category == "duplicate"
    assert out.variant_reason is None
    assert out.members == plain.members
    [demoted] = classify_variants([isolated], root=root)
    assert demoted.category == "variant"
    assert demoted.variant_reason == reason


def test_cross_tier_test_and_source_stays_primary():
    # One test member sharing a body with real source is a genuine finding, not
    # scaffolding: it must not be demoted.
    group = _path_group("pkg/tests/test_a.py", "pkg/core.py")
    [out] = classify_variants([group])
    assert out.category == "duplicate"
    assert out.variant_reason is None


def test_vendored_takes_precedence_over_test():
    # A cluster that is both all-vendored and all-test reports the stronger
    # (vendored) intent; either way it is demoted.
    group = _path_group("pip/_vendor/tests/test_a.py", "pip/_vendor/tests/test_b.py")
    [out] = classify_variants([group])
    assert out.variant_reason == "vendored"


def test_demoted_test_cluster_still_flagged_exact(tmp_path: Path):
    # A byte-identical clone that lives wholly in test files is demoted as
    # `test`, but `exact` is still computed so the reader sees it is copy-paste.
    pkg = _make_pkg(tmp_path)
    tests = pkg / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")

    (tests / "test_a.py").write_text(_COLLECT_BODY.format(n="alpha"))
    (tests / "test_b.py").write_text(_COLLECT_BODY.format(n="beta"))
    modules, results = parse_project(tmp_path)
    [out] = classify_variants(compute_duplicates(modules, results, min_size=5))
    assert out.category == "variant"
    assert out.variant_reason == "test"
    assert out.exact is True


# --------------------------------------------------------------------------- #
# Co-change demotion (#242): demote copies that never co-change in git
# --------------------------------------------------------------------------- #


def _primary(*paths: str) -> DuplicateGroup:
    """A primary-tier cluster with members at the given paths (co-change input)."""
    return _path_group(*paths).model_copy(update={"category": "duplicate"})


def test_independent_cluster_demotes_when_files_never_co_change():
    group = _primary("/a.py", "/b.py")
    # both files actively maintained (>= min_evidence) but no shared commits
    counts = {"/a.py": 20, "/b.py": 20}
    [out] = demote_independent(
        [group], counts=counts, pair_support={}, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "variant"
    assert out.variant_reason == "independent"


def test_co_changing_cluster_stays_primary():
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 20, "/b.py": 20}
    pair = {("/a.py", "/b.py"): 12}  # confidence 12/20 = 0.6 >= 0.3, support 12 >= 3
    [out] = demote_independent(
        [group], counts=counts, pair_support=pair, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "duplicate"
    assert out.variant_reason is None


def test_evidence_guard_blocks_demotion_for_rarely_touched_file():
    # /b.py has too little history to conclude "deliberately independent";
    # absence of co-change is lack of data, so the cluster stays primary.
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 20, "/b.py": 2}  # /b.py below min_evidence=5
    [out] = demote_independent(
        [group], counts=counts, pair_support={}, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "duplicate"


def test_evidence_floor_is_inclusive_and_independent_of_min_support():
    # /b.py has exactly min_evidence (5) commits: enough history, so it demotes.
    # A file with 4 commits clears min_support (3) but not min_evidence (5): it stays.
    group = _primary("/a.py", "/b.py")
    kwargs = {"pair_support": {}, "min_support": 3, "min_confidence": 0.3, "min_evidence": 5}
    [at_floor] = demote_independent([group], counts={"/a.py": 20, "/b.py": 5}, **kwargs)
    [below] = demote_independent([group], counts={"/a.py": 20, "/b.py": 4}, **kwargs)
    assert at_floor.variant_reason == "independent"
    assert below.category == "duplicate"


def test_functions_with_an_empty_shape_hash_are_never_clustered():
    modules, results = _project(
        {
            "pkg.a": [_fn("f", shape="", size=30, line=1)],
            "pkg.b": [_fn("g", shape="", size=30, line=5)],
        }
    )
    assert compute_duplicates(modules, results, min_size=30) == []


def test_same_file_cluster_is_untouched():
    # Both members in one file -> co-change can't distinguish them; abstain
    # (same_class already covers this case).
    group = _primary("/a.py", "/a.py")
    [out] = demote_independent(
        [group], counts={"/a.py": 20}, pair_support={}, min_support=3, min_confidence=0.3
    )
    assert out.category == "duplicate"


def test_already_variant_cluster_keeps_its_reason():
    variant = _path_group("/a.py", "/b.py").model_copy(
        update={"category": "variant", "variant_reason": "same_class"}
    )
    [out] = demote_independent([variant], counts={"/a.py": 20, "/b.py": 20}, pair_support={})
    assert out.category == "variant"
    assert out.variant_reason == "same_class"  # not overwritten by "independent"


def test_low_confidence_co_change_still_demotes():
    # They share a few commits but well below min_confidence -> still independent.
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 100, "/b.py": 100}
    pair = {("/a.py", "/b.py"): 5}  # confidence 5/100 = 0.05 < 0.3
    [out] = demote_independent(
        [group], counts=counts, pair_support=pair, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.variant_reason == "independent"


@pytest.mark.parametrize(
    ("count_a", "count_b", "support", "category"),
    [
        # support at the floor (3) with confidence exactly 0.3 (3/10): they co-change, so it stays
        (10, 10, 3, "duplicate"),
        # one commit under the support floor, confidence 0.2: independent
        (10, 10, 2, "variant"),
        # support at the floor but confidence 3/11 = 0.27, just under 0.3: independent
        (11, 11, 3, "variant"),
        # every commit shared (confidence 1.0): co-change, so it stays
        (10, 10, 10, "duplicate"),
        # evidence exactly at the floor (5) and no shared commits: enough history to demote
        (5, 5, 0, "variant"),
        # one commit under the evidence floor: absence of co-change is lack of data, so it stays
        (5, 4, 0, "duplicate"),
    ],
)
def test_default_co_change_floors_decide_at_their_boundaries(count_a, count_b, support, category):
    """Pin the shipped defaults (support 3, confidence 0.3, evidence 5), which the tests above
    override with explicit values. Each row sits on one side of one floor, so moving a default
    or flipping an inclusive comparison to a strict one changes a row's category."""
    group = _primary("/a.py", "/b.py")
    pair = {("/a.py", "/b.py"): support} if support else {}
    [out] = demote_independent(
        [group], counts={"/a.py": count_a, "/b.py": count_b}, pair_support=pair
    )
    assert out.category == category


def _feat(src: bytes, line: int = 1):
    return extract_function_features(src)[line]


def test_features_capture_decorators():
    src = b"import typing\n\n@typing.overload\ndef f(x): ...\n"
    assert _feat(src, line=4).decorators == ("typing.overload",)


def test_features_strip_call_decorator_args():
    src = b"@app.get('/x')\ndef f():\n    return 1\n"
    assert _feat(src, line=2).decorators == ("app.get",)


def test_is_trivial_true_for_pure_assignment_and_getter():
    assign = _feat(b"def __init__(self, x, y):\n    self.x = x\n    self.y = y\n")
    getter = _feat(b"def val(self):\n    return self._val\n")
    assert assign.is_trivial and getter.is_trivial


def test_is_trivial_false_for_call_or_branch():
    call = _feat(b"def f(self):\n    return self._d.get('k')\n")
    branch = _feat(b"def f(self, x):\n    if x:\n        return 1\n    return 0\n")
    assert not call.is_trivial and not branch.is_trivial


def test_concrete_hash_identical_bodies_match_differ_by_literal_do_not():
    # Same body (name differs only in the def line) -> same concrete hash.
    a = _feat(b"def a(x):\n    return x + 1\n")
    b = _feat(b"def totally_other(x):\n    return x + 1\n")
    assert a.concrete_hash == b.concrete_hash != ""
    # Differ by a literal constant -> same shape, different concrete hash.
    c = _feat(b"def a(x):\n    return x + 2\n")
    assert c.concrete_hash != a.concrete_hash


def test_exact_marks_byte_identical_not_parameterized(tmp_path: Path):
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_COLLECT_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_COLLECT_BODY.format(n="beta"))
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


def _dup_body(name: str) -> str:
    # A body large enough to clear a small --min-nodes floor.
    return (
        f"def {name}(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item > 0:\n"
        "            total = total + item\n"
        "    return total\n"
    )


def _make_pkg(root: Path) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    return pkg


def _make_project(root: Path) -> None:
    pkg = _make_pkg(root)
    (pkg / "a.py").write_text(_dup_body("alpha"))
    (pkg / "b.py").write_text(_dup_body("beta"))  # same shape, different name


def test_cli_duplicates_text_smoke(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(main, ["duplicates", str(tmp_path), "--min-nodes", "5"])
    assert result.exit_code == 0, result.output
    assert "pkg.a" in result.output and "pkg.b" in result.output
    # alpha/beta have byte-identical bodies -> the exact (Type-1) tier.
    assert "exact duplicate(s)" in result.output


def test_cli_duplicates_json(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    # alpha/beta are cross-module (pkg.a, pkg.b) with a branch -> primary tier.
    assert payload["total"] == 1
    assert payload["variant_total"] == 0
    assert payload["exact_total"] == 1  # byte-identical bodies
    assert payload["note"] is None
    group = payload["duplicates"][0]
    assert group["member_count"] == 2
    assert group["category"] == "duplicate"
    assert group["exact"] is True
    assert {m["module"] for m in group["members"]} == {"pkg.a", "pkg.b"}


def test_cli_duplicates_empty_has_note(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5000", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["total"] == 0
    assert payload["duplicates"] == []
    assert "lower --min-nodes" in payload["note"]


def _make_variant_project(root: Path) -> None:
    # One class with two shape-equal methods (same-class variant), plus a
    # cross-module real duplicate, so the two tiers are both populated.
    pkg = _make_pkg(root)
    # Non-trivial (a call) so `same_class` is the firing signal, not `trivial`.
    (pkg / "shapes.py").write_text(
        "class Point:\n"
        "    def scale_x(self, f):\n"
        "        v = round(self.x * f)\n"
        "        self.x = v + 1\n"
        "        return self.x\n"
        "    def scale_y(self, f):\n"
        "        v = round(self.y * f)\n"
        "        self.y = v + 1\n"
        "        return self.y\n"
    )
    real = (
        "def collect(items):\n"
        "    out = []\n"
        "    for it in items:\n"
        "        if it > 0:\n"
        "            out.append(it + 1)\n"
        "    return out\n"
    )
    (pkg / "a.py").write_text(real)
    (pkg / "b.py").write_text(real.replace("collect", "gather"))


def test_cli_duplicates_two_tiers(tmp_path: Path):
    _make_variant_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    # cross-module collect/gather -> primary; Point.scale_x/scale_y -> variant.
    dup_names = {m["qualified_name"] for g in payload["duplicates"] for m in g["members"]}
    var = payload["variants"]
    assert dup_names == {"collect", "gather"}
    assert len(var) == 1
    assert var[0]["variant_reason"] == "same_class"
    assert {m["qualified_name"] for m in var[0]["members"]} == {
        "Point.scale_x",
        "Point.scale_y",
    }


def test_cli_duplicates_rejects_bad_flags(tmp_path: Path):
    _make_project(tmp_path)
    assert (
        CliRunner().invoke(main, ["duplicates", str(tmp_path), "--min-nodes", "0"]).exit_code != 0
    )
    members = CliRunner().invoke(main, ["duplicates", str(tmp_path), "--members", "1"])
    assert members.exit_code != 0
    assert "--members must be >= 2; got 1" in members.output  # the clean error, not a traceback


def test_cli_duplicates_isinstance_check():
    # Guards the public type name the MCP follow-up (PR2) will import.
    assert issubclass(DuplicateGroup, BaseModel)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_cli_duplicates_co_change_demotes_independent_copies(tmp_path: Path):
    # pkg.a and pkg.b hold the same duplicated body but are committed in
    # SEPARATE commits (never together) with enough history to clear the
    # evidence guard -> --co-change demotes them as `independent`.
    _make_project(tmp_path)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@t.t")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    for i in range(6):  # 6 separate edits each, never co-changing
        (tmp_path / "pkg" / "a.py").write_text(_dup_body("alpha") + f"# a{i}\n")
        _git(tmp_path, "commit", "-q", "-am", f"a{i}")
        (tmp_path / "pkg" / "b.py").write_text(_dup_body("beta") + f"# b{i}\n")
        _git(tmp_path, "commit", "-q", "-am", f"b{i}")

    def primary_total(*flags: str) -> dict:
        result = CliRunner().invoke(
            main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json", *flags]
        )
        assert result.exit_code == 0, result.output
        return _json.loads(result.output)

    on = primary_total("--co-change")
    off = primary_total("--no-co-change")
    # --no-co-change keeps the cross-module pair primary; --co-change demotes it.
    assert off["total"] == 1 and off["variant_total"] == 0
    assert on["total"] == 0 and on["variant_total"] == 1
    assert on["variants"][0]["variant_reason"] == "independent"


def test_cli_duplicates_co_change_on_non_git_is_noop(tmp_path: Path):
    # Default --co-change on a non-git tree is best-effort: no crash, no demotion.
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    assert _json.loads(result.output)["total"] == 1  # unchanged from git-free behavior


# --------------------------------------------------------------------------- #
# Type-3 near-miss: token-multiset overlap (#246)
# --------------------------------------------------------------------------- #


def test_jaccard_multiset_math():
    assert _jaccard(Counter("aabbc"), Counter("aabbc")) == 1.0
    # inter = min per token = a:2,b:1 -> 3; union = max = a:2,b:2,c:1 -> 5
    assert _jaccard(Counter("aab"), Counter("abbc")) == pytest.approx(2 / 5)
    assert _jaccard(Counter(), Counter()) == 0.0


def test_extract_token_bags_folds_like_shape_hash():
    # A rename + literal change (Type-2) must yield the IDENTICAL bag: the bag
    # reuses shape-hash's identifier/literal folding.
    seed = b"def f(xs):\n    t = 0\n    for x in xs:\n        t = t + x\n    return t\n"
    t2 = b"def g(ys):\n    s = 9\n    for y in ys:\n        s = s + y\n    return s\n"
    assert extract_token_bags(seed)[1] == extract_token_bags(t2)[1]


_COLLECT_BODY = (
    "def {n}(xs):\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n"
)
_NEAR_BODY = (
    "def {n}(items):\n"
    "    total = 0\n"
    "    kept = []\n"
    "    for it in items:\n"
    "        if it > 0:\n"
    "            total = total + it\n"
    "            kept.append(it)\n"
    "    return total, kept\n"
)


def _near_variant(name: str, *, after: str = "kept = []", insert: str = "seen = set()") -> str:
    """`_NEAR_BODY` with one statement inserted: a Type-3 clone with its own shape_hash."""
    return _NEAR_BODY.format(n=name).replace(f"    {after}\n", f"    {after}\n    {insert}\n")


def test_near_miss_clusters_gapped_clone(tmp_path: Path):
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    # beta = alpha + one inserted statement -> different shape_hash (Type-3).
    (pkg / "b.py").write_text(_near_variant("beta"))
    modules, results = parse_project(tmp_path)
    assert compute_duplicates(modules, results, min_size=10) == []  # shapes differ
    near = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups
    assert len(near) == 1
    g = near[0]
    assert g.category == "near_miss"
    # beta's token bag is alpha's 52 tokens plus the 9 the inserted statement
    # folds to, and a multiset superset makes the intersection alpha's bag and
    # the union beta's, so Jaccard is 52 / 61. Pinned, because `>= 0.8` is what
    # `min_similarity=0.8` already guarantees about every group the scan can
    # return: a containment score would read 1.0 here and still pass (#440).
    assert g.similarity == pytest.approx(52 / 61)
    assert {m.qualified_name for m in g.members} == {"alpha", "beta"}


_LOOP = (
    "    for it in items:\n"
    "        if it > 0:\n"
    "            total = total + it\n"
    "            kept.append(it)\n"
)


def _big_near_body(name: str, extra: str = "") -> str:
    """A function of six `_LOOP`s, so it is much larger than `_NEAR_BODY`."""
    head = f"def {name}(items):\n    total = 0\n    kept = []\n"
    return head + _LOOP * 6 + extra + "    return total, kept\n"


def test_near_miss_groups_rank_by_similarity_before_size(tmp_path: Path):
    """The more similar pair ranks first even though the other pair is four times the size.

    Pair A is `_NEAR_BODY` plus one inserted statement (Jaccard 52/61 = 0.852, redundancy 61).
    Pair B is a much larger function plus five inserted statements, so it is the less similar
    pair (0.838) and the bigger one (redundancy 259). Sorting by redundancy would put B first.
    """
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="a_one"))
    (pkg / "b.py").write_text(_near_variant("a_two"))
    extra = (
        "    seen = set()\n"
        "    seen.add(total)\n"
        "    count = len(seen)\n"
        "    other = [count]\n"
        "    more = other\n"
    )
    (pkg / "c.py").write_text(_big_near_body("b_one"))
    (pkg / "d.py").write_text(_big_near_body("b_two", extra))
    modules, results = parse_project(tmp_path)

    groups = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups

    # the fixture reaches the branch: similarity and size disagree about the order
    by_name = {g.members[0].qualified_name: g for g in groups}
    sim_a, sim_b = by_name["a_one"].similarity, by_name["b_one"].similarity
    assert sim_a is not None
    assert sim_b is not None
    assert sim_a > sim_b
    assert by_name["a_one"].redundancy < by_name["b_one"].redundancy
    assert [g.members[0].qualified_name for g in groups] == ["a_one", "b_one"]
    assert by_name["a_one"].similarity == pytest.approx(52 / 61)
    # a near-miss is never byte-identical, and `_near_miss_group` never sets the flag
    assert [g.exact for g in groups] == [False, False]


def test_near_miss_members_order_by_module_then_line_then_name(tmp_path: Path):
    """Same order as the exact pass: module, then line, then name.

    pkg.a holds zeta (line 1) and alpha (line 10), so line order and name order
    disagree; pkg.b sorts after both. Each function is a distinct one-statement
    variant of `_NEAR_BODY`, so all three shapes are singletons and the exact
    pass cannot claim them.
    """
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="zeta") + "\n" + _near_variant("alpha"))
    (pkg / "b.py").write_text(_near_variant("beta", after="total = 0", insert="count = 1"))
    modules, results = parse_project(tmp_path)
    assert compute_duplicates(modules, results, min_size=10) == []
    (group,) = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups
    assert [(m.module, m.line, m.qualified_name) for m in group.members] == [
        ("pkg.a", 1, "zeta"),
        ("pkg.a", 10, "alpha"),
        ("pkg.b", 1, "beta"),
    ]


def test_near_miss_excludes_unrelated(tmp_path: Path):
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(
        "def gamma(text):\n"
        "    parts = text.split(',')\n"
        "    out = {}\n"
        "    for p in parts:\n"
        "        k, v = p.split('=')\n"
        "        out[k] = v.strip()\n"
        "    return out\n"
    )
    modules, results = parse_project(tmp_path)
    assert compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups == ()


def test_near_miss_excludes_exact_clustered(tmp_path: Path):
    # Two byte-identical bodies share a shape_hash (an exact cluster), so they
    # are NOT singletons -> the near-miss pass leaves them to the exact tier.
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_NEAR_BODY.format(n="beta"))
    modules, results = parse_project(tmp_path)
    assert len(compute_duplicates(modules, results, min_size=10)) == 1  # exact cluster
    assert compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups == ()


def test_cli_duplicates_near_miss_json(tmp_path: Path):
    pkg = _make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_near_variant("beta"))
    result = CliRunner().invoke(
        main,
        ["duplicates", str(tmp_path), "--min-nodes", "10", "--near-miss", "--format", "json"],
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["near_total"] == 1
    assert payload["near_miss"][0]["category"] == "near_miss"
    # Off by default: no --near-miss key populated.
    off = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "10", "--format", "json"]
    )
    assert _json.loads(off.output)["near_total"] == 0


# --------------------------------------------------------------------------- #
# Near-miss clustering and the variant signals, on hand-made inputs
# --------------------------------------------------------------------------- #


def _cand(qual: str, size: int, bag: dict[str, int]):

    return _Candidate(
        qual, f"{qual}.py", _fn(qual, shape=f"s-{qual}", size=size, line=1), Counter(bag)
    )


def test_a_pair_exactly_at_the_floor_joins_when_its_size_is_exactly_the_band_limit():
    """Jaccard 10/20 is 0.5, and size 20 is exactly size 10 / 0.5: both edges are inclusive."""

    items = [_cand("a", 10, {"x": 10}), _cand("b", 20, {"x": 10, "y": 10})]

    components, weights, truncated = _cluster_by_similarity(items, 0.5, 100)

    assert not truncated
    assert sorted(len(c) for c in components.values()) == [2]
    assert list(weights.values()) == [0.5]


def test_the_comparison_budget_stops_at_exactly_max_comparisons_and_warns():

    same = {"x": 10}
    items = [_cand("a", 10, same), _cand("b", 10, same), _cand("c", 10, same)]

    with pytest.warns(UserWarning, match="token-comparison budget"):
        _components, weights, truncated = _cluster_by_similarity(items, 0.5, 1)

    assert truncated
    assert len(weights) == 1  # a-b was compared; a-c and b-c were not


def test_a_near_miss_group_reports_its_weakest_edge_and_its_median_size():

    items = [_cand("a", 10, {"x": 1}), _cand("b", 12, {"x": 1}), _cand("c", 14, {"x": 1})]
    edges = {frozenset({0, 1}): 0.9, frozenset({1, 2}): 0.6}

    group = _near_miss_group(items, [0, 1, 2], edges, 0.5)

    assert group.similarity == 0.6
    assert group.size == 12
    assert group.member_count == 3
    assert group.redundancy == 12 * 2


def test_a_two_member_near_miss_group_ranks_by_its_larger_member():
    """With two members the median index is 1, so the group is as big as the larger one."""
    items = [_cand("a", 10, {"x": 1}), _cand("b", 14, {"x": 1})]

    group = _near_miss_group(items, [0, 1], {frozenset({0, 1}): 0.9}, 0.5)

    assert group.size == 14
    assert group.redundancy == 14


def test_variant_signals_apply_in_their_documented_order_and_abstain_without_evidence():

    both_vendored_and_test = _path_group("tests/vendored/a.py", "tests/vendored/b.py")
    plain_pair = _path_group("pkg/a.py", "pkg/b.py")

    assert _variant_reason(both_vendored_and_test, [None, None]) == "vendored"
    assert _variant_reason(_path_group("tests/a.py", "tests/b.py"), []) == "test"
    assert _variant_reason(plain_pair, [None, None]) is None
    assert _all_trivial(plain_pair, [None], []) is False


def test_co_change_abstains_for_files_with_no_commit_history_instead_of_dividing_by_zero():

    assert _any_pair_co_changes(["a.py", "b.py"], {}, {("a.py", "b.py"): 5}, (1, 0.5)) is False
    assert _any_pair_co_changes(
        ["a.py", "b.py"], {"a.py": 4, "b.py": 4}, {("a.py", "b.py"): 4}, (1, 0.5)
    )
