"""The value-class census reads through project bases, and every spelling of frozen (#1607)."""

from __future__ import annotations

from pathlib import Path

from archy.conventions import compute_conventions

BASE = (
    "from pydantic import BaseModel, ConfigDict\n"
    "class Frozen(BaseModel):\n"
    "    model_config = ConfigDict(frozen=True)\n"
)
MODELS = (
    "from pkg.base import Frozen\n"
    "class A(Frozen):\n    x: tuple[int, ...]\n    y: tuple[int, ...]\n"
    "class B(Frozen):\n    x: tuple[int, ...]\n"
    "class C(Frozen):\n    x: tuple[int, ...]\n"
)
KINDS = (
    "from dataclasses import dataclass\n"
    "from enum import Enum\n"
    "from typing import Protocol\n"
    "from pydantic import BaseModel\n"
    "class E(Enum):\n    ONE = 1\n"
    "class F(Enum):\n    ONE = 1\n"
    "class P(Protocol):\n    pass\n"
    "class KwFrozen(BaseModel, frozen=True):\n    x: list[int]\n"
    "class DictFrozen(BaseModel):\n    model_config = {'frozen': True}\n"
    "@dataclass(frozen=True)\nclass D:\n    x: tuple[int, ...]\n"
)


def _census(tmp_path: Path, **modules: str):
    (tmp_path / "pkg").mkdir()
    for name, text in {"__init__": "", **modules}.items():
        (tmp_path / "pkg" / f"{name}.py").write_text(text)
    return compute_conventions(tmp_path).models


def test_the_tickets_tree(tmp_path: Path):
    census = _census(tmp_path, base=BASE, models=MODELS, kinds=KINDS)

    assert (census.value_classes, census.frozen_classes) == (7, 7)
    assert (census.tuple_fields, census.list_fields) == (5, 1)
    assert census.total_classes == 10


def test_a_subclass_that_unfreezes_is_not_frozen(tmp_path: Path):
    loose = (
        "from pkg.base import Frozen\n"
        "class Loose(Frozen):\n    model_config = {'frozen': False}\n"
        "class Looser(Loose):\n    pass\n"
    )
    census = _census(tmp_path, base=BASE, loose=loose)

    assert (census.value_classes, census.frozen_classes) == (3, 1)


def test_a_plain_dataclass_and_a_named_tuple(tmp_path: Path):
    text = (
        "import dataclasses\n"
        "from typing import NamedTuple\n"
        "@dataclasses.dataclass\nclass D:\n    x: int\n"
        "class N(NamedTuple):\n    x: int\n"
    )
    census = _census(tmp_path, m=text)

    assert (census.value_classes, census.frozen_classes) == (2, 1)
