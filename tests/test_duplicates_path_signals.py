"""Path-based de-noise signals (#247): test suites, vendored and isolation dirs."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.duplicates import (
    _all_in_tests,
    _all_trivial,
    _all_vendored,
    _is_vendored_path,
    _variant_reason,
    classify_variants,
    demote_independent,
)
from archy.path_kinds import is_test_path
from tests.duplicates_helpers import path_group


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


def test_all_test_members_demote_to_variant():
    group = path_group("pkg/tests/test_a.py", "pkg/tests/test_b.py")
    [out] = classify_variants([group])
    assert out.category == "variant"
    assert out.variant_reason == "test"


def test_all_vendored_members_demote_to_variant():
    group = path_group("ansible/module_utils/a.py", "ansible/module_utils/b.py")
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
    plain = path_group(source, str(root / "app" / "b.py"))
    isolated = path_group(str(root / marker / "a.py"), marked)
    mixed = path_group(source, marked)
    outside = path_group(str(tmp_path / marker / "other" / "a.py"), marked)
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
    group = path_group("pkg/tests/test_a.py", "pkg/core.py")
    [out] = classify_variants([group])
    assert out.category == "duplicate"
    assert out.variant_reason is None


def test_vendored_takes_precedence_over_test():
    # A cluster that is both all-vendored and all-test reports the stronger
    # (vendored) intent; either way it is demoted.
    group = path_group("pip/_vendor/tests/test_a.py", "pip/_vendor/tests/test_b.py")
    [out] = classify_variants([group])
    assert out.variant_reason == "vendored"


def test_already_variant_cluster_keeps_its_reason():
    variant = path_group("/a.py", "/b.py").model_copy(
        update={"category": "variant", "variant_reason": "same_class"}
    )
    [out] = demote_independent([variant], counts={"/a.py": 20, "/b.py": 20}, pair_support={})
    assert out.category == "variant"
    assert out.variant_reason == "same_class"  # not overwritten by "independent"


def test_variant_signals_apply_in_their_documented_order_and_abstain_without_evidence():

    both_vendored_and_test = path_group("tests/vendored/a.py", "tests/vendored/b.py")
    plain_pair = path_group("pkg/a.py", "pkg/b.py")

    assert _variant_reason(both_vendored_and_test, [None, None]) == "vendored"
    assert _variant_reason(path_group("tests/a.py", "tests/b.py"), []) == "test"
    assert _variant_reason(plain_pair, [None, None]) is None
    assert _all_trivial(plain_pair, [None], []) is False
