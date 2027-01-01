"""JSONL persistence for archy score runs - one row per `archy score --record`.

Each row captures the score, its components, the git context (commit and
branch where available), and rough scale inputs. The file is append-only
and line-oriented so it is trivial to diff, grep, jq, and hand-merge.

archy:owns        HistoryRow, append, commit_timestamp, git_metadata, has_mixed_scopes,
                  ordered_rows, read, read_with_skipped, record_warning,
                  row_from_score, row_to_dict, score_gate, seed_advice
archy:mirrored-by HistoryRow -> archy.render, archy.trend,
                  _strict_record_skipped -> archy.cli_history, archy.mcp_runs_check,
                  append -> archy.cli_history, archy.mcp_runs_check,
                  commit_timestamp -> archy.cli_history, archy.mcp_runs_check,
                  git_metadata -> archy.cli_history, archy.mcp_runs_check,
                  has_mixed_scopes -> archy.render, archy.trend,
                  ordered_rows -> archy.render, archy.trend,
                  read_with_skipped -> archy.cli_graph, archy.cli_history,
                  archy.mcp_runs_history, record_warning -> archy.cli_history,
                  archy.mcp_runs_check, row_from_score -> archy.cli_history,
                  archy.mcp_runs_check, score_gate -> archy.cli_history,
                  archy.mcp_runs_check
"""

from __future__ import annotations

import datetime as dt
import json
import math
import shlex
from pathlib import Path

from pydantic import BaseModel, ConfigDict, StrictBool

from archy import __version__
from archy.gitcmd import GitRunError, run_git_text
from archy.gitlog import head_failure
from archy.score import Score
from archy.score_thresholds import is_regression
from archy.source_files import exists_or_refuse
from archy.state_paths import guard_state_file, read_saved

_STRICT_GATE_NOT_RECORDED = "the strict gate failed"


def _strict_record_skipped(record: bool, gate_failed: bool) -> str | None:
    """Why a strict gate keeps this run out of history, when it does."""
    if record and gate_failed:
        return _STRICT_GATE_NOT_RECORDED
    return None


class HistoryRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: str  # ISO-8601 UTC, second precision, suffixed Z.
    commit: str | None
    branch: str | None
    # Commit time, separate from the score time above; rows written before it
    # was recorded have None and keep file order.
    committed_at: str | None = None
    internal_only: StrictBool | None = None
    # The archy that scored the row: a scorer change moves the number on an unchanged tree.
    # None on rows written before it was recorded.
    archy_version: str | None = None
    overall: float
    modularity: float
    acyclicity: float
    depth: float
    equality: float
    # complexity (per-function CC) was added in v0.20 when cc_mean got
    # promoted from a diagnostic to a score axis. Rows written by earlier
    # archy versions don't have it; we render those as "-" in the trend
    # table rather than guess the value.
    complexity: float | None = None
    module_count: int
    edge_count: int
    cycle_count: int
    tangle_ratio: float
    max_depth: int
    community_count: int

    @property
    def scope_label(self) -> str:
        if self.internal_only is None:
            return "unknown"
        return "internal-only" if self.internal_only else "all"


def append(history_path: Path, row: HistoryRow) -> None:
    guard_state_file(history_path)
    history_path.parent.mkdir(parents=True, exist_ok=True)
    record = (json.dumps(row_to_dict(row), sort_keys=True) + "\n").encode("utf-8")

    with history_path.open("a+b") as fh:
        fh.seek(0, 2)
        if fh.tell() > 0:
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                # Keep the incomplete line separate so the reader can skip it.
                record = b"\n" + record
        fh.write(record)


def read(history_path: Path) -> list[HistoryRow]:
    return read_with_skipped(history_path)[0]


def read_with_skipped(history_path: Path) -> tuple[list[HistoryRow], int]:
    if not exists_or_refuse(history_path):
        return [], 0

    rows: list[HistoryRow] = []
    skipped = 0

    for raw_line in read_saved(history_path).splitlines():
        line = raw_line.strip()
        if not line:
            continue

        try:
            data = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            # ValueError covers bad UTF-8, bad JSON and an integer past the
            # str-digit limit; RecursionError is nesting too deep to parse.
            # Malformed lines skipped rather than aborted; the file is
            # append-only and a half-flushed write should not break trend.
            skipped += 1
            continue

        row = _row_from_dict(data)
        if row is not None:
            rows.append(row)
        else:
            skipped += 1

    return rows, skipped


def row_from_score(
    score: Score,
    *,
    commit: str | None,
    branch: str | None,
    committed_at: str | None = None,
    internal_only: bool | None = None,
    now: dt.datetime | None = None,
) -> HistoryRow:
    moment = now or dt.datetime.now(dt.timezone.utc)

    return HistoryRow(
        timestamp=moment.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        commit=commit,
        branch=branch,
        committed_at=committed_at,
        internal_only=internal_only,
        archy_version=__version__,
        overall=score.overall,
        modularity=score.modularity,
        acyclicity=score.acyclicity,
        depth=score.depth,
        equality=score.equality,
        complexity=score.complexity,
        module_count=score.inputs.module_count,
        edge_count=score.inputs.edge_count,
        cycle_count=score.inputs.cycle_count,
        tangle_ratio=score.inputs.tangle_ratio,
        max_depth=score.inputs.max_depth,
        community_count=score.inputs.community_count,
    )


def has_mixed_scopes(rows: list[HistoryRow]) -> bool:
    """Whether the rows hold scores of both scopes; a legacy row's scope is unknown, not other."""
    return {True, False} <= {r.internal_only for r in rows}


def seed_advice(history_path: Path, *, internal_only: bool) -> str:
    """How a CLI caller seeds the baseline the gate found missing."""
    project = shlex.quote(str(history_path.parent.parent))
    flag = "--internal-only" if internal_only else "--all"
    return f"Run `archy score {flag} --record -- {project}` to seed the baseline."


def score_gate(
    history_path: Path,
    current: float,
    tolerance: float,
    *,
    internal_only: bool,
    record: bool,
) -> dict:
    """Prefer a known scope match, even when a legacy row is newer.

    `record` says the caller will append this score if the gate passes, which
    seeds the scope. A failing score is not appended: it would be the next run's
    baseline, and the same command on the same tree would pass (#1908).

    Legacy fallback preserves old histories, with the uncertainty on the wire.
    """
    rows, skipped = read_with_skipped(history_path)
    previous = _baseline_row(rows, internal_only)

    scope = "internal-only" if internal_only else "all modules"
    advice = seed_advice(history_path, internal_only=internal_only)

    delta = current - previous.overall if previous is not None else None
    passed = _passes(delta, tolerance, seeds=record or not rows)

    if record and passed:
        advice = "This run records one."

    reason = f"Compared with the most recent {scope} score."

    if previous is not None and previous.internal_only is None:
        reason = f"Legacy baseline: scope unknown; comparison may include a scope switch. {advice}"
    elif previous is None:
        reason = f"{_missing_note(scope, rows, skipped)}; nothing to compare. {advice}"

    return {
        **_previous_fields(previous),
        "current": current,
        "delta": delta,
        "tolerance": tolerance,
        "passed": passed,
        "reason": reason + _unrecorded_note(record, passed),
    }


def _passes(delta: float | None, tolerance: float, *, seeds: bool) -> bool:
    """With nothing to compare against, a run passes only if it may seed the scope."""
    return seeds if delta is None else not is_regression(delta, tolerance)


def _unrecorded_note(record: bool, passed: bool) -> str:
    return " Not recorded: the strict gate failed." if record and not passed else ""


def ordered_rows(rows: list[HistoryRow]) -> list[HistoryRow]:
    """Order timed rows by commit time; rows without it keep their file slots."""
    slots = [i for i, row in enumerate(rows) if row.committed_at is not None]
    if not slots:
        return list(rows)
    timed = sorted((rows[i] for i in slots), key=lambda row: _instant(row.committed_at or ""))
    out = list(rows)
    for slot, row in zip(slots, timed, strict=True):
        out[slot] = row
    return out


def _instant(value: str) -> float:
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def commit_timestamp(path: Path, commit: str | None) -> str | None:
    """The committed time of HEAD (or COMMIT) as UTC ISO-8601, when git knows it."""
    if commit is None:
        return None
    raw = _git(path, "show", "-s", "--format=%ct", commit)
    if raw is None:
        return None
    try:
        moment = dt.datetime.fromtimestamp(int(raw), dt.timezone.utc)
    except (ValueError, OverflowError):
        return None
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _baseline_row(rows: list[HistoryRow], internal_only: bool) -> HistoryRow | None:
    """The newest row of this scope, else the newest legacy row of unknown scope."""
    for scope in (internal_only, None):
        for row in reversed(ordered_rows(rows)):
            if row.internal_only is scope:
                return row
    return None


def _missing_note(scope: str, rows: list[HistoryRow], skipped: int) -> str:
    missing = f"no recorded score for {scope}" if rows else "no prior score recorded"
    return f"{missing} ({skipped} unreadable record(s) skipped)" if skipped else missing


def _previous_fields(previous: HistoryRow | None) -> dict:
    if previous is None:
        return {"previous": None, "previous_commit": None, "previous_timestamp": None}
    return {
        "previous": previous.overall,
        "previous_commit": previous.commit,
        "previous_timestamp": previous.timestamp,
    }


def git_metadata(path: Path) -> tuple[str | None, str | None]:
    """Best-effort git context: returns (commit_sha, branch_name).

    Each element is resolved independently and may be ``None`` on its own:
    a non-git path yields ``(None, None)``, a detached HEAD yields a real
    commit with ``branch=None``, and a partial git failure can leave either
    side ``None``. Callers (serialization, trend display) already treat the
    two as independently optional, so no atomicity is implied.
    """
    if not path.exists():
        return None, None

    commit = _git(path, "rev-parse", "HEAD")
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD")

    if branch == "HEAD":
        # Detached HEAD - leave branch unset rather than misreporting it.
        branch = None

    return commit, branch


def record_warning(path: Path, commit: str | None) -> str | None:
    """Why a row is being recorded with no commit, when git refused rather than had none."""
    why = head_failure(path) if commit is None else None
    return None if why is None else f"recorded without a commit or branch: {why}"


# --- internals ----------------------------------------------------------------


def _git(path: Path, *args: str) -> str | None:
    try:
        result = run_git_text(path, *args, timeout=2.0, errors="strict")
    except (FileNotFoundError, GitRunError):
        return None

    if result.returncode != 0:
        return None

    out = result.stdout.strip()
    return out or None


def row_to_dict(row: HistoryRow) -> dict:
    return {
        "timestamp": row.timestamp,
        "commit": row.commit,
        "branch": row.branch,
        "committed_at": row.committed_at,
        "internal_only": row.internal_only,
        "archy_version": row.archy_version,
        "score": {
            "overall": row.overall,
            "modularity": row.modularity,
            "acyclicity": row.acyclicity,
            "depth": row.depth,
            "equality": row.equality,
            "complexity": row.complexity,
        },
        "inputs": {
            "module_count": row.module_count,
            "edge_count": row.edge_count,
            "cycle_count": row.cycle_count,
            "tangle_ratio": row.tangle_ratio,
            "max_depth": row.max_depth,
            "community_count": row.community_count,
        },
    }


def _row_from_dict(data: object) -> HistoryRow | None:
    top = _as_str_keyed(data)
    if top is None:
        return None

    score = _as_str_keyed(top.get("score"))
    inputs = _as_str_keyed(top.get("inputs"))
    timestamp = top.get("timestamp")

    if score is None or inputs is None:
        return None
    if not isinstance(timestamp, str):
        return None

    internal_only = top.get("internal_only")
    if not isinstance(internal_only, bool | None):
        return None

    try:
        return HistoryRow(
            timestamp=timestamp,
            commit=_optional_str(top.get("commit")),
            branch=_optional_str(top.get("branch")),
            committed_at=_optional_str(top.get("committed_at")),
            internal_only=internal_only,
            archy_version=_optional_str(top.get("archy_version")),
            overall=_as_axis(score["overall"]),
            modularity=_as_axis(score["modularity"]),
            acyclicity=_as_axis(score["acyclicity"]),
            depth=_as_axis(score["depth"]),
            equality=_as_axis(score["equality"]),
            # complexity (v0.20) is None on rows written by older archy.
            complexity=_optional_axis(score.get("complexity")),
            module_count=_as_int(inputs["module_count"]),
            edge_count=_as_int(inputs["edge_count"]),
            cycle_count=_as_int(inputs["cycle_count"]),
            # tangle_ratio added in the v0.7.x post-tangle-ratio rollout;
            # rows from earlier archy versions don't have it and we just
            # default to 0.0 for trend display purposes.
            tangle_ratio=_as_float(inputs.get("tangle_ratio", 0.0)),
            max_depth=_as_int(inputs["max_depth"]),
            community_count=_as_int(inputs["community_count"]),
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _as_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"expected number, got {type(value).__name__}")

    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"expected finite number, got {value!r}")

    return out


def _as_axis(value: object) -> float:
    # Every score axis is defined on [0, 1] (see archy.score), so a value
    # outside that range is corruption, not a measurement. Accepting it
    # would let a hand-edited or torn row become the --strict baseline and
    # pass or fail every later run against a score that cannot exist (#1602).
    out = _as_float(value)
    if not 0.0 <= out <= 1.0:
        raise ValueError(f"expected score axis in [0, 1], got {value!r}")
    return out


def _optional_axis(value: object) -> float | None:
    out = _optional_float(value)
    if out is not None and not 0.0 <= out <= 1.0:
        raise ValueError(f"expected score axis in [0, 1], got {value!r}")
    return out


def _as_int(value: object) -> int:
    # Accept a float that encodes a whole number (e.g. 10.0): JSON has no
    # integer type distinct from number, so exporters, manual edits, and
    # other tools routinely write count fields as `10.0`. Rejecting those
    # silently dropped otherwise-valid rows. `bool` is an int subclass and
    # passes through unchanged, which is fine. A fractional float (10.5) is
    # still corruption and is rejected.
    if isinstance(value, bool):
        return int(value)

    if isinstance(value, int):
        return value

    if isinstance(value, float) and value.is_integer():
        return int(value)

    raise TypeError(f"expected int, got {type(value).__name__}")


def _as_str_keyed(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None

    out: dict[str, object] = {}

    for key, val in value.items():
        if not isinstance(key, str):
            return None
        out[key] = val

    return out


def _optional_str(value: object) -> str | None:
    if value is None:
        return None

    return value if isinstance(value, str) else None


def _optional_float(value: object) -> float | None:
    # Distinguish "field absent" (an older row that predates this field ->
    # None, keep the row) from "field present but not a number" (corruption ->
    # raise, so the row is dropped like any other corrupt required field).
    # Returning None for corruption would disguise it as a legitimately-old
    # row, which is the inconsistency this resolves.
    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"expected number or absent, got {type(value).__name__}")

    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"expected finite number or absent, got {value!r}")

    return out
