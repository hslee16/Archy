"""The `archy` command group and the helpers every command shares.

archy:owns        Refusal, format_option, main, path_argument, since_option
archy:mirrored-by _load_graph -> archy.cli_git, archy.cli_graph, archy.cli_history,
                  _require -> archy.cli_conventions, archy.cli_git, archy.cli_graph,
                  archy.cli_history
archy:gates       exit 141 (hardcoded)
"""

from __future__ import annotations

import codecs
import errno
import io
import os
import sys
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import click
import networkx as nx

from archy import __version__
from archy.graph import build_graph
from archy.graph_assemble import internal_subgraph
from archy.graph_discovery import ScanWarning
from archy.graph_models import LayerConfigError, QualnameCollisionError, ScanTooLargeError
from archy.scan_config import (
    scan_args,
)
from archy.state_paths import UnsafeStatePathError


class Refusal(click.ClickException):
    """A command that could not check: a bad config, ref, baseline or scan size (#1189).

    Exit 2, so a caller reading only the exit code can tell "the gate is broken" from
    exit 1, which is a finding. It is what ruff, ESLint and Prettier do, and what Click
    already does for a mistyped flag (`UsageError`).
    """

    exit_code = 2


@contextmanager
def _scan_warnings_on_stderr() -> Iterator[None]:
    """Print each `ScanWarning` once, as a plain line on stderr.

    Here rather than per command for the same reason as the collision error
    below: every command that scans warns from the scan (#1032, #1187).
    """
    said: set[str] = set()
    with warnings.catch_warnings():
        original = warnings.showwarning
        warnings.simplefilter("always", ScanWarning)

        def show(message, category, filename, lineno, file=None, line=None) -> None:
            if not issubclass(category, ScanWarning):
                original(message, category, filename, lineno, file, line)
            elif str(message) not in said:
                said.add(str(message))
                click.echo(f"[archy] warning: {message}", err=True)

        warnings.showwarning = show  # ty: ignore[invalid-assignment]
        yield


_PATH_ERROR_LABELS: dict[type[OSError], str] = {
    # Such as a scan root that can be listed but not entered (#1099). A
    # traceback exits 1 too, but reads as a crash in archy.
    PermissionError: "permission denied",
    # A file can occupy the .archy directory needed by snapshot or score --record.
    FileExistsError: "path already exists",
    IsADirectoryError: "is a directory",
}
_UNUSABLE_PATH_ERRORS = tuple(_PATH_ERROR_LABELS)


# What a command may raise to say it could not check. Every one is archy's own type,
# never raised by accident, so each is safe to print as its message: a `ValueError`
# is not here, because one from a bug would then read as a refusal (#1870).
_REFUSALS = (QualnameCollisionError, LayerConfigError, ScanTooLargeError, UnsafeStatePathError)


class _ArchyGroup(click.Group):
    """Render an expected refusal from any command as the usual one-line `Error:`.

    A module-name collision (#531), a bad config, a scan over the size guard and an
    unsafe path can surface from any command, at any depth. They are converted
    here, as the MCP server does at its tool boundary, so a command that reads the
    config by a new route is covered without anyone remembering a handler: five
    rounds of per-command handlers each missed the sites added since (#524, #750,
    #821, #929, #1870). No command needs a handler whose only job is this
    conversion. A site catches one itself to do something else with it: `brief`
    goes on without the config, `check --format github` makes a config that does
    not parse inert, and `score --compare-to` and `diff --since` say the failure
    was at the ref. The collision and the unsafe path are also `ValueError`s, so a
    site that refuses on any `ValueError` reports them first, with the same text.
    """

    def main(self, *args, **kwargs):
        _escape_unencodable_stdout()
        return super().main(*args, **kwargs)

    def invoke(self, ctx: click.Context) -> object:
        try:
            with _scan_warnings_on_stderr():
                return super().invoke(ctx)
        except _REFUSALS as exc:
            raise Refusal(str(exc)) from exc
        except _UNUSABLE_PATH_ERRORS as exc:
            raise _unusable_path_refusal(exc) from exc
        except OSError as exc:
            if exc.errno != errno.EPIPE:
                raise
            _die_of_broken_pipe()


def _escape_unencodable(exc: UnicodeError) -> tuple[str | bytes, int]:
    """Codec error handler: a surrogate-escaped byte as itself, the rest as backslash escapes."""
    if isinstance(exc, UnicodeEncodeError):
        exc.end = exc.start + 1
        try:
            return codecs.lookup_error("surrogateescape")(exc)
        except UnicodeEncodeError:
            pass
    return codecs.backslashreplace_errors(exc)


def _escape_unencodable_stdout() -> None:
    """Write a character stdout cannot encode as a backslash escape, not a traceback (#1877).

    A piped stdout on Windows uses the ANSI code page, which lacks the trend and
    conventions glyphs and most non-Latin module names. Exit 1 would then read as
    a finding. Both default handlers raise on them: `strict`, and `surrogateescape`,
    which Python picks on Windows and under the C locale. stderr already escapes.
    """
    stdout = sys.stdout
    if isinstance(stdout, io.TextIOWrapper) and stdout.errors in ("strict", "surrogateescape"):
        codecs.register_error("archy-escape", _escape_unencodable)
        stdout.reconfigure(errors="archy-escape")


def _unusable_path_refusal(exc: OSError) -> Refusal:
    label = next(text for kind, text in _PATH_ERROR_LABELS.items() if isinstance(exc, kind))
    return Refusal(f"{label}: {exc.filename or exc}")


def _die_of_broken_pipe() -> None:
    """Exit 141 after stdout's reader has gone away.

    Click's standalone_mode turns an EPIPE from a command's output into exit 1
    with no stderr. Exit 1 is a finding code for `check`, `cycles --strict` and
    `diff --strict`, so `archy graph ... | head` reads as a failed gate. Follow
    Python's own guidance instead: redirect stdout to devnull at shutdown and
    die as if by SIGPIPE (128 + 13 = 141). `archy mcp` speaks over stdio by
    design and never writes command output, so its own transport is unaffected.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())
    sys.exit(141)


@click.group(cls=_ArchyGroup)
@click.version_option(__version__)
def main() -> None:
    """archy - architectural sensor for Python codebases."""


def path_argument() -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare the existing-directory PATH argument, defaulting to the current directory."""
    return click.argument(
        "path",
        type=click.Path(exists=True, file_okay=False, path_type=Path),
        default=".",
    )


def format_option(
    choices: tuple[str, ...] = ("text", "json"), help: str = "Output format."
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare --format/fmt with a text default and command-specific choices and help."""
    return click.option("--format", "fmt", type=click.Choice(choices), default="text", help=help)


def since_option(
    help: str = (
        "Restrict churn to commits after this date "
        "(e.g. 2024-01-01, 2 weeks ago) or git ref "
        "(tag/branch/SHA); invalid values are refused."
    ),
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare --since for hotspots, coupling and what-to-refactor-next."""
    return click.option("--since", default=None, help=help)


def _require(ok: bool, flag: str, constraint: str, value: object) -> None:
    """Raise a uniform ClickException for a failed CLI option bound-check."""
    if not ok:
        raise Refusal(f"--{flag} must be {constraint}; got {value}")


def _load_graph(path: Path, *, internal_only: bool) -> nx.DiGraph:
    g = build_graph(path, **scan_args(path))
    if internal_only:
        external = {n for n, d in g.nodes(data=True) if d.get("external")}
        g.remove_nodes_from(external)
    return g


def _load_graph_pair(path: Path) -> tuple[nx.DiGraph, nx.DiGraph]:
    """Return `(internal_only, full)` from ONE scan, for the snapshot paths.

    Score and cycles want the internal-only graph; required-reach rules need the
    full one, because `must_reach` may name an external package. Built once and
    copied rather than scanned twice.
    """
    full = _load_graph(path, internal_only=False)
    return internal_subgraph(full), full
