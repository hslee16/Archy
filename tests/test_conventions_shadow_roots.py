"""`_shadow_roots` pinned on each of its four rules (#889).

Every expectation is worked by hand in the test's docstring, and each fixture
first asserts it reaches the branch it is about, so a test that passes cannot
be passing for a different reason.
"""

from __future__ import annotations

from archy.conventions_collect import (
    _inner_names_by_prefix,
    _names_outside_prefix,
    _shadow_roots,
)

PARENT = [f"pkg.m{i}" for i in range(10)]


def test_half_the_names_restated_is_a_shadow_at_the_ratio():
    """`pkg.v1` holds 10 names, 5 of them (m0..m4) also under `pkg`: 5/10 = 0.5.

    The ratio is `>=` 0.5, so exactly half is a shadow; `>` would miss it.
    The package `pkg.v1` itself is listed, as a real tree lists it: a name
    only two deep must not land in any prefix's inner set (it would make
    the denominator 11 and the ratio 5/11).
    """
    restated = [f"pkg.v1.m{i}" for i in range(5)]
    new = [f"pkg.v1.x{i}" for i in range(5)]
    names = ["pkg", "pkg.v1", *PARENT, *restated, *new]
    inner = _inner_names_by_prefix(names)
    assert set(inner) == {"pkg.v1"}
    assert len(inner["pkg.v1"] & _names_outside_prefix("pkg.v1", names)) == 5
    assert _shadow_roots(names) == frozenset({"pkg.v1"})


def test_one_restated_name_fewer_is_not_a_shadow():
    """Comparison case: 4 of the same 10 restated, 4/10 = 0.4 < 0.5."""
    restated = [f"pkg.v1.m{i}" for i in range(4)]
    new = [f"pkg.v1.x{i}" for i in range(6)]
    names = ["pkg", "pkg.v1", *PARENT, *restated, *new]
    inner = _inner_names_by_prefix(names)["pkg.v1"]
    assert len(inner) == 10
    assert len(inner & _names_outside_prefix("pkg.v1", names)) == 4
    assert _shadow_roots(names) == frozenset()


def test_a_subpackage_below_min_modules_is_never_a_shadow():
    """`pkg.compat` restates all 4 of its names (ratio 1.0) but has 4 < 5."""
    names = [*PARENT, *(f"pkg.compat.m{i}" for i in range(4))]
    assert _inner_names_by_prefix(names)["pkg.compat"] == {"m0", "m1", "m2", "m3"}
    assert _shadow_roots(names) == frozenset()
    assert _shadow_roots(names, min_modules=4) == frozenset({"pkg.compat"})


def test_names_under_the_prefix_do_not_count_as_outside_it():
    """`pkg.sub` holds a..e and a nested `sub` with a..e: inner is 10 names.

    Nothing outside `pkg.sub` restates them, so the overlap is 0. Counting the
    prefix's own names as outside would match the nested `sub.a`..`sub.e`
    against `pkg.sub.a`..`e` stripped to the root, 5/10, and call it a shadow.
    """
    own = [f"pkg.sub.{c}" for c in "abcde"]
    nested = [f"pkg.sub.sub.{c}" for c in "abcde"]
    names = ["pkg", "pkg.sub", *own, *nested]
    assert _names_outside_prefix("pkg.sub", names) == {"sub"}
    assert _shadow_roots(names) == frozenset()


def test_a_sibling_top_level_package_is_not_outside_the_prefix():
    """`lib.m0..m9` share the leaf names of `pkg.v1.m0..m9` but not the root.

    `lib` and `pkg` are the same length on purpose, so a slice that ignored
    the root would strip both to `m0`.. and find 10 of 10.
    """
    names = [*(f"pkg.v1.m{i}" for i in range(10)), *(f"lib.m{i}" for i in range(10))]
    assert _names_outside_prefix("pkg.v1", names) == set()
    assert _shadow_roots(names) == frozenset()
