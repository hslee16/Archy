"""Commands that check a project against its rules: `check` and `contracts`.

archy:owns        check, contracts
archy:gates       exit 1 (hardcoded), exit 2 (hardcoded), non-zero exit (hardcoded)
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import click
import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.cli_app import Refusal, format_option, main, path_argument
from archy.cli_render_check import (
    ContractsOutcome,
    _contracts_handoff_to_text,
    _contracts_outcome_to_dict,
    _contracts_outcome_to_text,
    _contracts_to_dict,
    _contracts_to_text,
    _coverage_to_json,
    _coverage_to_text,
    _excluded_type_checking_to_text,
    _forbid_not_run,
    _pattern_hints_to_text,
    _presence_to_text,
    _reach_violations_to_text,
    _sdp_violations_to_json,
    _sdp_violations_to_text,
    _violations_to_json,
    _violations_to_text,
    cli_handoff,
)
from archy.cli_render_github import check_annotations, github_lines, inert_text
from archy.cli_render_history import _namespace_gap_lines, _namespace_gaps_to_json
from archy.contracts import (
    ContractsConfigError,
    ContractsNotAvailable,
    run_contracts,
)
from archy.forbid_handoff import no_verdict
from archy.graph import build_graph
from archy.graph_discovery import unmatched_excludes
from archy.graph_models import LayerConfigError
from archy.layers_check import (
    compute_coverage,
    count_excluded_type_checking,
    find_reach_violations,
    find_sdp_violations,
    find_violations,
)
from archy.layers_config import discover_config, load_config
from archy.layers_models import LayerConfig, LayerCoverage, ReachViolation, SdpViolation, Violation
from archy.scan_caveats import NamespaceGap, scan_caveats
from archy.scan_config import (
    scan_kwargs,
)


@main.command()
@path_argument()
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Path to archy.yaml. Discovered from PATH upward if omitted.",
)
@format_option(
    choices=("text", "json", "github"),
    help=(
        "Output format. `github` prints the text report after one GitHub workflow "
        "error per finding that fails the check, which GitHub shows as an annotation "
        "on the pull request's diff, plus a warning for each file that did not "
        "parse cleanly."
    ),
)
@click.option(
    "--show-unlayered",
    is_flag=True,
    default=False,
    help="List every module that matches no declared layer.",
)
@click.option(
    "--contracts",
    "with_contracts",
    is_flag=True,
    default=False,
    help="Also evaluate `forbid` rules transitively via import-linter, which sees paths a "
    "direct-edge check cannot. Reported alongside; it does not change the exit code.",
)
@click.option(
    "--contracts-config",
    "contracts_config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Explicit import-linter config path for --contracts (default: discovered, else derived "
    "from the `forbid:` rules of the config being checked).",
)
def check(
    path: Path,
    config_path: Path | None,
    fmt: str,
    show_unlayered: bool,
    with_contracts: bool,
    contracts_config: Path | None,
) -> None:
    """Check the project at PATH against layer rules in archy.yaml.

    Exits 0 if there are no violations, 1 otherwise.

    `--contracts` adds the transitive verdict from import-linter. It is
    REPORTED, never gated on: a direct-edge violation and a transitive reach are
    different findings, and silently failing builds on the second because the
    flag was passed would change what a green check has always meant. The MCP
    tool has nested contracts under `archy_check(contracts=True)` since v0.41;
    this is the same capability on the command line, where it was missing.
    """
    config_path, config = _check_config_for(fmt, path, config_path)
    run = _check_scan(path, config_path, config, with_contracts, contracts_config)

    if fmt == "json":
        click.echo(json.dumps(_check_payload(run), indent=2, sort_keys=True))
    elif fmt == "github":
        _echo_check_github(run, path, show_unlayered=show_unlayered)
    else:
        _echo_check_text(run, show_unlayered=show_unlayered)
    if _check_fails(run):
        sys.exit(1)


def _check_config_for(fmt: str, path: Path, config_path: Path | None) -> tuple[Path, LayerConfig]:
    """`_check_config`, with a refusal made inert for the format that a runner reads."""
    try:
        return _check_config(path, config_path)
    except LayerConfigError as exc:
        if fmt != "github":
            raise
        # The message can quote the config, which the runner would read.
        raise LayerConfigError(inert_text(str(exc))) from exc


def _echo_check_github(run: _CheckRun, path: Path, *, show_unlayered: bool) -> None:
    """The annotations, then the text report with its workflow commands disarmed."""
    presence_failure = (
        f"FAIL: {run.coverage.layers_present} layer(s) present, "
        f"min_layers_present is {run.config.min_layers_present}"
        if run.presence_fails
        else None
    )
    for line in github_lines(
        check_annotations(
            run.violations,
            run.reach_violations,
            root=path,
            sdp_violations=run.sdp_violations if run.config.sdp.mode == "error" else (),
            presence_failure=presence_failure,
            unparsed_files=run.unparsed_files,
        )
    ):
        click.echo(line)
    with contextlib.redirect_stdout(io.StringIO()) as report:
        _echo_check_text(run, show_unlayered=show_unlayered)
    click.echo(inert_text(report.getvalue()), nl=False)


class _CheckRun(BaseModel):
    """Everything `check` found, so the renderers and the exit decision share one value."""

    model_config = ConfigDict(frozen=True)

    config_path: Path
    config: LayerConfig
    coverage: LayerCoverage
    violations: tuple[Violation, ...]
    # Type-only violations the config told `forbid` to leave out (#1942).
    type_checking_violations_excluded: int = 0
    reach_violations: tuple[ReachViolation, ...]
    sdp_violations: tuple[SdpViolation, ...]
    presence_fails: bool
    contracts: ContractsOutcome | None = None
    # Namespace directories imports point at that no root names (#586): a clean
    # verdict beside one is a graph that was never joined.
    namespace_gaps: tuple[NamespaceGap, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    unparsed_files: tuple[str, ...] = ()
    unmatched_excludes: tuple[str, ...] = ()


def _check_config(path: Path, config_path: Path | None) -> tuple[Path, LayerConfig]:
    if config_path is None:
        discovered = discover_config(path)
        if discovered is None:
            raise Refusal(
                f"no archy.yaml found near {path}; pass --config or create one at the project root."
            )
        config_path = discovered
    return config_path, load_config(config_path, scan_root=path)


def _check_scan(
    path: Path,
    config_path: Path,
    config: LayerConfig,
    with_contracts: bool,
    contracts_config: Path | None,
) -> _CheckRun:
    scan = scan_kwargs(config)
    g = build_graph(path, **scan)
    violations = find_violations(g, config)
    reach_violations = find_reach_violations(g, config)

    coverage = compute_coverage(g, config)

    sdp_violations: tuple[SdpViolation, ...] = ()
    if config.sdp.enabled:
        sdp_violations = tuple(find_sdp_violations(g, tolerance=config.sdp.tolerance))

    presence_fails = (
        config.min_layers_present is not None
        and coverage.layers_present < config.min_layers_present
    )
    return _CheckRun(
        config_path=config_path,
        config=config,
        coverage=coverage,
        violations=tuple(violations),
        type_checking_violations_excluded=count_excluded_type_checking(g, config),
        reach_violations=tuple(reach_violations),
        sdp_violations=sdp_violations,
        presence_fails=presence_fails,
        namespace_gaps=scan_caveats(g).namespace_gaps,
        unreadable_dirs=scan_caveats(g).unreadable_dirs,
        unparsed_files=scan_caveats(g).unparsed_files,
        unmatched_excludes=unmatched_excludes(
            path, ignored_dirs=scan["ignored_dirs"], extra_roots=scan["extra_roots"]
        ),
        contracts=_run_check_contracts(path, contracts_config, config_path, graph=g)
        if with_contracts
        else None,
    )


def _check_transitive(run: _CheckRun) -> tuple[bool, str | None]:
    """`(transitive_checked, transitive_unverified_reason)` for `check`."""
    checked = _transitive_checked(run.contracts)
    reason = (
        None
        if checked
        else _transitive_unverified_reason(
            run.config,
            run.coverage,
            list(run.violations),
            no_verdict_error=_no_verdict_error(run.contracts),
            unverifiable=_unverifiable_contracts(run.contracts),
            no_contracts=_no_contracts_reason(run.contracts),
        )
    )
    if skipped := _forbid_not_run(run.config, run.contracts):
        return False, f"{reason} {skipped}" if reason else skipped
    if no_rules_reason := run.config.no_rules_reason():
        if reason is None and (error := _no_verdict_error(run.contracts)) is not None:
            reason = no_verdict(cli_handoff("check").flag, error)
        reason = f"{no_rules_reason}." + (f" {reason}" if reason else "")
    elif not checked and reason is None and (error := _no_verdict_error(run.contracts)) is not None:
        reason = no_verdict(cli_handoff("check").flag, error)
    return checked, reason


def _check_payload(run: _CheckRun) -> dict:
    checked, reason = _check_transitive(run)
    payload = {
        "passed": not _check_fails(run),
        "config_path": str(run.config_path),
        "violations": _violations_to_json(list(run.violations)),
        "type_checking_violations_excluded": run.type_checking_violations_excluded,
        "required_violations": [v.model_dump(mode="json") for v in run.reach_violations],
        "sdp_violations": _sdp_violations_to_json(list(run.sdp_violations)),
        "sdp_enabled": run.config.sdp.enabled,
        "sdp_mode": run.config.sdp.mode,
        "coverage": _coverage_to_json(run.coverage),
        "min_layers_present": run.config.min_layers_present,
        "presence_fails": run.presence_fails,
        "namespace_gaps": _namespace_gaps_to_json(run.namespace_gaps),
        "unreadable_dirs": list(run.unreadable_dirs),
        "unparsed_files": list(run.unparsed_files),
        "unmatched_excludes": list(run.unmatched_excludes),
        # A clean verdict has to say what it looked at. The text output has
        # carried this since v0.46 and the JSON did not, so a machine reader
        # could not tell "checked transitively and clean" from "never
        # looked" (#343).
        "transitive_checked": checked,
        "transitive_unverified_reason": reason,
    }
    if run.contracts is not None:
        payload["contracts"] = _contracts_outcome_to_dict(run.contracts)
    return payload


def _echo_check_text(run: _CheckRun, *, show_unlayered: bool) -> None:
    config, coverage = run.config, run.coverage
    click.echo(_violations_to_text(list(run.violations), run.config_path, coverage, config))
    _echo_if(_excluded_type_checking_to_text(run.type_checking_violations_excluded))
    if config.required:
        click.echo(_reach_violations_to_text(list(run.reach_violations), config.required))
    click.echo(_coverage_to_text(coverage))
    _echo_lines(_namespace_gap_lines(run.namespace_gaps))
    _echo_if(_pattern_hints_to_text(coverage))
    if run.contracts is None:
        _echo_if(_contracts_handoff_to_text(config, coverage, list(run.violations)))
    _echo_if(_presence_to_text(coverage, config.min_layers_present))
    if show_unlayered:
        _echo_lines(f"#     {module}" for module in coverage.unlayered_modules)
    if config.sdp.enabled:
        _echo_sdp_section(run)
    if run.contracts is not None:
        click.echo("")
        click.echo(_contracts_outcome_to_text(run.contracts))
        if skipped := _forbid_not_run(config, run.contracts):
            click.echo(f"# not verified: {skipped}")


def _echo_lines(lines: Iterable[str]) -> None:
    for line in lines:
        click.echo(line)


def _echo_if(text: str | None) -> None:
    """Echo `text` unless it is empty or None, as a renderer that has nothing to say."""
    if text:
        click.echo(text)


def _echo_sdp_section(run: _CheckRun) -> None:
    sdp = run.config.sdp
    click.echo("")
    click.echo(_sdp_violations_to_text(list(run.sdp_violations), sdp.tolerance))
    if run.sdp_violations and sdp.mode == "warn":
        click.echo("# (sdp.mode=warn; not failing the gate)")


def _check_fails(run: _CheckRun) -> bool:
    sdp_fails = bool(run.sdp_violations) and run.config.sdp.mode == "error"
    # Required-reach failures gate like forbid violations do. They are opt-in
    # (`required:` is absent from every config that predates the feature), so
    # nothing that passed before can start failing.
    reach_fails = bool(run.reach_violations)
    # A presence shortfall fails the gate like a violation does. Forbidding
    # edges between layers says nothing about whether the layers exist, and a
    # codebase that collapsed them into one module satisfies every forbid rule
    # by having no cross-layer edges at all.
    return bool(run.violations) or reach_fails or sdp_fails or run.presence_fails


@main.command()
@path_argument()
@click.option(
    "--config",
    "config_filename",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "Path to setup.cfg, .importlinter, pyproject.toml or importlinter.toml. Defaults "
        "to the first of PATH/setup.cfg, PATH/.importlinter, PATH/pyproject.toml, "
        "PATH/importlinter.toml holding import-linter contracts."
    ),
)
@format_option()
def contracts(path: Path, config_filename: Path | None, fmt: str) -> None:
    """Run import-linter contracts via archy and report violations.

    Wraps import-linter so contract findings flow through the same channel
    as `archy check` / `archy score`. Requires `pip install archy[contracts]`.

    Config resolution: `--config` wins; otherwise checks `setup.cfg`,
    `.importlinter`, `pyproject.toml`, then `importlinter.toml` in PATH for
    import-linter contracts (canonical, supports every import-linter contract type
    and ignored_imports whitelists);
    falls back to translating `archy.yaml`'s `forbid:` rules to Forbidden
    contracts (best-effort, no whitelists).
    """
    try:
        result = run_contracts(path, config_filename=config_filename)
    except (ContractsNotAvailable, ContractsConfigError) as exc:
        # Exit 2: the contracts could not be checked, which is not a finding (#1189).
        click.echo(str(exc), err=True)
        sys.exit(2)

    if fmt == "json":
        click.echo(json.dumps(_contracts_to_dict(result), indent=2, sort_keys=True))
    else:
        click.echo(_contracts_to_text(result))
    # `verified`, not `all_kept`: exiting 0 on a contract that could not have
    # failed is what let a forbidden transitive path ship green (#435).
    sys.exit(0 if result.verified else 1)


def _run_check_contracts(
    path: Path,
    config_filename: Path | None,
    archy_config: Path | None,
    *,
    graph: nx.DiGraph | None = None,
) -> ContractsOutcome:
    """Run contracts for `check --contracts`, and never let it fail the check.

    A missing `import-linter` or an unreadable contracts config is a reason the
    EXTRA verdict is unavailable, not a reason the layer check did not happen.
    The standalone `contracts` command exits 2 on both (a refusal, #1189), which is right when the
    verdict is the whole point and wrong when it is an addendum: a flag that can
    turn a passing check into a failing one because an optional dependency is
    absent would make `--contracts` unsafe to leave on in CI.

    The two failures are distinguished the way `mcp_runs.run_contracts` distinguishes
    them: a missing dependency is `available=False`, while a config archy could
    not read is `available=True` with the reason attached.
    """
    # Function-local on purpose: it resolves `run_contracts` through the module
    # at CALL time, which is what lets a test substitute a raising stub to
    # exercise the no-verdict branch. (The module-level import already binds the
    # name early, so it would not see the stub.)
    from archy.contracts import run_contracts

    try:
        result = run_contracts(
            path, config_filename=config_filename, archy_config=archy_config, graph=graph
        )
        return ContractsOutcome(result=result)
    except ContractsNotAvailable as exc:
        click.echo(f"# --contracts unavailable: {exc}", err=True)
        return ContractsOutcome(available=False, error=str(exc))
    except ContractsConfigError as exc:
        click.echo(f"# --contracts unavailable: {exc}", err=True)
        return ContractsOutcome(available=True, error=str(exc))


def _transitive_checked(outcome: ContractsOutcome | None) -> bool:
    """Did this run actually reach a transitive verdict?

    Not "were contracts requested": a request that could not run leaves the
    rules exactly as unverified as never asking, and conflating the two is the
    bug #343 closed. `check` and `brief` both answer it from here so the two
    JSON payloads cannot drift apart on it.

    A contract that could not have failed is not a verdict either, so ANY
    unverifiable contract makes this false (#457). That matches `verified` on
    the result itself, so the two fields tell one story rather than two; the
    reason field carries how many, which is where the precision goes.
    """
    if outcome is None or outcome.result is None:
        return False
    # Zero contracts is no verdict either (#775): nothing was evaluated.
    return outcome.result.unverifiable == 0 and outcome.result.unverified_reason is None


def _no_verdict_error(outcome: ContractsOutcome | None) -> str | None:
    """The reason contracts produced nothing, or None if they were never asked.

    Distinguishes "not requested" (no error to report; the handoff names the
    flag) from "requested and failed" (name the actual failure, because naming
    the flag to someone who just passed it sends them round a loop).
    """
    return outcome.error if outcome is not None and outcome.result is None else None


def _unverifiable_contracts(outcome: ContractsOutcome | None) -> int:
    """How many contracts this run could not have failed, 0 if none ran.

    Shared so `check` and `brief` cannot disagree about it, the same reason
    `_transitive_checked` is a function rather than an inline expression.
    """
    return outcome.result.unverifiable if outcome is not None and outcome.result else 0


def _no_contracts_reason(outcome: ContractsOutcome | None) -> str | None:
    """Why a run that defined no contract verified nothing, or None (#775)."""
    return outcome.result.unverified_reason if outcome is not None and outcome.result else None


def _transitive_unverified_reason(
    config: LayerConfig | None,
    coverage: LayerCoverage | None,
    violations: list[Violation],
    *,
    no_verdict_error: str | None = None,
    unverifiable: int = 0,
    no_contracts: str | None = None,
    command: Literal["check", "brief"] = "check",
) -> str | None:
    """The text handoff's reason, for a reader that cannot parse prose.

    A bare `transitive_checked: false` is a verdict without a reason, which
    AGENTS.md rules out on every surface: the consumer needs to know whether the
    rules were merely not requested or could not be proven, and what settles it.

    `no_verdict_error` distinguishes the ways this run can fail to verify.
    Naming `--contracts` to a caller who just passed it and watched it fail is
    worse than saying nothing: it sends them round a loop they have already been
    through, so that case reports the actual cause instead.

    `unverifiable` is the third way, and unlike the others it does not depend on
    thin coverage: contracts ran, and some of them could not have failed. It is
    checked before the coverage stem for that reason, or a project whose direct
    edges are fully governed would report `transitive_checked: false` with no
    reason at all.

    `no_contracts` is the fourth, checked first for the same reason: the config
    is present but defines no contract, so nothing was evaluated (#775).
    """
    if no_contracts is not None:
        return f"{no_contracts}."
    if unverifiable:
        return (
            f"{unverifiable} contract(s) could not have failed: their module patterns "
            "matched nothing, so the rule holds whatever the code does. Fix the patterns "
            "or drop the rule; `archy contracts` names the expressions that matched no module."
        )
    if config is None or coverage is None:
        return None
    unverified = cli_handoff(command).unverified(config, coverage, violations)
    if unverified is None:
        return None
    if no_verdict_error is not None:
        return unverified.without_verdict(no_verdict_error)
    return unverified.sentence
