"""Readers a snapshot file is parsed with, and the sort key its rows use.

Each `expect_*` refuses a value of the wrong JSON type; `canonical` is the stable
JSON text rows are ordered by. Split from `archy.diff` to bring that module back
under CodeScene's "Lines of Code in a Single File" limit; nothing here knows what
a snapshot is.

archy:owns        canonical, expect_dict, expect_float, expect_int, expect_list
archy:mirrored-by expect_dict -> archy.diff, archy.diff_score,
                  expect_float -> archy.diff, archy.diff_score
"""

from __future__ import annotations

import json


def expect_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"expected mapping, got {type(value).__name__}")
    return {str(k): v for k, v in value.items()}


def expect_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(f"expected list, got {type(value).__name__}")
    return list(value)


def expect_float(value: object) -> float:
    if not isinstance(value, (int, float)):
        raise ValueError(f"expected number, got {type(value).__name__}")
    try:
        return float(value)
    except OverflowError as exc:
        # JSON integers can be finite but too large for a score (#2252).
        raise ValueError("integer too large for a float") from exc


def expect_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"expected int, got {type(value).__name__}")
    return value


def canonical(item: object) -> str:
    return json.dumps(item, sort_keys=True)
