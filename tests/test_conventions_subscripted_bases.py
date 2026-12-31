"""A class deriving from a parameterised generic is still in its base's family (#1859).

`class UserRepository(Repository[int])` was attached to no base: the base expression
is a subscript, which read as no name at all. A family written wholly that way did not
appear in `bases`, and `models.base_counts` left the base out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_conventions

BASE = (
    "from typing import Generic, TypeVar\n"
    'T = TypeVar("T")\n'
    "class Repository(Generic[T]):\n    pass\n"
    "class Plain:\n    pass\n"
)
SPELLINGS = {
    "by name": ("from shop.base import Plain, Repository\n", "Repository"),
    "through the module": (
        "import shop.base\nfrom shop.base import Plain\n",
        "shop.base.Repository",
    ),
    "through an alias": ("import shop.base as b\nfrom shop.base import Plain\n", "b.Repository"),
}


@pytest.fixture(params=SPELLINGS)
def report(request: pytest.FixtureRequest, tmp_path: Path):
    imports, base = SPELLINGS[request.param]
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "__init__.py").write_text("")
    (tmp_path / "shop" / "base.py").write_text(BASE)
    (tmp_path / "shop" / "repos.py").write_text(
        imports
        + f"class UserRepository({base}[int]): pass\n"
        + f"class OrderRepository({base}[str]): pass\n"
        + f"class ItemRepository({base}[dict[str, int]]): pass\n"
        + "class PlainOne(Plain): pass\n"
        + "class PlainTwo(Plain): pass\n"
    )
    return compute_conventions(tmp_path)


def test_a_subscripted_base_is_its_class_in_the_family_census(report):
    families = {f.base: sorted(f.members) for f in report.bases}

    # The control: a plain base, so the fixture is known to reach the census.
    assert families["Plain"] == ["Plain", "PlainOne", "PlainTwo"]
    assert families["Repository"] == [
        "ItemRepository",
        "OrderRepository",
        "Repository",
        "UserRepository",
    ]


def test_a_subscripted_base_is_counted_as_declared(report):
    counts = dict(report.models.base_counts)

    assert counts["Plain"] == 2
    assert counts["Repository"] == 3
    # `Repository(Generic[T])` declares `Generic`, once.
    assert counts["Generic"] == 1
