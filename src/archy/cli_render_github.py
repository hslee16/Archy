"""GitHub workflow commands for `archy diff` and `archy check` (`--format github`, #884).

A `::error file=F,line=N,title=T::message` line on a job's output becomes an
annotation on the pull request's Files tab, from a read-only job with no token to
write comments. Each finding archy can locate (a layer violation, a cycle edge) is
put at its import line; one it cannot locate (a required-reach rule) is still
emitted, without a file, so it is never dropped.

GitHub shows at most 10 annotations of each level per step. A run that hits the cap
must not look clean because the annotations ran out: a notice after that level's
annotations says how many were not shown, and every finding that was not annotated is
also printed as a plain line after them. A message or property that held a newline, `%`,
`,` or `:` would otherwise end the command early or inject a second one, so both are
escaped the way GitHub specifies.

archy:owns        Annotation, check_annotations, diff_annotations, escape_data,
                  escape_property, github_lines
archy:mirrored-by github_lines -> archy.cli_check, archy.cli_history
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.cycles import Cycle
from archy.diff import DiffReport
from archy.layers_models import ReachViolation, SdpViolation, Violation

# GitHub's documented limit: 10 annotations per level (error, warning, notice) per step.
MAX_PER_LEVEL = 10


class Annotation(BaseModel):
    """One finding, ready to be a workflow command. `path` is "" when it has no file."""

    model_config = ConfigDict(frozen=True)

    level: str  # "error" or "warning"
    title: str
    message: str
    path: str = ""
    line: int | None = None


def escape_data(text: str) -> str:
    """The message part of a workflow command: `%`, CR and LF are the only escapes."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    """A `key=value` property: the message escapes, plus `:` and `,` which delimit it."""
    return escape_data(text).replace(":", "%3A").replace(",", "%2C")


def _anchored(path: str, root: Path) -> str:
    """`path` (relative to the scanned project) as a path relative to the working directory.

    GitHub resolves `file=` against the repository, which is the working directory in a
    workflow. `archy check services/api` reports `app/x.py`; the annotation needs
    `services/api/app/x.py` or it lands on the wrong file, or none. A path that is not
    under the working directory is left as given.
    """
    if not path:
        return ""
    try:
        return (root / path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path


def _command(a: Annotation) -> str:
    props = []
    if a.path:
        props.append(f"file={escape_property(a.path)}")
        if a.line is not None:
            props.append(f"line={a.line}")
    props.append(f"title={escape_property(a.title)}")
    return f"::{a.level} {','.join(props)}::{escape_data(a.message)}"


def _plain(a: Annotation) -> str:
    where = (
        f"{a.path}:{a.line}: "
        if a.path and a.line is not None
        else (f"{a.path}: " if a.path else "")
    )
    return f"archy: {where}{a.title}: {a.message}"


def github_lines(annotations: Sequence[Annotation]) -> list[str]:
    """Workflow commands for `annotations`, capped per level, then the plain overflow."""
    lines: list[str] = []
    overflow: list[Annotation] = []
    for level in ("error", "warning"):
        of_level = [a for a in annotations if a.level == level]
        shown, rest = of_level[:MAX_PER_LEVEL], of_level[MAX_PER_LEVEL:]
        lines.extend(_command(a) for a in shown)
        if rest:
            # A notice is its own level, so it does not take one of this level's slots.
            note = (
                f"{len(rest)} more {level}(s) not annotated "
                f"(GitHub shows {MAX_PER_LEVEL} per level); listed below."
            )
            title = escape_property("archy: findings not annotated")
            lines.append(f"::notice title={title}::{escape_data(note)}")
            overflow.extend(rest)
    lines.extend(_plain(a) for a in overflow)
    return lines


def _violation(v: Violation, level: str, tail: str, root: Path) -> Annotation:
    return Annotation(
        level=level,
        title="archy layer violation",
        message=(
            f"{v.source} imports {v.target}, which breaks "
            f"{v.rule.from_layer} -> {v.rule.to_layer}{tail}"
        ),
        path=_anchored(v.path, root),
        line=v.lines[0] if v.path and v.lines else None,
    )


def _reach(v: ReachViolation, level: str, tail: str) -> Annotation:
    return Annotation(level=level, title="archy required-reach violation", message=v.detail + tail)


def _sdp(v: SdpViolation, level: str, tail: str, root: Path) -> Annotation:
    gap = v.target_instability - v.source_instability
    return Annotation(
        level=level,
        title="archy SDP violation",
        message=(
            f"{v.source} (I={v.source_instability:.2f}) imports {v.target} "
            f"(I={v.target_instability:.2f}, gap={gap:+.2f}){tail}"
        ),
        path=_anchored(v.path, root),
        line=v.lines[0] if v.path and v.lines else None,
    )


def _cycle(c: Cycle, level: str, root: Path) -> Annotation:
    located = next((e for e in c.edges if e.path and e.lines), None)
    ring = " -> ".join([*c.modules, c.modules[0]]) if c.modules else ""
    return Annotation(
        level=level,
        title="archy new cycle",
        message=f"new import cycle of {len(c.modules)} module(s): {ring}",
        path=_anchored(located.path, root) if located else "",
        line=located.lines[0] if located else None,
    )


def diff_annotations(result: DiffReport, *, strict: bool, root: Path) -> list[Annotation]:
    """One annotation per finding the diff reports as added.

    An error only under `--strict`, the one case where the command fails on it;
    otherwise a warning, so the annotation never claims a failure the exit code
    does not carry.
    """
    level = "error" if strict else "warning"
    tail = "; the baseline has no such edge"
    return [
        *(_violation(v, level, tail, root) for v in result.violations.added),
        *(
            _reach(v, level, "; the baseline did not have it")
            for v in result.required_violations.added
        ),
        *(_cycle(c, level, root) for c in result.cycles.added),
        *(
            _sdp(v, "warning", "; not an SDP violation in the baseline", root)
            for v in result.sdp_violations.added
        ),
    ]


def check_annotations(
    violations: Iterable[Violation], reach_violations: Iterable[ReachViolation], *, root: Path
) -> list[Annotation]:
    """One error per layer violation and unsatisfied required-reach rule `check` found."""
    return [
        *(_violation(v, "error", "", root) for v in violations),
        *(_reach(v, "error", "") for v in reach_violations),
    ]
