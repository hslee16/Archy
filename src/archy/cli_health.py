"""The `health` command: per-function smells over the project's Python files (#871).

archy:owns        health
"""

from __future__ import annotations

import json
from pathlib import Path

import click

from archy.argument_bounds import TOP_N
from archy.cli_app import Refusal, _require, format_option, main, path_argument
from archy.cli_render_health import _health_to_dict, _health_to_text
from archy.health import compute_health, worst
from archy.scan_config import health_kwargs


def _require_top(top_n: int | None) -> None:
    if top_n is not None:
        _require(TOP_N, "top", top_n)


@main.command()
@path_argument()
@click.option(
    "--file",
    "files",
    multiple=True,
    help="Limit the report to this project-relative file or directory (repeatable).",
)
@click.option(
    "--since",
    default=None,
    metavar="REF",
    help=(
        "Limit the report to Python files that differ from this git ref: committed, "
        "uncommitted and untracked changes. A ref that is not a commit is refused."
    ),
)
@click.option(
    "--churn",
    is_flag=True,
    help=(
        "Add each file's commit count and findings_per_commit, the findings a commit "
        "lands on. Needs git history; refused outside a repository."
    ),
)
@click.option(
    "--include-tests",
    is_flag=True,
    help=(
        "Also scan test files in a whole-project run (left out by default; "
        "a path given with --file is always scanned)."
    ),
)
@click.option(
    "--top",
    "top_n",
    type=int,
    default=None,
    help="List only the worst N findings, suppressions and files; totals count all.",
)
@format_option()
def health(
    path: Path,
    files: tuple[str, ...],
    since: str | None,
    churn: bool,
    include_tests: bool,
    top_n: int | None,
    fmt: str,
) -> None:
    """List functions and files over CodeScene-style smell thresholds, with reasons.

    Reports excess parameters, large methods, deep nesting, complex conditionals,
    complex methods and bumpy roads per function, and overall code complexity per
    file, each with the measured value and the flagging threshold. A diagnostic:
    it is not part of `archy score`. The Complex Method figure is CodeScene's
    count, not `archy complexity` (#1160). A `--file` that matches nothing is
    refused with the nearest names.
    """
    _require_top(top_n)
    try:
        report = compute_health(
            path,
            files=files,
            include_tests=include_tests,
            since=since,
            churn=churn,
            **health_kwargs(path),
        )
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    report = report if top_n is None else worst(report, top_n)
    if fmt == "json":
        click.echo(json.dumps(_health_to_dict(report), indent=2, sort_keys=True))
    else:
        click.echo(_health_to_text(report))
