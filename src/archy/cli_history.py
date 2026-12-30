"""Commands over a project's score and findings: score, trend, snapshot, diff, cycles, simulate.

archy:owns        cycles, diff, score, simulate, snapshot, trend
archy:gates       exit 1 (config:result.strict), exit 1 (hardcoded),
                  exit 1 (param:strict)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.cli_app import (
    Refusal,
    _layer_config_errors,
    _load_graph,
    _load_graph_pair,
    _require,
    _scan_args_or_exit,
    format_option,
    main,
    path_argument,
)
from archy.cli_render_common import _gate_to_dict, _gate_to_text
from archy.cli_render_compare import _compare_to_markdown, _compare_to_text
from archy.cli_render_depth import _depth_chain_json
from archy.cli_render_github import diff_annotations, github_lines, inert_text
from archy.cli_render_history import (
    _cycle_scan_to_dict,
    _cycles_to_json,
    _cycles_to_text,
    _diff_to_text,
    _score_to_dict,
    _score_to_text,
    _simulate_to_text,
    _snapshot_to_text,
)
from archy.cycles import scan_cycles
from archy.depth_chain import find_depth_chain
from archy.diff import (
    CapturedSnapshot,
    Snapshot,
    compute_diff,
    create_baseline_command,
    default_baseline_path,
    missing_baseline_hint,
    read_snapshot,
    strict_baseline_problem,
    strict_verdict,
    take_snapshot,
    write_snapshot,
)
from archy.diff_models import depth_moved
from archy.diff_since import baseline_at_ref
from archy.diff_summary import summarize_diff
from archy.graph import _parse_project
from archy.graph_assemble import (
    assemble_graph,
    internal_module_count,
    internal_subgraph,
    zero_modules_reason,
)
from archy.graph_discovery import unmatched_excludes
from archy.graph_models import ScanTooLargeError
from archy.history import (
    _STRICT_GATE_NOT_RECORDED,
    git_metadata,
    read_with_skipped,
    record_warning,
    row_from_score,
    row_to_dict,
    score_gate,
)
from archy.history import append as append_history
from archy.layers_config import discover_config, health_rules
from archy.scan_config import (
    graph_kwargs,
    resolve_exclude_type_checking,
)
from archy.score import compute_score
from archy.score_compare import Surface, compare_to_ref
from archy.score_thresholds import TOLERANCE
from archy.simulate import SimulateOptions, find_simulate_with_moves
from archy.simulate_models import SimulateReport
from archy.simulate_move import MoveRefused
from archy.since_change import since_change
from archy.smell_diff import measured_for, with_smells
from archy.stale_baseline import shrunk, with_stale_baseline
from archy.state_paths import guard_state_file
from archy.strict_smells import with_smell_findings
from archy.trend import render_text as render_trend


@main.command()
@path_argument()
@format_option(
    choices=("text", "json", "markdown"),
    help="Output format. `markdown` needs --compare-to.",
)
@click.option(
    "--internal-only/--all",
    default=True,
    help="Restrict scoring to internal modules (default).",
)
@click.option(
    "--compare-to",
    default=None,
    metavar="REF",
    help=(
        "Report the findings added and resolved since this git ref (cycles, rule "
        "violations, function smells), then the score change. A report: it never "
        "fails on what it finds. Not with --strict, --strict-tolerance, --record "
        "or --all."
    ),
)
@click.option(
    "--record",
    is_flag=True,
    help=(
        "Append this score to .archy/history.jsonl for archy trend unless the strict gate fails."
    ),
)
@click.option(
    "--strict",
    is_flag=True,
    help=(
        "Compare against the most recent same-scope score (legacy fallback); exit 1 "
        "on a scope mismatch (unless --record) or a drop beyond --strict-tolerance. "
        "The score comes from .archy/history.jsonl (written by --record), not from "
        ".archy/baseline.json (written by archy snapshot, read by archy diff), so "
        "re-recording one does not move the other."
    ),
)
@click.option(
    "--strict-tolerance",
    type=float,
    default=TOLERANCE,
    show_default=True,
    help="Maximum allowed drop in overall score before --strict fails.",
)
@click.pass_context
@_layer_config_errors
def score(
    ctx: click.Context,
    path: Path,
    fmt: str,
    internal_only: bool,
    record: bool,
    strict: bool,
    strict_tolerance: float,
    compare_to: str | None,
) -> None:
    """Compute the composite architecture quality score for PATH."""
    if compare_to is not None:
        _refuse_with_compare_to(_compare_to_conflicts(ctx, strict, record, internal_only))
        _echo_comparison(path, compare_to, fmt=fmt)
        return
    if fmt == "markdown":
        raise click.UsageError("--format markdown renders a comparison; pass --compare-to REF.")
    _require(
        0.0 <= strict_tolerance <= 1.0,
        "strict-tolerance",
        "in [0, 1]",
        strict_tolerance,
    )

    if record:
        # Before anything is printed, so a refusal is the whole answer.
        guard_state_file(path / ".archy" / "history.jsonl")
    g = _load_graph(path, internal_only=internal_only)
    s = compute_score(g)
    _refuse_vacuous_score(path, s, record=record, strict=strict)

    history_path = path / ".archy" / "history.jsonl"
    # Strict reads BEFORE recording so the comparison is against the truly
    # previous run rather than the row we are about to append.
    gate = (
        score_gate(
            history_path, s.overall, strict_tolerance, internal_only=internal_only, record=record
        )
        if strict
        else None
    )

    gate_view = None if gate is None else _GateView(gate=gate, strict_tolerance=strict_tolerance)
    record_skipped = _STRICT_GATE_NOT_RECORDED if record and _gate_failed(gate) else None
    context = _git_for_record(path, g.graph, record and record_skipped is None)
    _echo_score(s, gate_view, fmt=fmt, graph=g, record_skipped=record_skipped)
    if record and record_skipped is None:
        _record_score(s, history_path, context, internal_only=internal_only)
    if _gate_failed(gate):
        sys.exit(1)


def _gate_failed(gate: dict | None) -> bool:
    """A `--strict` gate ran (it is `None` otherwise) and did not pass."""
    return gate is not None and not gate["passed"]


def _compare_to_conflicts(
    ctx: click.Context, strict: bool, record: bool, internal_only: bool
) -> dict[str, bool]:
    """Each flag `--compare-to` cannot be combined with, and whether it was given."""
    tolerance_source = ctx.get_parameter_source("strict_tolerance")
    return {
        "--strict": strict,
        "--strict-tolerance": tolerance_source is not click.core.ParameterSource.DEFAULT,
        "--record": record,
        "--all": not internal_only,
    }


def _refuse_with_compare_to(given: dict[str, bool]) -> None:
    if used := [flag for flag, on in given.items() if on]:
        raise click.UsageError(
            f"--compare-to only reports a change, so it cannot be combined with {', '.join(used)}."
        )


def _echo_comparison(path: Path, ref: str, *, fmt: str) -> None:
    try:
        surface = Surface(
            load_pair=_ref_graph_pair,
            scan=graph_kwargs,
            option="--compare-to",
            load_baseline=baseline_at_ref,
        )
        compared = compare_to_ref(path, ref, surface)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    comparison = compared.comparison
    current = compared.current
    graph = compared.graph
    if fmt == "json":
        payload = _score_to_dict(
            current.score,
            tuple(graph.graph.get("namespace_gaps", ())),
            unreadable_dirs=comparison.unreadable_dirs,
            unparsed_files=comparison.unparsed_files,
        )
        payload["unmatched_excludes"] = list(unmatched_excludes(path, **graph_kwargs(path)))
        payload["depth_chain"] = _depth_chain_json(find_depth_chain(graph))
        payload["comparison"] = comparison.model_dump(mode="json")
        payload["record_warning"] = None  # --compare-to never records
        payload["record_skipped"] = None
        click.echo(json.dumps(payload, indent=2, sort_keys=True))
    elif fmt == "markdown":
        click.echo(_compare_to_markdown(comparison))
    else:
        click.echo(_compare_to_text(comparison))


def _ref_graph_pair(path: Path):
    """`_load_graph_pair`, raising what `compare_to_ref` reports when the base cannot be scanned."""
    try:
        return _load_graph_pair(path)
    except click.ClickException as exc:
        raise ValueError(exc.message) from exc


def _refuse_vacuous_score(path: Path, s, *, record: bool, strict: bool) -> None:
    if s.inputs.module_count != 0:
        return
    if not (record or strict):
        return
    # A vacuous 1.000 recorded to history reads as an improvement to every
    # later `--strict` run, and `--strict` over it passes by construction (#523).
    raise Refusal(
        f"{zero_modules_reason(path, 'scored')}; refusing to "
        f"{'record' if record else 'gate against history'}"
    )


class _GateView(BaseModel):
    """A `--strict` score gate with the tolerance it was run at, ready to render."""

    model_config = ConfigDict(frozen=True)

    gate: dict[str, object]
    strict_tolerance: float

    def as_dict(self) -> dict:
        return _gate_to_dict(self.gate, self.strict_tolerance)

    def as_text(self) -> str:
        return _gate_to_text(self.gate, self.strict_tolerance)


def _echo_score(s, gate: _GateView | None, *, fmt: str, graph, record_skipped: str | None) -> None:
    """`graph` is the scanned one `s` was computed from."""
    scan = graph.graph
    depth_chain = find_depth_chain(graph)
    namespace_gaps = tuple(scan.get("namespace_gaps", ()))
    if fmt == "json":
        payload = _score_to_dict(
            s,
            namespace_gaps,
            unreadable_dirs=tuple(scan.get("unreadable_dirs", ())),
            unparsed_files=tuple(scan.get("unparsed_files", ())),
        )
        root = Path(scan["root"])
        payload["unmatched_excludes"] = list(unmatched_excludes(root, **graph_kwargs(root)))
        payload["depth_chain"] = _depth_chain_json(depth_chain)
        payload["record_warning"] = scan.get("record_warning")
        payload["record_skipped"] = record_skipped
        if gate is not None:
            payload["gate"] = gate.as_dict()
        click.echo(json.dumps(payload, indent=2, sort_keys=True))
        return
    click.echo(_score_to_text(s, namespace_gaps, depth_chain))
    if gate is not None:
        click.echo("")
        click.echo(gate.as_text())
    if record_skipped is not None:
        click.echo(f"# not recorded: {record_skipped}")


def _git_for_record(path: Path, scan: dict, record: bool) -> tuple[str | None, str | None]:
    """The commit and branch a recorded row carries, warning when git refused to say."""
    if not record:
        return None, None
    commit, branch = git_metadata(path)
    if (why := record_warning(path, commit)) is not None:
        scan["record_warning"] = why
        click.echo(f"[archy] warning: {why}", err=True)
    return commit, branch


def _record_score(
    s, history_path: Path, context: tuple[str | None, str | None], *, internal_only: bool
) -> None:
    commit, branch = context
    append_history(
        history_path, row_from_score(s, commit=commit, branch=branch, internal_only=internal_only)
    )


@main.command()
@path_argument()
@click.option(
    "--last",
    "last_n",
    type=int,
    default=10,
    show_default=True,
    help="Number of most-recent records to display.",
)
@format_option()
def trend(path: Path, last_n: int, fmt: str) -> None:
    """Show the archy score trend for PATH (reads .archy/history.jsonl)."""
    _require(last_n >= 1, "last", ">= 1", last_n)

    rows, skipped = read_with_skipped(path / ".archy" / "history.jsonl")
    if fmt == "json":
        if skipped:
            click.echo(f"# {skipped} unreadable record(s) skipped.", err=True)
        window = rows[-last_n:]
        click.echo(
            json.dumps(
                [row_to_dict(r) for r in window],
                allow_nan=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        click.echo(render_trend(rows, last_n=last_n, skipped=skipped))


_SHRINK_ONLY = "archy.snapshot.shrink_only"


def _remember_shrink_only(ctx: click.Context, _param: click.Parameter, value: bool) -> bool:
    """Keep `--shrink-only` out of `snapshot`'s signature: it is one more mode of that command."""
    ctx.meta[_SHRINK_ONLY] = value
    return value


@main.command()
@path_argument()
@click.option(
    "--out",
    "out_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Where to write the snapshot. Defaults to PATH/.archy/baseline.json.",
)
@click.option(
    "--findings-only",
    is_flag=True,
    default=False,
    help=(
        "Write only the findings (cycles, violations, module list, rules fingerprint), "
        "sorted, with no score or line numbers: the form to commit as the "
        "`diff --strict` baseline."
    ),
)
@click.option(
    "--with-smells",
    is_flag=True,
    default=False,
    help=(
        "With --findings-only, also record the function smells so `diff --baseline` can "
        "compare them. Opt-in: a function's body fingerprint changes on every edit, so "
        "the committed file changes more often."
    ),
)
@click.option(
    "--shrink-only",
    is_flag=True,
    default=False,
    expose_value=False,
    callback=_remember_shrink_only,
    help=(
        "Rewrite the committed --findings-only baseline at --out (or the default path) "
        "without the findings that no longer exist, and never add one. It locks in a "
        "fix: a finding left in the file would pass as carried if it came back."
    ),
)
@_layer_config_errors
def snapshot(path: Path, out_path: Path | None, findings_only: bool, with_smells: bool) -> None:
    """Capture score, cycles, and layer violations as a baseline for `archy diff`."""
    if with_smells and not findings_only:
        raise click.UsageError(
            "--with-smells applies to --findings-only; a full snapshot records smells already."
        )
    if click.get_current_context().meta.get(_SHRINK_ONLY):
        _shrink_baseline(path, out_path or default_baseline_path(path), with_smells)
        return
    snap = _capture_current(path)
    snap = _stored_snapshot_or_exit(snap, path, findings_only=findings_only and not with_smells)
    target = out_path or default_baseline_path(path)
    write_snapshot(snap, target, findings_only=findings_only, with_smells=with_smells)
    click.echo(f"# baseline written to {target}")
    click.echo(_snapshot_to_text(snap))


def _read_snapshot_or_exit(target: Path) -> Snapshot | None:
    """`read_snapshot`, with an unreadable file reported as the command's error."""
    try:
        return read_snapshot(target)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc


def _stored_snapshot_or_exit(snap: CapturedSnapshot, path: Path, *, findings_only: bool):
    """`_smells_to_store` with a bad `health.paths` section as the CLI refusal."""
    try:
        return _smells_to_store(snap, path, findings_only=findings_only)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc


def _capture_current(path: Path) -> CapturedSnapshot:
    """The tree at `path` as a snapshot, under the rules `archy.yaml` there declares."""
    g, full = _load_graph_pair(path)
    return take_snapshot(g, config_path=discover_config(path), scan_root=path, reach_graph=full)


def _measured_or_exit(baseline, current, path: Path, *, since: str | None):
    """`measured_for` with a bad `health.paths` section reported as the CLI refusal."""
    try:
        return measured_for(
            baseline.smells,
            current,
            lambda snap: with_smells(snap, path, graph_kwargs(path), git_visible=since is not None),
            health_rules(path),
        )
    except ValueError as exc:
        raise Refusal(str(exc)) from exc


def _baseline_to_shrink(path: Path, target: Path, with_smells: bool) -> Snapshot:
    """The findings-only baseline at `target`, or an error.

    `--with-smells` is a usage error; a missing or full-snapshot file is an error naming the
    command that creates the baseline.
    """
    if with_smells:
        raise click.UsageError(
            "--shrink-only only removes findings; --with-smells would record new ones."
        )
    baseline = _read_snapshot_or_exit(target)
    if baseline is not None and baseline.findings_only:
        return baseline
    what = "not there" if baseline is None else "a full snapshot"
    raise Refusal(
        f"--shrink-only rewrites a --findings-only baseline, and {target} is {what}; "
        f"create one with `{create_baseline_command(path, target)}`."
    )


def _shrink_baseline(path: Path, target: Path, with_smells: bool) -> None:
    """`snapshot --shrink-only`: drop the findings `target` records that are fixed (#1182)."""
    baseline = _baseline_to_shrink(path, target, with_smells)
    current = _capture_current(path)
    kept, dropped = shrunk(baseline, current)
    if not dropped:
        click.echo(f"# {target} has no fixed findings to remove")
        return
    write_snapshot(kept, target, findings_only=True, with_smells=kept.smells is not None)
    click.echo(f"# {dropped} fixed finding(s) removed from {target}")


def _smells_to_store(snap: CapturedSnapshot, path: Path, *, findings_only: bool):
    """`snap` with its smells, unless the file cannot hold them: then none are looked for."""
    if findings_only:
        return snap
    return with_smells(snap, path, graph_kwargs(path))


def _baseline_at_ref_or_exit(path: Path, ref: str, baseline_path: Path | None):
    if baseline_path is not None:
        raise click.UsageError(
            "--since reads the baseline from git, so it cannot be combined with --baseline."
        )
    try:
        return baseline_at_ref(path, ref, _ref_graph_pair, graph_kwargs)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc


def _ratchet_baseline(since: str | None, target: Path) -> tuple[Path | None, str]:
    """`(file, label)` the ratchet is told about: no file and the ref, or the committed file."""
    return (None, since) if since else (target, str(target))


def _read_baseline_or_exit(path: Path, target: Path, baseline_path: Path | None, *, strict: bool):
    if strict and (
        problem := strict_baseline_problem(path, target, suggested=Path("archy-baseline.json"))
    ):
        raise click.UsageError(problem)
    baseline = _read_snapshot_or_exit(target)
    if baseline is None:
        raise Refusal(missing_baseline_hint(path, target, committed=baseline_path is not None))
    return baseline


class _DiffRequest(BaseModel):
    """Where `archy diff` takes its baseline from, and whether it is a `--strict` ratchet."""

    model_config = ConfigDict(frozen=True)

    path: Path
    baseline_path: Path | None
    since: str | None
    strict: bool

    @property
    def target(self) -> Path:
        return self.baseline_path or default_baseline_path(self.path)

    @property
    def unanchored_strict(self) -> bool:
        """`--strict` with neither a committed file nor a git ref to ratchet against."""
        return self.strict and self.baseline_path is None and self.since is None

    def refuse_unanchored_strict(self) -> None:
        if not self.unanchored_strict:
            return
        # `.archy/baseline.json` is what `archy snapshot` (and the MCP
        # `archy_snapshot` an agent is told to call per task) overwrites. A
        # gate reading it would let any re-snapshot grandfather a new cycle.
        raise click.UsageError(
            "--strict needs --baseline pointing at a committed file (create one with "
            f"`{create_baseline_command(self.path, Path('archy-baseline.json'))}`); it never "
            "reads .archy/baseline.json, which `archy snapshot` overwrites."
        )

    def read_baseline(self):
        if self.since is not None:
            return _baseline_at_ref_or_exit(self.path, self.since, self.baseline_path)
        return _read_baseline_or_exit(
            self.path, self.target, self.baseline_path, strict=self.strict
        )


@main.command()
@path_argument()
@click.option(
    "--baseline",
    "baseline_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to a baseline JSON. Defaults to PATH/.archy/baseline.json.",
)
@click.option(
    "--since",
    default=None,
    metavar="REF",
    help=(
        "Compare against the project as it was at this git ref (`HEAD` for the "
        "uncommitted work), read from git into a temporary directory: no snapshot "
        "needed, and your working tree and index are not touched. With --strict "
        "the ref is the ratchet's baseline. Not with --baseline."
    ),
)
@format_option(
    choices=("text", "json", "github"),
    help=(
        "Output format. `github` prints the text report after one GitHub workflow "
        "command per added finding, which GitHub shows as an annotation on the pull "
        "request's diff (errors under --strict, otherwise warnings)."
    ),
)
@click.option(
    "--top",
    "top_n",
    type=int,
    default=5,
    help="Max items shown per regression / improvement list in the summary.",
)
@click.option(
    "--strict",
    is_flag=True,
    default=False,
    help=(
        "Exit 1 on a cycle, layer violation or required-reach violation the baseline "
        "does not carry, or when "
        "archy.yaml removes or narrows a rule the baseline fingerprint records. "
        "Never on score. Requires --baseline (a committed file, never "
        ".archy/baseline.json) or --since (a git ref)."
    ),
)
@click.option(
    "--strict-smells",
    is_flag=True,
    default=False,
    help=(
        "With --strict, also exit 1 on a function smell the baseline does not carry, "
        "or on one a removed `# archy: disable` directive exposes. "
        "Off by default: a gained smell is only reported (a warning under --format "
        "github). With a baseline that cannot compare smells the verdict says so "
        "and the other gates decide."
    ),
)
@_layer_config_errors
def diff(
    path: Path,
    baseline_path: Path | None,
    since: str | None,
    fmt: str,
    top_n: int,
    strict: bool,
    strict_smells: bool,
) -> None:
    """Compare current state against a baseline snapshot, or against a git ref (--since).

    Reports a risk-weighted summary (headline + top regressions / improvements),
    per-component score deltas, newly added cycles/violations, and any
    cycles/violations that have been resolved since the baseline.

    Also lists the function smells (see `archy health`) gained and cleared since
    the baseline. That part is a report: it never changes the exit code, unless
    --strict-smells is also given.

    With --strict, it is a ratchet for a codebase that already has cycles or
    violations: findings the baseline records are carried, new ones fail.
    """
    # Validate before the baseline is read so a bad --top fails fast and
    # consistently (a non-positive value otherwise silently truncated the
    # list: --top 0 dropped the whole section, --top -1 the last regression).
    # Every other --top flag refuses values below 1.
    _require(top_n >= 1, "top", ">= 1", top_n)
    if strict_smells and not strict:
        raise click.UsageError("--strict-smells applies to --strict; add --strict.")
    req = _DiffRequest(path=path, baseline_path=baseline_path, since=since, strict=strict)
    req.refuse_unanchored_strict()
    baseline = req.read_baseline()
    g, full = _load_graph_pair(path)
    config_path = discover_config(path)
    current = take_snapshot(g, config_path=config_path, scan_root=path, reach_graph=full)
    current = _measured_or_exit(baseline, current, path, since=since)
    result = compute_diff(baseline, current)
    update: dict[str, object] = {
        "summary": summarize_diff(result, g, top_n=top_n),
        "unreadable_dirs": tuple(g.graph.get("unreadable_dirs", ())),
        "unparsed_files": tuple(g.graph.get("unparsed_files", ())),
    }
    update["since_change"] = since_change(path, since)
    update["depth_chain"] = find_depth_chain(g) if depth_moved(result.score_delta) else None
    if strict:
        ratchet_file, label = _ratchet_baseline(since, req.target)
        update["strict"] = strict_verdict(
            baseline,
            current,
            graph=full,
            root=path,
            target=ratchet_file,
            label=label,
            config_path=config_path,
            location_root=path if fmt == "json" else Path.cwd(),
        )
        if strict_smells:
            update["strict"] = with_smell_findings(update["strict"], result.smells)
    result = result.model_copy(update=update)
    result = with_stale_baseline(result, baseline, root=path, target=None if since else req.target)
    _echo_diff(result, fmt, path, strict=strict)
    if result.strict is not None and not result.strict.passed:
        sys.exit(1)


def _echo_diff(result, fmt: str, path: Path, *, strict: bool) -> None:
    if fmt == "json":
        click.echo(result.model_dump_json(indent=2))
        return
    if fmt == "github":
        for line in github_lines(diff_annotations(result, strict=strict, root=path)):
            click.echo(line)
        click.echo(inert_text(_diff_to_text(result)))
        return
    click.echo(_diff_to_text(result))


@main.command()
@path_argument()
@format_option()
@click.option(
    "--internal-only/--all",
    default=True,
    help="Restrict cycle detection to internal modules (the default).",
)
@click.option(
    "--min-size",
    type=int,
    default=2,
    show_default=True,
    help="Minimum SCC size to report.",
)
@click.option(
    "--strict",
    is_flag=True,
    help="Exit non-zero if any cycles are found.",
)
@click.option(
    "--exclude-type-checking/--include-type-checking",
    "exclude_type_checking",
    default=None,
    help=(
        "Leave out imports that sit under `if TYPE_CHECKING:`, which never run. "
        "Default: archy.yaml's `exclude_type_checking_imports`, else off. "
        "With it on, JSON output becomes an object carrying the excluded-edge count."
    ),
)
@_layer_config_errors
def cycles(
    path: Path,
    fmt: str,
    internal_only: bool,
    min_size: int,
    strict: bool,
    exclude_type_checking: bool | None,
) -> None:
    """Find import cycles in a Python project rooted at PATH."""
    _require(min_size >= 1, "min-size", ">= 1", min_size)

    g = _load_graph(path, internal_only=internal_only)
    exclude = resolve_exclude_type_checking(path, exclude_type_checking)

    scan = scan_cycles(g, min_size=min_size, exclude_type_checking=exclude)
    found = list(scan.cycles)
    # A scan that found no internal module checked nothing (#523). The list stays
    # `[]` on stdout so JSON consumers see no shape change; the reason goes to
    # stderr, and `--strict` refuses rather than pass over nothing.
    no_modules = zero_modules_reason(path, "checked") if internal_module_count(g) == 0 else None

    if fmt == "json":
        click.echo(json.dumps(_cycles_payload(scan, exclude), indent=2, sort_keys=True))
        if no_modules is not None and not strict:
            click.echo(f"warning: {no_modules}", err=True)
    else:
        click.echo(_cycles_text(scan, min_size, exclude, no_modules))

    _exit_for_cycles(found, no_modules, strict=strict)


def _cycles_payload(scan, exclude: bool):
    """The object shape carries a flag's trace (#520) or a namespace gap (#586),
    since a bare `[]` would leave neither visible; otherwise the list stays."""
    if exclude or scan.has_scan_notes:
        return _cycle_scan_to_dict(scan)
    return _cycles_to_json(list(scan.cycles))


def _cycles_text(scan, min_size: int, exclude: bool, no_modules: str | None) -> str:
    return _cycles_to_text(
        list(scan.cycles),
        min_size,
        excluded=scan.excluded_type_checking_edges if exclude else None,
        no_modules=no_modules,
        namespace_gaps=scan.namespace_gaps,
    )


def _exit_for_cycles(found: list, no_modules: str | None, *, strict: bool) -> None:
    if strict and no_modules is not None:
        raise Refusal(no_modules)
    if strict and found:
        sys.exit(1)


@main.command()
@path_argument()
@click.option(
    "--add",
    "add_specs",
    metavar="SRC:DST",
    multiple=True,
    help="Hypothetical import edge to add (module or file paths). Repeatable.",
)
@click.option(
    "--remove",
    "remove_specs",
    metavar="SRC:DST",
    multiple=True,
    help="Hypothetical import edge to remove. Repeatable.",
)
@click.option(
    "--move",
    "move_specs",
    metavar="SRC:NEW",
    multiple=True,
    help="Hypothetical move or rename of a module or package (path or name) to a "
    "new module name. Applied before --add/--remove. Repeatable.",
)
@format_option()
@_layer_config_errors
def simulate(path: Path, fmt: str, **specs: tuple[str, ...]) -> None:
    """Predict the structural consequence of an import-edge delta or move, no files written.

    Apply a hypothetical `--add`/`--remove` of import edges to an in-memory copy
    of the graph and report the new/resolved cycles, cycle-closing edges, new layer
    rules broken, per-axis score delta, and blast-radius change, before you edit.
    `--move` renames the module and rewrites every import of it first; what it
    cannot rewrite faithfully is listed as unresolved.
    """
    result = _simulate(path, specs)
    if fmt == "json":
        click.echo(result.model_dump_json(indent=2))
    else:
        click.echo(_simulate_to_text(result))


def _simulate(path: Path, specs: dict[str, tuple[str, ...]]) -> SimulateReport:
    try:
        return find_simulate_with_moves(*_simulation_inputs(path, specs))
    except (MoveRefused, ScanTooLargeError) as err:
        raise Refusal(str(err)) from err


def _simulation_inputs(
    path: Path, specs: dict[str, tuple[str, ...]]
) -> tuple[nx.DiGraph, list[tuple[str, str]], SimulateOptions]:
    # Loaded first, so a broken archy.yaml is what an empty request reports.
    parsed = None
    if specs["move_specs"]:
        # A move rewrites imports in the parse results, which the graph alone loses.
        modules, results, unreadable = _parse_project(path, **_scan_args_or_exit(path))
        full = assemble_graph(path, modules, results, unreadable_dirs=unreadable)
        g = internal_subgraph(full)
        parsed = (tuple(modules), results)
    else:
        g, full = _load_graph_pair(path)
    if not any(specs.values()):
        # An empty delta used to report coverage "complete" / +0.000 (#661).
        raise click.UsageError("pass at least one --add or --remove (or --move)")
    pairs = {name: [_parse_edge_spec(s) for s in values] for name, values in specs.items()}
    options = SimulateOptions(
        add=tuple(pairs["add_specs"]),
        remove=tuple(pairs["remove_specs"]),
        config_path=discover_config(path),
        project_root=path,
        reach_graph=full,
        parsed=parsed,
    )
    return g, pairs["move_specs"], options


def _parse_edge_spec(spec: str) -> tuple[str, str]:
    """Split a `SRC:DST` CLI edge, or a `SRC:NEW` move, into its two names.

    Qualnames use dots, so `:` is an unambiguous separator between them.
    File paths containing `:` (e.g. a Windows drive) are not supported on the
    CLI; use the MCP `{from, to}` form for those.
    """
    parts = spec.split(":")
    if len(parts) != 2 or not all(parts):
        raise click.BadParameter(f"expected SRC:DST, got {spec!r}")
    return (parts[0], parts[1])
