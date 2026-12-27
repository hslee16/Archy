"""Child process of `equivalence.py`: call one function, print its payload as JSON.

`equivalence.py` passes this file's text to `python -c`, so `sys.path` is the one the
CLI scenarios get and nothing in `bench/` can shadow an import. Arguments are
`package.module:function` and its keyword arguments as a JSON object, which pydantic
coerces to the annotated types (`str` to `Path`, `dict` to a model).

Exit 2 means the call reached no result: it raised, or the payload says so itself.
Only the exception's type and message are printed, because a traceback carries line
numbers that any refactor moves.

archy:owns        main, refused
"""

from __future__ import annotations

import importlib
import json
import sys

from pydantic import BaseModel, validate_call
from pydantic_core import to_json


def refused(result: object) -> bool:
    """An in-band refusal: an `error` field that is set, or no name that resolved."""
    return (
        getattr(result, "error", None) is not None
        or getattr(result, "nothing_resolved", False) is True
    )


def main(target: str, kwargs: str) -> int:
    module, _, name = target.partition(":")
    try:
        function = getattr(importlib.import_module(module), name)
        result = validate_call(function)(**json.loads(kwargs))
        if isinstance(result, BaseModel):
            text = result.model_dump_json(indent=2)
        else:
            text = to_json(result, indent=2).decode()
    except Exception as exc:  # whatever the tool raises is its answer
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(text)
    return 2 if refused(result) else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
