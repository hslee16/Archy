"""Say when a dependency's newest release is outside the range pyproject.toml declares.

Dependabot is told to leave some packages where `uv.lock` has them, and the
weekly resolve only looks inside the declared ranges. So nothing else reports
that a release above a ceiling (`import-linter<2.19`, `mcp<3`) exists, and the
people who install archy stay capped below it until somebody happens to look
(#765, #1889). The weekly workflow runs this; exit 1 names each such package.

A release that was tried and left outside on purpose goes in `DECLINED`, so the
job is green again and stays quiet until the next release.

Standard library only: it runs on the runner's own Python, before anything is
installed.

archy:owns        ceilings, main, newest_on_pypi, outside, report
"""

from __future__ import annotations

import http.client
import json
import re
import sys
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import tomllib

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# An exclusive upper bound. `<=` is not one: its number is still allowed.
_BELOW = re.compile(r"<\s*(\d+(?:\.\d+)*)")
_RELEASE = re.compile(r"\d+(?:\.\d+)*")

Version = tuple[int, ...]

# Package (as `ceilings` names it) to the newest release that was looked at and
# left above the ceiling, with the reason in a comment beside the entry. Only
# that exact release is passed over: the one after it is reported again.
DECLINED: dict[str, str] = {}


def _version(text: str) -> Version:
    found = _RELEASE.match(text)
    if found is None:
        raise ValueError(f"not a version: {text!r}")
    return tuple(int(part) for part in found.group().split("."))


def _requirements(project: dict) -> Iterator[str]:
    """Every requirement string: the dependencies, the extras, the dependency groups."""
    table = project.get("project", {})
    groups = [table.get("dependencies", [])]
    groups += table.get("optional-dependencies", {}).values()
    groups += project.get("dependency-groups", {}).values()
    for group in groups:
        yield from (entry for entry in group if isinstance(entry, str))


def ceilings(project: dict) -> dict[str, Version]:
    """Each package with an exclusive upper bound, and the highest such bound.

    The highest, because a package may be declared once per Python version with
    a different ceiling each, and a release is out of reach only when it is
    above all of them.
    """
    found: dict[str, Version] = {}
    for requirement in _requirements(project):
        name = _NAME.match(requirement.strip())
        # A direct reference (`pkg @ https://...`) has no range at all.
        if name is None or "@" in requirement:
            continue
        # A marker's own `<` is followed by a quote, so it is never read as a bound.
        bounds = [_version(bound) for bound in _BELOW.findall(requirement)]
        if bounds:
            # One key however the name is spelled (PEP 503).
            key = re.sub(r"[-_.]+", "-", name.group()).lower()
            found[key] = max(found.get(key, ()), min(bounds))
    return found


def outside(latest: Version, ceiling: Version) -> bool:
    """Whether `latest` is at or above the exclusive `ceiling` (2.19 is outside `<2.19`)."""
    width = max(len(latest), len(ceiling))
    padded = [version + (0,) * (width - len(version)) for version in (latest, ceiling)]
    return padded[0] >= padded[1]


def newest_on_pypi(name: str) -> str:
    """The newest release PyPI lists for `name` that is not a pre-release."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=30) as reply:
        return json.load(reply)["info"]["version"]


def report(
    project: dict, newest: Callable[[str], str], declined: dict[str, str] | None = None
) -> list[str]:
    """One line for each package whose newest release the declared range leaves out."""
    declined = DECLINED if declined is None else declined
    lines = []
    for name, ceiling in sorted(ceilings(project).items()):
        latest = newest(name)
        if outside(_version(latest), ceiling) and declined.get(name) != latest:
            bound = ".".join(str(part) for part in ceiling)
            lines.append(
                f"{name} {latest} is released, and pyproject.toml stops at <{bound}: try it, "
                "then widen the range, or add it to DECLINED in scripts/ceilings.py with the reason"
            )
    return lines


def main(newest: Callable[[str], str] = newest_on_pypi) -> int:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    try:
        lines = report(project, newest)
    # OSError covers urllib's own errors, timeouts and dropped connections.
    except (OSError, http.client.HTTPException, KeyError, ValueError, TypeError) as error:
        print(f"could not learn the newest releases from PyPI: {error}", file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    if not lines:
        print(
            f"every ceiling still holds the newest release: {', '.join(sorted(ceilings(project)))}"
        )
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
