"""Per-function semantic features (#242): decorators, triviality, concrete hash."""

from __future__ import annotations

from archy.complexity import (
    extract_function_features,
)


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
