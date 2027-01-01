"""Which `archy.yaml` pattern spellings can match anything at all.

Two dialects: dotted-name globs over modules (`layers:` and `required:`) and file
globs over paths (`affected.run_all_when_changed`). A pattern that could never
match is a rule that cannot fire, so each is refused at load.

archy:owns        file_glob_problem, validate_layer_pattern, validate_pattern
"""

from __future__ import annotations

import keyword
from pathlib import Path

from archy.graph_models import LayerConfigError
from archy.layer_spec import is_floating_pattern

# Characters `affected`'s globs read literally, so a pattern using them as syntax
# would never match and the rule could not fire.
_GLOB_UNSUPPORTED = ("\\", "[", "]", "{", "}")

# Matching costs the length of the pattern for every character of every name.
MAX_PATTERN_LENGTH = 512


def file_glob_problem(pattern: str) -> str | None:
    """Why `pattern` could never match a file path as written, or None."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        return f"is longer than {MAX_PATTERN_LENGTH} characters."
    return _glob_syntax_problem(pattern) or _glob_path_problem(pattern)


def _glob_syntax_problem(pattern: str) -> str | None:
    unsupported = next((ch for ch in _GLOB_UNSUPPORTED if ch in pattern), None)
    if unsupported is not None:
        return (
            f"contains {unsupported!r}, which is not glob syntax here; only `*`, `**` and `?` "
            "are, and `/` separates directories."
        )
    if pattern.startswith("!"):
        return "starts with '!', but patterns cannot be negated."
    if any("**" in segment and segment != "**" for segment in pattern.split("/")):
        return "glues `**` to other characters; `**` must be a whole segment (`data/**/*.json`)."
    return None


def _glob_path_problem(pattern: str) -> str | None:
    if pattern.startswith("/"):
        return "is absolute, but patterns are relative to the directory holding archy.yaml."
    if pattern.endswith("/"):
        return f"names a directory, but patterns match files; write {pattern + '**'!r}."
    if any(segment in ("", ".", "..") for segment in pattern.split("/")):
        return "has an empty, '.' or '..' segment, which no relative file path contains."
    return None


def validate_layer_pattern(pattern: str, layer_name: str, path: Path) -> None:
    validate_pattern(
        pattern, f"layer {layer_name!r} has an invalid module pattern", path, allow_floating=True
    )


def validate_pattern(
    pattern: str, prefix: str, path: Path, *, allow_floating: bool = False
) -> None:
    """Reject malformed dotted-name globs at config load with a clear error.

    A pattern is a dotted-name glob: a leading valid-identifier root package,
    then segments that are each a valid identifier, ``*`` (one segment), or
    ``**`` (zero or more segments). Validating here means a typo like ``**`` or
    ``*foo`` fails fast and legibly, instead of later surfacing as a cryptic
    import-linter ``ModuleNotFoundError`` (the contracts fallback derives the
    root package from the first segment) or a silently-wrong match regex.

    `prefix` names the offending config entry, so the same rules serve both
    `layers:` patterns and `required:` rule patterns without either borrowing
    the other's error wording.

    `allow_floating` admits one more shape, for `layers:` only: a leading `**.`
    followed by a real package name (`**.services.**`, "a `services` package
    wherever it sits"). It has no root package for the contracts fallback to
    derive, so that fallback refuses it with its own message when a `forbid`
    rule names its layer, and otherwise leaves it out of root inference.
    """
    _check_length(pattern, prefix, path)
    segments = pattern.split(".")
    where = f"{prefix} {pattern!r} in {path}: "
    if "" in segments:
        raise LayerConfigError(
            f"{where}empty path segment (no leading, trailing, or doubled dots)."
        )
    if allow_floating and is_floating_pattern(pattern):
        _check_floating_anchor(segments, where)
        rest = segments[2:]
    else:
        _check_root_segment(segments[0], where)
        rest = segments[1:]
    for segment in rest:
        _check_later_segment(segment, where)


def _check_length(pattern: str, prefix: str, path: Path) -> None:
    """Refuse an over-long pattern first, so no message has to quote it."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise LayerConfigError(
            f"{prefix} in {path}: a pattern is longer than {MAX_PATTERN_LENGTH} characters."
        )


def _check_floating_anchor(segments: list[str], where: str) -> None:
    """The segment after a floating pattern's leading `**` has to name a package."""
    if len(segments) < 2 or not _is_package_segment(segments[1]):
        raise LayerConfigError(
            f"{where}a leading '**' must be followed by a Python package name "
            '(e.g. "**.services.**").'
        )


def _check_later_segment(segment: str, where: str) -> None:
    # `%` is how a dot in a file name is read (`settings%local`, #1940).
    if segment in ("*", "**") or _is_package_segment(segment.replace("%", "_")):
        return
    raise LayerConfigError(
        f"{where}segment {segment!r} must be a package name, '*' (one segment), "
        "or '**' (zero or more segments)."
    )


def _check_root_segment(segment: str, where: str) -> None:
    # A package-name segment must be an identifier that is not a Python keyword:
    # no importable package is named `import`/`class`, so accepting one here
    # would just defer the failure to a cryptic import-linter error instead of
    # the clean message this validation exists to give.
    if not _is_package_segment(segment):
        raise LayerConfigError(
            f"{where}must start with a Python package name, not {segment!r} "
            '(e.g. "myapp.domain.**", not "**").'
        )


def _is_package_segment(segment: str) -> bool:
    return segment.isidentifier() and not keyword.iskeyword(segment)
