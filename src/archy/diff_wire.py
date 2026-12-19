"""Readers a snapshot file is parsed with: each refuses a value of the wrong JSON type.

Split from `archy.diff` so that module stays under CodeScene's 600-line file limit;
nothing here knows what a snapshot is.

archy:owns        canonical, expect_dict, expect_float, expect_int, expect_list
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
    return float(value)


def expect_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"expected int, got {type(value).__name__}")
    return value


def canonical(item: object) -> str:
    return json.dumps(item, sort_keys=True)
