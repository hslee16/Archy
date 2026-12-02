"""The `health` command: per-function smells over the project's Python files (#871).

archy:owns        health
"""

from __future__ import annotations

import json
from pathlib import Path

import click

from archy.cli_app import _graph_kwargs_or_exit, main
from archy.cli_render_health import _health_to_dict, _health_to_text
from archy.health import compute_health


@main.command()
@click.argument(
    "path",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=".",
)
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
    "--format",
    "fmt",
    type=click.Choice(["text", "json"]),
    default="text",
    help="Output format.",
)
def health(
    path: Path,
    files: tuple[str, ...],
    since: str | None,
    churn: bool,
    include_tests: bool,
    fmt: str,
) -> None:
    """List functions over CodeScene-style smell thresholds, with the reason for each.

    Reports excess parameters, large methods, deep nesting and complex
    conditionals, each with the measured value and the value it is flagged from.
    A diagnostic: it is not part of `archy score`. Complex Method is left out
    because it did not reproduce CodeScene's count (#870, #886). A `--file` that
    matches nothing is refused with the nearest names.
    """
    try:
        report = compute_health(
            path,
            files=files,
            include_tests=include_tests,
            since=since,
            churn=churn,
            **_graph_kwargs_or_exit(path),
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    if fmt == "json":
        click.echo(json.dumps(_health_to_dict(report), indent=2, sort_keys=True))
    else:
        click.echo(_health_to_text(report))
