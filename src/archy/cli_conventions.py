"""Commands that report a project's house style: `conventions`, `brief` and the headers.

archy:owns        brief, conventions
archy:gates       exit 1 (param:check)
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

import click
import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy import source_files
from archy.cli_app import Refusal, _require, _scan_args_or_exit, format_option, main, path_argument
from archy.cli_check import (
    _no_contracts_reason,
    _no_verdict_error,
    _run_check_contracts,
    _transitive_checked,
    _transitive_unverified_reason,
    _unverifiable_contracts,
)
from archy.cli_render_check import (
    ContractsOutcome,
    _brief_to_text,
    _contracts_outcome_to_dict,
    _coverage_to_json,
    _forbid_not_run,
)
from archy.cli_render_conventions import (
    _conventions_to_dict,
    _conventions_to_text,
    _module_view_to_text,
)
from archy.conventions import compute_conventions, compute_module_view
from archy.conventions_models import ConventionsReport
from archy.graph import build_graph
from archy.graph_discovery import discover_modules
from archy.graph_models import DEFAULT_MAX_MODULES, LayerConfigError, ScanTooLargeError
from archy.header_files import (
    SourceFile,
    header_is_current,
    read_source,
    rewritten,
    write_atomic,
)
from archy.headers import (
    ModuleHeader,
    compute_headers,
    render_header,
)
from archy.layers_check import compute_coverage
from archy.layers_config import discover_config, load_config
from archy.layers_models import LayerConfig, LayerCoverage
from archy.scan_config import graph_kwargs, resolve_max_modules


@main.command()
@path_argument()
@click.option(
    "--top",
    "top_n",
    type=int,
    default=12,
    show_default=True,
    help="Maximum rows per section.",
)
@click.option(
    "--min-family",
    "min_family",
    type=int,
    default=2,
    show_default=True,
    help="Minimum members before a naming family or mirrored set is reported.",
)
@click.option(
    "--module",
    "module",
    default=None,
    help="Report everything known about ONE module, complete and unranked: what it "
    "imports, what imports it, and whether it was set aside. Answers a negative, "
    "which the ranked report cannot.",
)
@click.option(
    "--include-tests",
    "include_tests",
    is_flag=True,
    default=False,
    help="Census test modules too. Off by default: test fixtures outnumber the "
    "code they exercise and win any count they are entered in.",
)
@click.option(
    "--emit-headers",
    "emit_headers",
    is_flag=True,
    default=False,
    help="Derive a per-module header block (what it owns, what mirrors it, whether a "
    "finding here gates) and print it. Add --write to put it in the files. "
    "Cannot be combined with --module, --min-family or --top.",
)
@click.option(
    "--write",
    "write",
    is_flag=True,
    default=False,
    help="With --emit-headers, write each block into its module docstring. The only "
    "archy command that modifies your source, so it never happens implicitly. "
    "Exit 1 and name any module whose docstring cannot hold the block.",
)
@click.option(
    "--check",
    "check_headers",
    is_flag=True,
    default=False,
    help="With --emit-headers, exit 1 if any header is missing or stale, and 2 if "
    "there is no module to check. For CI, so a derived block cannot rot into a lie "
    "the way hand-written docs do.",
)
@format_option()
def conventions(
    path: Path,
    top_n: int,
    min_family: int,
    module: str | None,
    include_tests: bool,
    emit_headers: bool,
    write: bool,
    check_headers: bool,
    fmt: str,
) -> None:
    """Report the project's own house style, derived from its source.

    Answers the four questions an agent otherwise re-derives by reading:
    what is a new thing a kind of and where does it live (kinds, naming,
    registries), how many parallel surfaces must it be wired through
    (surfaces, export gaps, doc gaps), does a new finding fail the build or only
    warn (gates, plus the constants and keyword defaults a family
    declares), and what shape are the value types (models).

    Test modules are set aside by default -- fixtures outnumber the code
    they exercise -- as are subtrees that duplicate their own parent, such
    as a vendored copy of a previous major version. The header says what
    was set aside and why. Pass `--include-tests` to census them too.

    Advisory on content. A bad `--top`/`--min-family`, a malformed
    archy.yaml or an oversized scan is a refusal and exits 2, as does a usage
    error; `--emit-headers --check` exits 1 on stale headers and 2 when it
    finds no module to check.
    """
    _require(top_n >= 1, "top", ">= 1", top_n)
    _require(min_family >= 2, "min-family", ">= 2", min_family)
    # Before the `--module` early return, or the flags it cannot honour are
    # parsed and dropped on the floor.
    _require_headers_flags(emit_headers, write, check_headers, module)
    if module is not None:
        _echo_module_view(path, module, include_tests=include_tests, fmt=fmt)
        return
    report = _census_or_exit(path, min_family=min_family, include_tests=include_tests)
    if emit_headers:
        _emit_headers(
            report, path, write=write, check=check_headers, fmt=fmt, include_tests=include_tests
        )
        return
    if fmt == "json":
        click.echo(json.dumps(_conventions_to_dict(report, top_n=top_n), indent=2, sort_keys=True))
    else:
        click.echo(_conventions_to_text(report, top_n=top_n))


def _echo_module_view(path: Path, module: str, *, include_tests: bool, fmt: str) -> None:
    """Print everything known about one module."""
    # 🔴 A lookup, not a ranking. Every list is complete for this module, so
    # absence from one is an answer rather than an artefact of truncation.
    try:
        view = compute_module_view(
            path,
            module,
            **_scan_args_or_exit(path),
            include_tests=include_tests,
        )
    except (LookupError, ScanTooLargeError, LayerConfigError) as exc:
        raise Refusal(str(exc)) from exc
    click.echo(
        json.dumps(view.model_dump(), indent=2, sort_keys=True)
        if fmt == "json"
        else _module_view_to_text(view)
    )


def _census_or_exit(path: Path, *, min_family: int, include_tests: bool) -> ConventionsReport:
    try:
        return compute_conventions(
            path,
            **_scan_args_or_exit(path),
            min_family=min_family,
            include_tests=include_tests,
        )
    except (ScanTooLargeError, LayerConfigError) as exc:
        raise Refusal(str(exc)) from exc


@main.command()
@path_argument()
@click.option(
    "--top", "top_n", type=int, default=8, show_default=True, help="Maximum rows per section."
)
@click.option(
    "--contracts",
    "with_contracts",
    is_flag=True,
    default=False,
    help="Include the transitive import-linter verdict.",
)
@click.option(
    "--include-tests", "include_tests", is_flag=True, default=False, help="Census test modules too."
)
@format_option()
def brief(path: Path, top_n: int, with_contracts: bool, include_tests: bool, fmt: str) -> None:
    """One screen to hand an agent BEFORE it starts on an unfamiliar repository.

    Composes what is already computed -- `conventions`, the co-update sets,
    the gate inventory, and `check`'s coverage -- into a single bounded answer
    to "what do I need to know before I touch this?".

    \b
    Why a command rather than a note telling you to run six:
    reading is far cheaper than writing on an inference box, so a briefing
    costs seconds of prefill while the model working the same facts out for
    itself costs tens of seconds of decode per block. That trade only pays if
    the briefing arrives without being asked for, which means one invocation a
    hook or a harness can make.

    Advisory on content. An oversized scan is a refusal and exits 2. A malformed archy.yaml
    leaves coverage absent with its reason; the census still runs on the
    default scan arguments and the default ceiling (#929).

    \b
    The same briefing is the `archy_brief` MCP tool (#427), with the same
    field names in its payload as `--format json` here.
    """
    _require(top_n >= 1, "top", ">= 1", top_n)
    briefing = _collect_briefing(path, with_contracts=with_contracts, include_tests=include_tests)
    if fmt == "json":
        click.echo(json.dumps(_brief_payload(briefing, top_n=top_n), indent=2, sort_keys=True))
        return
    click.echo(
        _brief_to_text(
            briefing.report,
            briefing.coverage,
            briefing.config,
            briefing.contracts,
            top_n=top_n,
            coverage_error=briefing.coverage_error,
        )
    )


class _LayerRead(BaseModel):
    """What archy.yaml let `brief` measure, or why it could not."""

    model_config = ConfigDict(frozen=True)

    config: LayerConfig | None = None
    coverage: LayerCoverage | None = None
    coverage_error: str | None = None


class _Briefing(BaseModel):
    """Everything `brief` computed, before either rendering."""

    model_config = ConfigDict(frozen=True)

    report: ConventionsReport
    config: LayerConfig | None
    coverage: LayerCoverage | None
    coverage_error: str | None
    contracts: ContractsOutcome | None


def _collect_briefing(path: Path, *, with_contracts: bool, include_tests: bool) -> _Briefing:
    try:
        kw = graph_kwargs(path)
        max_modules = resolve_max_modules(path)
    except LayerConfigError:
        # brief tolerates a malformed archy.yaml (#929), unlike the other
        # commands: the census runs on the default scan arguments and the
        # load error surfaces below as the reason coverage is absent, the
        # same shape the MCP payload carries.
        kw = {}
        max_modules = DEFAULT_MAX_MODULES
    try:
        report = compute_conventions(
            path, **kw, max_modules=max_modules, include_tests=include_tests
        )
    except ScanTooLargeError as exc:
        raise Refusal(str(exc)) from exc

    config_path = discover_config(path)
    layers = _LayerRead()
    if config_path is not None:
        layers = _read_layers(
            config_path, path, partial(build_graph, path, **kw, max_modules=max_modules)
        )
    contracts = _run_check_contracts(path, None, config_path) if with_contracts else None
    return _Briefing(
        report=report,
        config=layers.config,
        coverage=layers.coverage,
        coverage_error=layers.coverage_error,
        contracts=contracts,
    )


def _read_layers(config_path: Path, scan_root: Path, scan: Callable[[], nx.DiGraph]) -> _LayerRead:
    try:
        config = load_config(config_path, scan_root=scan_root)
        return _LayerRead(config=config, coverage=compute_coverage(scan(), config))
    except ScanTooLargeError as exc:
        raise Refusal(str(exc)) from exc
    except LayerConfigError as exc:
        # Reached for a parse failure now that the scan above tolerates one,
        # and for a coverage validation failure after a clean parse. Either way
        # the briefing survives, with the reason attached.
        return _LayerRead(coverage_error=str(exc))


def _brief_payload(briefing: _Briefing, *, top_n: int) -> dict:
    coverage, contracts = briefing.coverage, briefing.contracts
    return {
        "conventions": _conventions_to_dict(briefing.report, top_n=top_n),
        "coverage": _coverage_to_json(coverage) if coverage is not None else None,
        "coverage_error": briefing.coverage_error,
        "contracts": (_contracts_outcome_to_dict(contracts) if contracts is not None else None),
        # brief's TEXT output has rendered this handoff from the start; its
        # JSON had not, which left the same clean-pass-says-nothing gap #343
        # closed on `check` open one command over.
        "transitive_checked": (
            _transitive_checked(contracts) and _forbid_not_run(briefing.config, contracts) is None
        ),
        "transitive_unverified_reason": _brief_unverified_reason(briefing),
    }


def _brief_unverified_reason(briefing: _Briefing) -> str | None:
    """Why `brief` reached no transitive verdict, when it has something to say."""
    contracts = briefing.contracts
    skipped = _forbid_not_run(briefing.config, contracts)
    reason = _brief_contracts_reason(briefing)
    if skipped is None:
        return reason
    return f"{reason} {skipped}" if reason else skipped


def _brief_contracts_reason(briefing: _Briefing) -> str | None:
    contracts = briefing.contracts
    if _transitive_checked(contracts):
        return None
    # brief tolerates a missing or malformed archy.yaml and still reports;
    # `check` cannot get here without one. Zero contracts needs no layer config
    # to explain itself (#775).
    layers_read = briefing.config is not None and briefing.coverage is not None
    no_contracts = _no_contracts_reason(contracts)
    if not layers_read and no_contracts is None:
        return None
    # `violations` is empty because brief does not run the direct pass: it
    # reports what the config cannot see, not what it caught.
    return _transitive_unverified_reason(
        briefing.config,
        briefing.coverage,
        [],
        no_verdict_error=_no_verdict_error(contracts),
        unverifiable=_unverifiable_contracts(contracts),
        no_contracts=no_contracts,
        command="brief",
    )


def _require_headers_flags(
    emit_headers: bool, write: bool, check: bool, module: str | None
) -> None:
    """`--write` and `--check` mean nothing without `--emit-headers`, and mean opposite
    things to each other. Silently ignoring a flag someone typed is how a user comes to
    believe their source was rewritten when it was not.

    `--module` is the same failure and was live: it returns a single-module view
    early, so `--module X --write` parsed the flag, did nothing, and exited 0.
    Someone running that in a script would believe a header had been written.
    """
    _require_consistent_header_flags(emit_headers, write, check)
    if not emit_headers:
        return
    if module is not None:
        raise click.UsageError(
            "--module reports on one module; --emit-headers derives blocks for the whole tree. "
            "Run them separately."
        )
    # A different family threshold makes a plain --check disagree with --write.
    # Headers are unranked, so --top would have no effect.
    ctx = click.get_current_context()
    for param, flag in (("min_family", "--min-family"), ("top_n", "--top")):
        if ctx.get_parameter_source(param) is click.core.ParameterSource.COMMANDLINE:
            raise click.UsageError(f"{flag} cannot be combined with --emit-headers.")


def _require_consistent_header_flags(emit_headers: bool, write: bool, check: bool) -> None:
    wants_action = write or check
    if wants_action and not emit_headers:
        raise click.UsageError("--write and --check require --emit-headers.")
    if write and check:
        raise click.UsageError("--write rewrites the tree, --check asserts it is already correct.")


def _emit_headers(
    report: ConventionsReport,
    path: Path,
    *,
    write: bool,
    check: bool,
    fmt: str,
    include_tests: bool,
) -> None:
    """Print, write or verify the derived header blocks.

    `--check` exits 1 on a stale header and says which module, because a CI
    failure whose only content is "something drifted" costs a reader the same
    investigation the check was supposed to save. It refuses a tree with no
    module to check: a wrong path in a workflow would otherwise pass for ever.
    """
    headers = _derive_headers_or_exit(report, path, include_tests=include_tests)
    run = _header_run(report, path, headers, write=write, check=check)
    if check:
        _require_censused(run, report, path)
    if fmt == "json":
        click.echo(json.dumps(_headers_payload(run), indent=2, sort_keys=True))
    else:
        _echo_headers_text(run, write=write, check=check)
    if _headers_failed(run, check=check):
        sys.exit(1)


def _derive_headers_or_exit(
    report: ConventionsReport, path: Path, *, include_tests: bool
) -> tuple[ModuleHeader, ...]:
    try:
        modules = discover_modules(path, **_scan_args_or_exit(path))
        return compute_headers(report, path, modules, include_tests=include_tests)
    except (ScanTooLargeError, LayerConfigError) as exc:
        raise Refusal(str(exc)) from exc


def _header_run(
    report: ConventionsReport,
    path: Path,
    headers: tuple[ModuleHeader, ...],
    *,
    write: bool,
    check: bool,
) -> _HeaderRun:
    """`_sync_headers`, with the modules the census could not open and how many it read."""
    run = _sync_headers(headers, path, write=write, check=check)
    errors = {**_unreadable(report, path), **run.errors} if write or check else run.errors
    return run.model_copy(update={"errors": errors, "censused": report.modules_scanned})


def _require_censused(run: _HeaderRun, report: ConventionsReport, path: Path) -> None:
    """Refuse a check that read no module. One it could not open is an error, named later."""
    if not (run.censused or run.errors):
        raise Refusal(_nothing_censused(report, path))


def _nothing_censused(report: ConventionsReport, path: Path) -> str:
    """Why `--check` had nothing to check, and how to give it something when it can."""
    reason = f"0 modules censused under {path}; no header was checked"
    tests = report.partition.tests if report.partition else 0
    if tests:
        reason += f" ({tests} test module(s) set aside; --include-tests reads them)"
    if report.unparsed_modules:
        reason += f" ({len(report.unparsed_modules)} module(s) could not be parsed)"
    return reason


def _headers_failed(run: _HeaderRun, *, check: bool) -> bool:
    if run.errors:
        return True
    return check and bool(run.stale)


def _unreadable(report: ConventionsReport, root: Path) -> dict[str, str]:
    """Modules the census skipped because they cannot be opened: neither checked
    nor written, so silence about them would read as a clean tree."""
    found: dict[str, str] = {}
    for skipped in report.unparsed_modules:
        try:
            source_files.read_source(root / skipped.path, inside=root)
        except OSError as exc:
            found[skipped.module] = str(exc)
    return found


class _HeaderRun(BaseModel):
    """What `--emit-headers` did: the derived headers, and which modules were stale or written."""

    model_config = ConfigDict(frozen=True)

    headers: tuple[ModuleHeader, ...]
    stale: tuple[str, ...]
    written: tuple[str, ...]
    errors: dict[str, str]
    # Modules the census read. `headers` holds only those with something to
    # derive or a block to remove, so it cannot say how much was looked at.
    censused: int = 0


def _sync_headers(
    headers: tuple[ModuleHeader, ...], path: Path, *, write: bool, check: bool
) -> _HeaderRun:
    """Every rewrite is planned before any is made, so a file that cannot be
    handled is reported with the tree in one known state, not half way."""
    stale: list[str] = []
    planned: list[tuple[str, SourceFile, bytes]] = []
    errors: dict[str, str] = {}
    for header in headers if check or write else ():
        try:
            source = read_source(path / header.path)
            block = render_header(header)
            if check:
                if not header_is_current(source, block):
                    stale.append(header.module)
            elif (data := rewritten(source, block)) is not None:
                planned.append((header.module, source, data))
        except (OSError, ValueError) as exc:
            errors[header.module] = str(exc)
    written = _write_planned(planned, errors)
    return _HeaderRun(headers=headers, stale=tuple(stale), written=written, errors=errors)


def _write_planned(
    planned: list[tuple[str, SourceFile, bytes]], errors: dict[str, str]
) -> tuple[str, ...]:
    written: list[str] = []
    for module, source, data in planned:
        try:
            write_atomic(source.path, data, expected=source.raw)
        except (OSError, ValueError) as exc:
            errors[module] = str(exc)
        else:
            written.append(module)
    return tuple(written)


def _headers_payload(run: _HeaderRun) -> dict:
    return {
        "headers": [
            {**h.model_dump(), "rendered": render_header(h)}
            for h in run.headers
            if not h.is_empty()
        ],
        "censused": run.censused,
        "stale": list(run.stale),
        "written": list(run.written),
        "errors": run.errors,
    }


def _echo_header_errors(run: _HeaderRun) -> None:
    for module, reason in run.errors.items():
        click.echo(f"#   {module}: {reason}")


def _echo_check_text(run: _HeaderRun) -> None:
    if run.stale:
        click.echo(f"# {len(run.stale)} module(s) with a missing or stale archy header:")
        for module in run.stale:
            click.echo(f"#   {module}")
        click.echo("# `archy conventions --emit-headers --write` regenerates them.")
    elif not run.errors:
        click.echo(_all_current_line(run))
    _echo_header_errors(run)


def _all_current_line(run: _HeaderRun) -> str:
    """A pass, saying how much it covered: no header to derive is not headers that match."""
    if not run.headers:
        return f"# {run.censused} module(s) censused, 0 need a header."
    return f"# {run.censused} module(s) censused; {len(run.headers)} header(s) match the tree."


def _echo_write_text(run: _HeaderRun) -> None:
    click.echo(f"# wrote {len(run.written)} header(s) into {run.censused} scanned module(s).")
    _echo_header_errors(run)


def _echo_header_blocks(run: _HeaderRun) -> None:
    for header in (h for h in run.headers if not h.is_empty()):
        click.echo(f"# {header.path}")
        click.echo(render_header(header))
        click.echo("")


def _echo_headers_text(run: _HeaderRun, *, write: bool, check: bool) -> None:
    if check:
        _echo_check_text(run)
    elif write:
        _echo_write_text(run)
    else:
        _echo_header_blocks(run)
