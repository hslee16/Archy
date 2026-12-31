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
    # `Repository(Generic[T])` takes a parameter; that is not a kind of class.
    assert "Generic" not in counts


def _models(tmp_path: Path, source: str):
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "__init__.py").write_text("")
    (tmp_path / "shop" / "base.py").write_text(
        "from typing import Generic, TypeVar\n"
        "from pydantic import BaseModel\n"
        'T = TypeVar("T")\n'
        "class Page(BaseModel, Generic[T]):\n    items: list[T]\n"
    )
    (tmp_path / "shop" / "pages.py").write_text(source)
    return compute_conventions(tmp_path).models


@pytest.mark.parametrize(
    "source",
    [
        "from shop.base import Page\nclass Users(Page[int]): pass\n",
        "import shop.base\nclass Users(shop.base.Page[int]): pass\n",
    ],
    ids=["by name", "through the module"],
)
def test_a_class_on_an_imported_generic_model_is_a_value_class(tmp_path: Path, source: str):
    """`Page` is a value class through `BaseModel`, and `Users(Page[int])` through `Page`."""
    assert _models(tmp_path, source).value_classes == 2


def test_the_fixture_counts_one_value_class_without_the_subclass(tmp_path: Path):
    """The control for the test above: `Page` alone is one."""
    assert _models(tmp_path, "class Users: pass\n").value_classes == 1


def test_a_generic_parameterised_twice_is_still_its_class(tmp_path: Path):
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / "__init__.py").write_text("")
    (tmp_path / "shop" / "pairs.py").write_text(
        "from typing import Generic, TypeVar\n"
        'K = TypeVar("K")\nV = TypeVar("V")\n'
        "class Pair(Generic[K, V]): pass\n"
        "class Names(Pair[str, V][int]): pass\n"
        "class Ages(Pair[str, V][float]): pass\n"
    )

    report = compute_conventions(tmp_path)

    assert {f.base: sorted(f.members) for f in report.bases} == {"Pair": ["Ages", "Names", "Pair"]}
    assert dict(report.models.base_counts) == {"Pair": 2}
