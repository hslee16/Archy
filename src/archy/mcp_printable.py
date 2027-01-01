"""Keep a tool's result serializable when a file name is not valid UTF-8.

Git and the file system hand such a name over as a `str` holding lone
surrogates, which no JSON encoder on the wire accepts (#1947). The result is
rewritten only when serializing it fails, and the bytes show as the backslash
escapes the CLI's JSON output uses.

archy:owns        printable, serializable
"""

from pathlib import Path

from pydantic import BaseModel
from pydantic_core import PydanticSerializationError


def serializable(result: object) -> object:
    """`result`, or a copy of it with every unencodable character escaped."""
    if not isinstance(result, BaseModel):
        return result
    try:
        result.model_dump_json()
    except PydanticSerializationError:
        return _escaped(result)
    return result


def printable(text: str) -> str:
    """`text` with each character UTF-8 cannot hold written as an escape."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-8", "backslashreplace").decode("utf-8")
    return text


def _escaped(value: object) -> object:
    match value:
        case str():
            return printable(value)
        case Path():
            return Path(printable(str(value)))
        case BaseModel():
            fields = type(value).model_fields
            return value.model_copy(update={n: _escaped(getattr(value, n)) for n in fields})
        case dict():
            return {_escaped(k): _escaped(v) for k, v in value.items()}
        case list() | tuple() | set() | frozenset():
            return type(value)(_escaped(item) for item in value)
    return value
