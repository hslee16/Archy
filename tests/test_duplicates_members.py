"""The duplicate value types and what is read off their members: frozen, same class, exact."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from archy.duplicates import (
    DuplicateGroup,
    DuplicateMember,
    NearDuplicates,
    _CoChangeFloor,
    _is_exact,
    _same_class,
)
from tests.duplicates_helpers import make_feats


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


@pytest.mark.parametrize(
    ("feats", "expected"),
    [
        # one unreadable member among otherwise identical bodies is not an exact clone
        ([None, make_feats()], False),
        ([make_feats(), None], False),
        # no members, or none readable, is not an exact clone either
        ([], False),
        ([None], False),
        ([None, None], False),
        # identical readable bodies are exact; differing ones, or an empty hash, are not
        ([make_feats(), make_feats()], True),
        ([make_feats(body="x"), make_feats(body="y")], False),
        ([make_feats(body=""), make_feats(body="")], False),
    ],
)
def test_is_exact_needs_every_member_readable_and_one_non_empty_hash(feats, expected):
    assert _is_exact(feats) is expected
