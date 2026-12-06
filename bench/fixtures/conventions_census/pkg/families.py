"""Shapes the family census reads: constants, registries, slugs, helpers, models."""

from typing import ClassVar, TypeVar

from pydantic import BaseModel, ConfigDict


class BaseRule:
    code = 1
    level: str = "error"
    __slots__ = ()
    pending: int


class FirstRule(BaseRule):
    code = 2
    level = "warn"
    chained = also_chained = 3
    low, high = 1, 2
    computed = len("abc")
    __hidden = 1


class SecondRule(BaseRule):
    code: int = 2
    level: str = "warn"
    chained = also_chained = 3
    __hidden = 1

    def method(self):
        return None


class Entry:
    def __init__(self, *args, **kwargs): ...


class Other:
    def __init__(self, *args, **kwargs): ...


A = Entry("arg-type", enabled=False, weight=len("x"))
B = Entry("attr-defined", enabled=False, **{})
C = Entry("a sentence is not a slug", enabled=True)
D = Entry("")
E = Entry("x" * 41)
F = Entry("yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy")
G = Entry("zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz")
H = Entry(7, severity="low")
I: Entry = Entry(severity="low")
J = K = Entry("chained", severity="high")
L = Other("one")
M = Other("two")
N = Other("three")
O = TypeVar("O")
P = TypeVar("P")
Q = TypeVar("Q")


def _thing_to_text(): ...


def _thing_to_json(): ...


def plain(): ...


def trailing_(): ...


def _private(): ...


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, **{"extra": "forbid"})
    rows: tuple[str, ...]


class Twice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=1, strict=True)
    rows: list[str]


class Unfrozen(BaseModel):
    model_config = {"frozen": True}
