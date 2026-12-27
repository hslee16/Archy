"""The harness of `bench/mutate.py` (#894): what it counts as a catch, a test file, a constant."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _mutants  # ty: ignore[unresolved-import]  (added to sys.path above)
import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)


def _exits(code: int, said: str = "") -> list[str]:
    return [sys.executable, "-c", f"import sys; print({said!r}); sys.exit({code})"]


@pytest.mark.parametrize(
    ("said", "code", "verdict"),
    [
        ("1 failed, 7 passed in 0.31s", 1, "fail"),
        ("1 error in 0.10s", 2, "fail"),
        ("8 passed in 1.20s", 0, "pass"),
        # `uv` failing before pytest starts is not a mutant being caught.
        ("error: failed to build the environment", 1, "exit 1"),
        ("", 2, "exit 2"),
        ("no tests ran in 0.01s", 5, "exit 5"),
    ],
)
def test_a_run_without_pytests_closing_line_is_not_a_catch(said: str, code: int, verdict: str):
    assert mutate.run_capturing(_exits(code, said), 30)[0] == verdict


def test_only_a_collectable_test_file_under_tests_counts_as_one():
    tests = mutate.TESTS
    assert mutate._is_test_file(tests / "test_a.py")
    assert mutate._is_test_file(tests / "b_test.py")
    assert not mutate._is_test_file(tests / "helpers.py")
    assert not mutate._is_test_file(tests / "conftest.py")
    # Named like a test, but outside `tests/`: pytest would not be sent there.
    assert not mutate._is_test_file(Path("elsewhere") / "test_a.py")


def _constant_nodes(text: str) -> tuple[_mutants._Source, ast.Constant]:
    source = _mutants._Source(Path("m.py"), text)
    node = next(n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Constant))
    return source, node


def test_a_constant_is_mutated_when_its_span_reads_back_as_the_constant():
    source, node = _constant_nodes("x = 41\n")
    (found,) = _mutants._constant(source, node)
    assert (found.old, found.new) == ("41", "42")


@pytest.mark.parametrize("span", [(0, 1), (4, 5)])
def test_a_span_that_does_not_read_back_as_the_constant_is_not_mutated(
    span: tuple[int, int], monkeypatch: pytest.MonkeyPatch
):
    """Before 3.12 a position inside an f-string can point elsewhere: `x` is no
    literal and `4` is another one. Neither may be replaced as if it were `41`."""
    source, node = _constant_nodes("x = 41\n")
    monkeypatch.setattr(source, "span", lambda _node: span)
    assert list(_mutants._constant(source, node)) == []
