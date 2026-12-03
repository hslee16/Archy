"""`_frozen_config`: only the literal `frozen=True` freezes a model (#889)."""

from __future__ import annotations

import ast

import pytest

from archy.conventions_families import _frozen_config


def _model(config: str) -> ast.ClassDef:
    tree = ast.parse(f"class M(BaseModel):\n    model_config = ConfigDict({config})\n")
    cls = tree.body[0]
    assert isinstance(cls, ast.ClassDef)
    return cls


@pytest.mark.parametrize(
    ("config", "frozen"),
    [
        ("frozen=True", True),
        # 1 == True in Python, but `1 is True` is not: a truthy constant is
        # not the literal pydantic documents, so it must not count.
        ("frozen=1", False),
        ("frozen=False", False),
        # Not a constant: its value is not in the syntax.
        ("frozen=FROZEN", False),
    ],
)
def test_frozen_is_the_literal_true_only(config: str, frozen: bool):
    assert _frozen_config(_model(config)) == (frozen, ["frozen"])
