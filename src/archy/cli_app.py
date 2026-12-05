"""The `archy` command group and the helpers every command shares.

archy:owns        CliOption, format_option, main, options_from, path_argument,
                  since_option
archy:mirrored-by _graph_kwargs_or_exit -> archy.cli_conventions, archy.cli_git,
                  archy.cli_health, archy.cli_install,
                  _layer_config_errors -> archy.cli_check, archy.cli_history,
                  _load_graph -> archy.cli_git, archy.cli_graph, archy.cli_history,
                  _require -> archy.cli_conventions, archy.cli_git, archy.cli_graph,
                  archy.cli_history
archy:gates       exit 141 (hardcoded)
"""

from __future__ import annotations

import errno
import functools
import os
import sys
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import NoneType, UnionType
from typing import Literal, Union, get_args, get_origin

import click
import networkx as nx
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from archy import __version__
from archy.graph import (
    QualnameCollisionError,
    ScanTooLargeError,
    UnreadableDirectoryWarning,
    build_graph,
    internal_subgraph,
)
from archy.layers import (
    LayerConfigError,
)
from archy.scan_config import (
    graph_kwargs,
    resolve_max_modules,
)


@contextmanager
def _unreadable_directories_on_stderr() -> Iterator[None]:
    """Print each `UnreadableDirectoryWarning` once, as a plain line on stderr.

    Here rather than per command for the same reason as the collision error
    below: every command that scans warns from discovery (#1032).
    """
    said: set[str] = set()
    with warnings.catch_warnings():
        original = warnings.showwarning
        warnings.simplefilter("always", UnreadableDirectoryWarning)

        def show(message, category, filename, lineno, file=None, line=None) -> None:
            if not issubclass(category, UnreadableDirectoryWarning):
                original(message, category, filename, lineno, file, line)
            elif str(message) not in said:
                said.add(str(message))
                click.echo(f"[archy] warning: {message}", err=True)

        warnings.showwarning = show  # ty: ignore[invalid-assignment]
        yield


class _ArchyGroup(click.Group):
    """Render a module-name collision as the usual one-line `Error:` (#531).

    Every command that scans reaches `_discover_modules`, so catching the error
    once here beats a handler at each of the ~10 call sites that would drift.
    """

    def invoke(self, ctx: click.Context) -> object:
        try:
            with _unreadable_directories_on_stderr():
                return super().invoke(ctx)
        except QualnameCollisionError as exc:
            raise click.ClickException(str(exc)) from exc
        except PermissionError as exc:
            # Such as a scan root that can be listed but not entered (#1099).
            # A traceback exits 1 too, but reads as a crash in archy.
            raise click.ClickException(f"permission denied: {exc.filename or exc}") from exc
        except OSError as exc:
            if exc.errno != errno.EPIPE:
                raise
            # Click's standalone_mode turns an EPIPE from a command's output
            # into exit 1 with no stderr. Exit 1 is a finding code for `check`,
            # `cycles --strict` and `diff --strict`, so `archy graph ... | head`
            # reads as a failed gate. Follow Python's own guidance instead:
            # redirect stdout to devnull at shutdown and die as if by SIGPIPE
            # (128 + 13 = 141). `archy mcp` speaks over stdio by design and
            # never writes command output, so its own transport is unaffected.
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


@dataclass(frozen=True)
class CliOption:
    """The command-line spelling of one field of a command's options model."""

    flag: str
    help: str
    show_default: bool | None = None
    type: click.ParamType | None = None
    """Set only where the field's annotation cannot say it, as for a file path."""


def options_from(
    model: type[BaseModel],
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare one option per field of `model` and pass the command `options=model(...)`.

    The field name is Click's parameter name, the field default is the option
    default, field order is `--help` order, and the `CliOption` in the field's
    `Annotated` metadata supplies the flag and help (#900).
    """

    def decorate(command: Callable[..., None]) -> Callable[..., None]:
        @functools.wraps(command)
        def wrapper(**params: object) -> None:
            values = {name: params.pop(name) for name in model.model_fields}
            command(options=model.model_validate(values), **params)

        # Reversed because Click lists the last-applied decorator first.
        for name, field in reversed(model.model_fields.items()):
            _option_for(name, field)(wrapper)
        return wrapper

    return decorate


def _option_for(name: str, field: FieldInfo) -> Callable[[Callable[..., None]], object]:
    spec = next((item for item in field.metadata if isinstance(item, CliOption)), None)
    if spec is None or field.is_required():
        raise TypeError(f"option field {name!r} needs a CliOption and a default")
    return click.option(
        spec.flag,
        name,
        type=spec.type or _click_type(name, field.annotation),
        default=field.default,
        show_default=spec.show_default,
        help=spec.help,
    )


def _click_type(name: str, annotation: object) -> type | click.Choice:
    """The Click type an annotation states: a `Literal` is a choice, `X | None` is `X`.

    Anything else is refused. A `bool` in particular would need `is_flag`, and
    passing it through would declare an option that takes a value instead.
    """
    if get_origin(annotation) in (Union, UnionType):
        members = [item for item in get_args(annotation) if item is not NoneType]
        if len(members) == 1:
            annotation = members[0]
    if get_origin(annotation) is Literal:
        return click.Choice(get_args(annotation))
    if annotation is str or annotation is int:
        return annotation
    raise TypeError(f"option field {name!r}: no Click type for {annotation!r}")


def _require(ok: bool, flag: str, constraint: str, value: object) -> None:
    """Raise a uniform ClickException for a failed CLI option bound-check."""
    if not ok:
        raise click.ClickException(f"--{flag} must be {constraint}; got {value}")


def _layer_config_errors(command: Callable[..., None]) -> Callable[..., None]:
    """Print a match-time LayerConfigError as the one-line CLI error (#750).

    `match_layer` raises while the graph is being read, not while the config is
    parsed, so the parse-time guards from #524 never see it: `check` reaches it
    through `compute_coverage`, `snapshot`, `simulate` and `diff` through their
    snapshot helpers. Wrapping a command keeps a new match-time call site inside
    it from reintroducing the traceback; a command that can reach `match_layer`
    has to carry this decorator or catch `LayerConfigError` itself, as `brief` does.
    `tests/test_cli_layer_config_guard.py` enforces that for every command whose
    calls reach `take_snapshot`, `compute_coverage`, `find_violations` or
    `find_reach_violations` (#822). For `check` it also covers `load_config`'s
    parse-time error, which `check` no longer catches inline (#826).
    """

    @functools.wraps(command)
    def wrapper(*args: object, **kwargs: object) -> None:
        try:
            command(*args, **kwargs)
        except LayerConfigError as exc:
            raise click.ClickException(str(exc)) from exc

    return wrapper


def _graph_kwargs_or_exit(path: Path) -> dict:
    """`graph_kwargs` for CLI callers: turn LayerConfigError into ClickException.

    `graph_kwargs` itself stays raising so MCP can map LayerConfigError to isError.
    Every CLI site that used to call `graph_kwargs(path)` (and `_load_graph`) goes
    through this helper or the matching catch in `_load_graph`, so a malformed
    archy.yaml prints a one-line Error instead of a traceback (#524, same class as #207).
    """
    try:
        return graph_kwargs(path)
    except LayerConfigError as exc:
        raise click.ClickException(str(exc)) from exc


def _load_graph(path: Path, *, internal_only: bool) -> nx.DiGraph:
    try:
        g = build_graph(
            path,
            **_graph_kwargs_or_exit(path),
            max_modules=resolve_max_modules(path),
        )
    except ScanTooLargeError as exc:
        raise click.ClickException(str(exc)) from exc
    except LayerConfigError as exc:
        # resolve_max_modules also loads the config; keep the same one-line Error.
        raise click.ClickException(str(exc)) from exc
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
