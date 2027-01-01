"""GitHub workflow commands for `archy diff` and `archy check` (`--format github`, #884).

A `::error file=F,line=N,title=T::message` line on a job's output becomes an
annotation on the pull request's Files tab, from a read-only job with no token to
write comments. Each finding archy can locate (a layer violation, a cycle edge) is
put at its import line; one it cannot locate (a required-reach rule, a layer-presence
shortfall) is still emitted, without a file, so it is never dropped.

GitHub shows at most 10 annotations of each level per step. A run that hits the cap
must not look clean because the annotations ran out: a notice after that level's
annotations says how many were not shown, and every finding that was not annotated is
also printed as a plain line after them. A message or property that held a newline, `%`,
`,` or `:` would otherwise end the command early or inject a second one, so both are
escaped the way GitHub specifies.

archy:owns        Annotation, check_annotations, diff_annotations, escape_data,
                  escape_property, github_lines, inert_text
archy:mirrored-by github_lines -> archy.cli_check, archy.cli_history,
                  inert_text -> archy.cli_check, archy.cli_history
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.cycles import Cycle
from archy.diff import DiffReport
from archy.gitlog import resolve_repo_root
from archy.health_models import Finding
from archy.layers_models import ReachViolation, SdpViolation, Violation
from archy.ratchet import StrictVerdict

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


def inert_text(text: str) -> str:
    """`text` with no line the Actions runner would read as a workflow command.

    Text reports carry layer names, reasons and paths from the analysed project. The
    runner trims a line before looking for `::`, and reads `##[` anywhere in one.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(
        f"| {line}" if line.lstrip().startswith("::") else line for line in lines
    ).replace("##[", "## [")


def _anchor_candidates(root: Path) -> tuple[Path, ...]:
    """Ordered workspace bases for GitHub `file=` anchoring (#1230)."""
    candidates: list[Path] = []
    repo_root = resolve_repo_root(root)
    if repo_root is not None:
        candidates.append(repo_root.resolve())
    workspace = os.environ.get("GITHUB_WORKSPACE", "").strip()
    if workspace:
        candidates.append(Path(workspace).resolve())
    candidates.append(Path.cwd().resolve())
    return tuple(candidates)


def _anchored(path: str, root: Path, *, bases: tuple[Path, ...]) -> str:
    """`path` (relative to the scanned project) relative to git root, workspace, or cwd.

    GitHub resolves `file=` against the repository root. Trying the git top-level
    first (including `actions/checkout` with `path:`), then `GITHUB_WORKSPACE`, then
    the working directory keeps `file=` repo-relative (`app/x.py`).
    """
    if not path:
        return ""
    target = (root / path).resolve()
    for base in bases:
        try:
            return target.relative_to(base).as_posix()
        except ValueError:
            continue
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
    line = f"archy: {where}{a.title}: {a.message}"
    # A newline in a file name would otherwise start a line the runner reads as a command.
    return line.replace("\r", "%0D").replace("\n", "%0A")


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
    lines.extend(inert_text(_plain(a)) for a in overflow)
    return lines


class _Anchor(BaseModel):
    """Where finding paths are resolved from, shared by every annotation of one run."""

    model_config = ConfigDict(frozen=True)

    root: Path
    bases: tuple[Path, ...]

    def path_of(self, path: str) -> str:
        return _anchored(path, self.root, bases=self.bases)


def _because(reason: str) -> str:
    return f" ({reason})" if reason else ""


def _violation(v: Violation, level: str, tail: str, anchor: _Anchor) -> Annotation:
    return Annotation(
        level=level,
        title="archy layer violation",
        message=(
            f"{v.source} imports {v.target}, which breaks "
            f"{v.rule.from_layer} -> {v.rule.to_layer}{_because(v.rule.reason)}"
            f"{v.type_only_note()}{tail}"
        ),
        path=anchor.path_of(v.path),
        line=v.lines[0] if v.path and v.lines else None,
    )


def _reach(v: ReachViolation, level: str, tail: str) -> Annotation:
    return Annotation(level=level, title="archy required-reach violation", message=v.detail + tail)


def _sdp(v: SdpViolation, level: str, tail: str, anchor: _Anchor) -> Annotation:
    gap = v.target_instability - v.source_instability
    return Annotation(
        level=level,
        title="archy SDP violation",
        message=(
            f"{v.source} (I={v.source_instability:.2f}) imports {v.target} "
            f"(I={v.target_instability:.2f}, gap={gap:+.2f}){tail}"
        ),
        path=anchor.path_of(v.path),
        line=v.lines[0] if v.path and v.lines else None,
    )


def _cycle(c: Cycle, level: str, anchor: _Anchor, *, title: str = "") -> Annotation:
    located = next((e for e in c.edges if e.path and e.lines), None)
    # Members are sorted, so they are listed: arrows would claim imports that
    # may not exist.
    members = ", ".join(c.modules)
    return Annotation(
        level=level,
        title=title or "archy new cycle",
        message=f"{'new ' if not title else ''}import cycle of {len(c.modules)} module(s): "
        f"{members}",
        path=anchor.path_of(located.path) if located else "",
        line=located.lines[0] if located else None,
    )


def _judging_verdict(result: DiffReport) -> StrictVerdict | None:
    """The `--strict` verdict, unless there is none or it was refused: a refused
    one judged no cycle and fails, so the command's level stands."""
    verdict = result.strict
    if verdict is None or verdict.refused is not None:
        return None
    return verdict


def _closing_edges(verdict: StrictVerdict) -> dict[frozenset[str], set[tuple[str, str]]]:
    closing = {}
    for finding in verdict.findings:
        if finding.kind == "cycle":
            members = frozenset(finding.modules)
            closing.setdefault(members, {(e.source, e.target) for e in finding.edges})
    return closing


def _diff_cycle(
    c: Cycle,
    by_members: dict[frozenset[str], set[tuple[str, str]]] | None,
    level: str,
    anchor: _Anchor,
) -> Annotation:
    """A cycle the diff added, as the `--strict` verdict judges it: an error at
    an edge that closed it, or a warning when the ratchet carries it."""
    if by_members is None:
        return _cycle(c, level, anchor)
    closing = by_members.get(frozenset(c.modules))
    if closing is None:
        return _cycle(c, "warning", anchor, title="archy cycle carried by the ratchet")
    edges = tuple(sorted(c.edges, key=lambda e: (e.source, e.target) not in closing))
    return _cycle(c.model_copy(update={"edges": edges}), level, anchor)


def _smell(
    f: Finding, level: str, anchor: _Anchor, *, title: str = "archy new smell"
) -> Annotation:
    return Annotation(
        level=level,
        title=title,
        message=f"{f.function}: {f.reason}",
        path=anchor.path_of(f.path),
        line=f.line,
    )


def _unparsed(files: Iterable[str], anchor: _Anchor) -> list[Annotation]:
    """A warning on each file that did not parse cleanly; it fails nothing."""
    return [
        Annotation(
            level="warning",
            title="archy file did not parse",
            message="did not parse cleanly, so edges may be missing",
            path=anchor.path_of(f),
        )
        for f in dict.fromkeys(files)
    ]


def _strict_refusal(result: DiffReport, *, strict: bool) -> list[Annotation]:
    """The refused `--strict` verdict, without which a red GitHub check has no annotation."""
    verdict = result.strict if strict else None
    if verdict is None or verdict.refused is None:
        return []
    return [
        Annotation(
            level="error",
            title="archy strict verdict refused",
            message=verdict.refused,
        )
    ]


def diff_annotations(result: DiffReport, *, strict: bool, root: Path) -> list[Annotation]:
    """One annotation per finding the diff reports as added, then the unparsed files.

    A file of the current tree that did not parse cleanly is a warning even under
    `--strict`, whether or not the baseline had it.

    An error only under `--strict`, the one case where the command fails on it;
    otherwise a warning, so the annotation never claims a failure the exit code
    does not carry: a cycle the ratchet carries is a warning. A gained smell is
    an error only under `--strict-smells`, which is when the strict verdict
    carries a finding of kind `smell`.
    """
    level = "error" if strict else "warning"
    tail = "; the baseline has no such edge"
    anchor = _Anchor(root=root, bases=_anchor_candidates(root))
    verdict = _judging_verdict(result)
    closing = _closing_edges(verdict) if verdict is not None and result.cycles.added else None
    smell_level = "error" if _smells_fail(result) else "warning"
    return [
        *_strict_refusal(result, strict=strict),
        *(_violation(v, level, tail, anchor) for v in result.violations.added),
        *(
            _reach(v, level, "; the baseline did not have it")
            for v in result.required_violations.added
        ),
        *_diff_cycles(result, closing, level, anchor),
        *(
            _sdp(v, "warning", "; not an SDP violation in the baseline", anchor)
            for v in result.sdp_violations.added
        ),
        *(_smell(f, smell_level, anchor) for f in _gained_smells(result)),
        *(
            _smell(
                f,
                smell_level,
                anchor,
                title="archy smell no longer suppressed",
            )
            for f in _unsuppressed_smells(result)
        ),
        *_unparsed(result.unparsed_files, anchor),
    ]


def _diff_cycles(
    result: DiffReport,
    closing: dict[frozenset[str], set[tuple[str, str]]] | None,
    level: str,
    anchor: _Anchor,
) -> list[Annotation]:
    """New cycles, then old ones that can now fail at import (#1919)."""
    return [
        *(_diff_cycle(c, closing, level, anchor) for c in result.cycles.added),
        *(
            _cycle(c, "warning", anchor, title="archy cycle now import-time")
            for c in result.cycles.became_import_time
        ),
    ]


def _smells_fail(result: DiffReport) -> bool:
    return result.strict is not None and any(f.kind == "smell" for f in result.strict.findings)


def _gained_smells(result: DiffReport) -> tuple[Finding, ...]:
    """The smells gained since the baseline; none when they were not compared."""
    return () if result.smells is None else result.smells.gained


def _unsuppressed_smells(result: DiffReport) -> tuple[Finding, ...]:
    """Smells a removed directive exposed; none when they were not compared."""
    return () if result.smells is None else result.smells.newly_unsuppressed


def check_annotations(
    violations: Iterable[Violation],
    reach_violations: Iterable[ReachViolation],
    *,
    root: Path,
    sdp_violations: Iterable[SdpViolation] = (),
    presence_failure: str | None = None,
    unparsed_files: Iterable[str] = (),
) -> list[Annotation]:
    """One error per failing finding, then a warning per file in `unparsed_files`.

    Callers pass only SDP violations in error mode.
    """
    anchor = _Anchor(root=root, bases=_anchor_candidates(root))
    annotations = [
        *(_violation(v, "error", "", anchor) for v in violations),
        *(_reach(v, "error", "") for v in reach_violations),
        *(_sdp(v, "error", "", anchor) for v in sdp_violations),
    ]
    if presence_failure is not None:
        annotations.append(
            Annotation(level="error", title="archy layer presence", message=presence_failure)
        )
    annotations.extend(_unparsed(unparsed_files, anchor))
    return annotations
