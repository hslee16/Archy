"""One declaration per argument bound, read by the schemas and both surfaces (#1974)."""

from __future__ import annotations

import pytest

from archy.argument_bounds import ArgBound, require_one_of


@pytest.mark.parametrize(
    ("bound", "said", "accepted", "refused"),
    [
        (ArgBound(2), ">= 2", (2, 3), (1, -1, float("nan"))),
        (ArgBound(0, 1), "in [0, 1]", (0, 0.5, 1), (-0.1, 1.1, float("nan"))),
        (ArgBound(0, 1, low_open=True), "in (0, 1]", (0.1, 1), (0, 1.1)),
    ],
)
def test_a_bound_says_what_it_takes(bound: ArgBound, said: str, accepted, refused):
    assert bound.describe() == said
    for value in accepted:
        bound.require("n", value)
    for value in refused:
        with pytest.raises(ValueError) as caught:
            bound.require("n", value)
        assert str(caught.value) == f"n must be {said}; got {value}"


@pytest.mark.parametrize(
    ("values", "listed"),
    [(("a", "b"), "'a' or 'b'"), (("a", "b", "c"), "'a', 'b', or 'c'")],
)
def test_a_closed_set_lists_every_value(values: tuple[str, ...], listed: str):
    require_one_of("k", values[-1], values)
    with pytest.raises(ValueError) as caught:
        require_one_of("k", "z", values)
    assert str(caught.value) == f"k must be {listed}; got 'z'"
