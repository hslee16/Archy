"""Commands that show the import graph: `graph`, `impact`, `affected`, `dsm`, `render`.

archy:owns        affected, dsm, graph, impact, render
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import click
import networkx as nx

from archy.affected import Affected, find_affected
from archy.cli_app import _load_graph, _require, format_option, main, path_argument
from archy.cli_render_graph import (
    _affected_to_dict,
    _affected_to_text,
    _graph_to_text,
    _impact_to_dict,
    _impact_to_text,
    _quiet_note_lines,
)
from archy.gitlog import (
    resolve_changed_paths,
)
from archy.graph import (
    graph_to_dict,
    suggest_modules,
)
from archy.history import read_with_skipped as read_history_with_skipped
from archy.impact import DEFAULT_MAX_CHAINS, find_impact
from archy.render import DEFAULT_MAX_NODES as RENDER_MAX_NODES
from archy.render import render_dsm_html, render_trend_html
from archy.scan_config import resolve_run_all


@main.command()
@path_argument()
@format_option(choices=("json", "dot", "text"))
@click.option(
    "--internal-only",
    is_flag=True,
    help="Hide edges to external (third-party / stdlib) modules.",
)
def graph(path: Path, fmt: str, internal_only: bool) -> None:
    """Build the import graph for a Python project rooted at PATH."""
    g = _load_graph(path, internal_only=internal_only)

    if fmt == "json":
        click.echo(json.dumps(graph_to_dict(g), indent=2, sort_keys=True))
    elif fmt == "dot":
        click.echo(_graph_to_dot(g))
    else:
        click.echo(_graph_to_text(g))


@main.command()
@path_argument()
@click.option(
    "--file",
    "files",
    type=click.Path(path_type=Path),
    multiple=True,
    required=True,
    help="Changed file path. Repeat for multiple files.",
)
@format_option()
@click.option(
    "--max-chains",
    type=int,
    default=DEFAULT_MAX_CHAINS,
    show_default=True,
    help="Max causal chains (shortest import path to a changed module) to "
    "report, ranked closest-first. Use a negative value for all.",
)
def impact(path: Path, files: tuple[Path, ...], fmt: str, max_chains: int) -> None:
    """List internal modules that depend on the given file(s).

    Resolves each --file to a qualname via the import graph and prints
    every module that transitively imports any of them, with the shortest
    import path back to a changed module (the "because") for the closest
    dependents.
    """
    if max_chains == 0:
        raise click.ClickException(
            "--max-chains must be negative (for all) or positive (for a limit); got 0"
        )

    g = _load_graph(path, internal_only=True)
    result = find_impact(
        g,
        resolve_changed_paths(path, list(files)),
        max_chains=max_chains,
    )

    if fmt == "json":
        click.echo(json.dumps(_impact_to_dict(result), indent=2, sort_keys=True))
    else:
        click.echo(_impact_to_text(result))


@main.command()
@path_argument()
@click.argument("files", nargs=-1, type=click.Path(path_type=Path))
@click.option(
    "--stdin",
    "from_stdin",
    is_flag=True,
    default=False,
    help=(
        "Read changed file paths from stdin, one per line. These are MERGED "
        "with any FILES passed as positional arguments (both sources combine; "
        "they are not alternatives). Pairs with "
        "`git diff --name-only | archy affected --stdin`. Relative paths are "
        "tried under PATH first, then at its git work-tree root if missing "
        "(kept only if that file exists inside PATH). "
        "Use `git diff --relative --name-only` from PATH for project-relative paths."
    ),
)
@click.option(
    "-d",
    "--depth",
    type=int,
    default=None,
    help="Stop after this many reverse-dependency hops; the output then counts the tests "
    "and modules beyond them. Unbounded by default.",
)
@click.option(
    "-f",
    "--filter",
    "test_filter",
    type=str,
    default=None,
    help="Recursive glob (matched against project-relative paths) identifying test files. "
    "Defaults to pytest conventions: test_*.py, *_test.py, anything under a tests/ directory. "
    "A glob that matches no file is an error, with a did-you-mean when a directory is close.",
)
@click.option(
    "-j",
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Emit JSON instead of human-readable text.",
)
@click.option(
    "-q",
    "--quiet",
    is_flag=True,
    default=False,
    help="Emit one affected test FILE PATH per line. Use --print0 with xargs -0.",
)
@click.option(
    "--print0",
    is_flag=True,
    help="Terminate each quiet output path with a NUL byte for xargs -0. Requires --quiet.",
)
def affected(
    path: Path,
    files: tuple[Path, ...],
    from_stdin: bool,
    depth: int | None,
    test_filter: str | None,
    as_json: bool,
    quiet: bool,
    print0: bool,
) -> None:
    """Map changed source files to impacted modules and test files.

    A changed file matching `affected.run_all_when_changed` in archy.yaml
    selects every test file, and the output says which file did.

    Internal-only at launch: third-party and vendored code is not
    traced through. See docs/SPEC_INDEX_AND_INSTALL.md Q3.
    """
    if as_json and quiet:
        raise click.UsageError("--json and --quiet are mutually exclusive.")
    if print0 and not quiet:
        raise click.UsageError("--print0 requires --quiet.")
    _require_depth_bound(depth)

    # Positional FILES and --stdin are intentionally MERGED, not exclusive:
    # a caller can name a few files and pipe the rest (the help text says so).
    file_list = list(files)
    if from_stdin:
        file_list.extend(Path(_unquote_git_path(line)) for line in sys.stdin if line.strip())
    if not file_list:
        raise click.UsageError(
            "No changed files provided. Pass files as arguments or use --stdin "
            "(for example: `git diff --name-only | archy affected --stdin`)."
        )

    g = _load_graph(path, internal_only=True)
    resolved = resolve_changed_paths(path, file_list)
    try:
        result = find_affected(
            g,
            resolved,
            project_root=path,
            depth=depth,
            test_filter=test_filter,
            run_all=resolve_run_all(path),
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(json.dumps(_affected_to_dict(result), indent=2, sort_keys=True))
    elif quiet:
        for test_path in _affected_test_paths(g, result):
            if print0:
                click.echo(os.fsencode(test_path) + b"\0", nl=False)
            else:
                click.echo(test_path)
        for line in _quiet_note_lines(result):
            click.echo(line, err=True)
    else:
        click.echo(_affected_to_text(result))


_GIT_ESCAPE_RE = re.compile(rb'\\([0-7]{1,3}|[abfnrtv\\"])')
_GIT_SIMPLE_ESCAPES = {
    b"a": b"\a",
    b"b": b"\b",
    b"f": b"\f",
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"v": b"\v",
    b"\\": b"\\",
    b'"': b'"',
}


def _unquote_git_path(line: str) -> str:
    """Decode git's C-quoted path output (`"caf\\303\\251.py"` -> `café.py`)."""
    s = line.strip()
    if len(s) < 2 or not (s.startswith('"') and s.endswith('"')):
        return s
    try:
        raw = s[1:-1].encode("utf-8", errors="strict")
        unescaped = _GIT_ESCAPE_RE.sub(
            lambda m: (
                bytes([int(m.group(1), 8) & 0xFF])
                if m.group(1)[:1].isdigit()
                else _GIT_SIMPLE_ESCAPES[m.group(1)]
            ),
            raw,
        )
        return unescaped.decode("utf-8", errors="strict")
    except UnicodeError:
        return s


def _require_depth_bound(depth: int | None) -> None:
    """Refuse an out-of-range --depth; None is the unbounded default."""
    if depth is not None:
        _require(depth >= 1, "depth", ">= 1", depth)


def _dsm_options(
    *,
    helps: dict[str, str],
    max_nodes: int,
    show_default: bool | None = None,
    after_group: Callable[[Callable[..., None]], Callable[..., None]] | None = None,
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare the six matrix options, keeping DSM's --format after --group."""
    options = [
        click.option(
            "--group",
            "group_by",
            type=click.Choice(["community", "layer", "topological"]),
            default="community",
            help=helps["group"],
        ),
        click.option(
            "--weight",
            type=click.Choice(["imports", "calls"]),
            default="imports",
            help=helps["weight"],
        ),
        click.option("--focus", type=str, default=None, help=helps["focus"]),
        click.option("--focus-depth", type=int, default=1, help=helps["focus-depth"]),
        click.option("--package", type=str, default=None, help=helps["package"]),
        click.option(
            "--max-nodes",
            type=int,
            default=max_nodes,
            show_default=show_default,
            help=helps["max-nodes"],
        ),
    ]
    if after_group is not None:
        options.insert(1, after_group)

    def decorate(command: Callable[..., None]) -> Callable[..., None]:
        # Click reverses the accumulated params when it builds the command.
        for option in reversed(options):
            command = option(command)
        return command

    return decorate


@main.command()
@path_argument()
@_dsm_options(
    helps={
        "group": "How to order rows/columns. Defaults to community-detected blocks.",
        "weight": (
            "Cell value: binary edge presence (imports) or call_count, "
            "floored at 1 for import-only edges (calls)."
        ),
        "focus": "Qualname to focus on; keeps focus + its N-hop neighborhood.",
        "focus-depth": "Hop count for --focus (default 1).",
        "package": "Keep only modules whose qualname starts with this prefix.",
        "max-nodes": "ASCII rendering refuses graphs larger than this.",
    },
    max_nodes=80,
    after_group=click.option(
        "--format",
        "fmt",
        type=click.Choice(["ascii", "json"]),
        default="ascii",
        help="Output format. ASCII rejects graphs over --max-nodes.",
    ),
)
@click.option(
    "--diff",
    "diff_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to a previously written DSM JSON. Renders the diff against current.",
)
def dsm(
    path: Path,
    group_by: str,
    fmt: str,
    weight: str,
    focus: str | None,
    focus_depth: int,
    package: str | None,
    max_nodes: int,
    diff_path: Path | None,
) -> None:
    """Design Structure Matrix view of the import graph.

    A DSM places modules on both axes in a chosen ordering; cell
    (row=source, col=target) is non-empty when source imports target.
    Use `--group=community` to see block-diagonal cohesion,
    `--group=layer` for layer-violation forensics, or
    `--group=topological` to localize back-edges (entries below the
    diagonal within an SCC block, where the source row follows the target column).

    For large projects, narrow with `--focus=<module>` or
    `--package=<prefix>`, or use `--format=json` and let the agent
    consume the structured view.
    """
    _require_dsm_bounds(focus_depth, max_nodes)

    from archy.dsm import (
        diff_dsm,
        read_dsm,
        render_ascii,
        render_diff_text,
        render_json,
    )

    current = _dsm_from_path(
        path,
        group_by=group_by,
        weight=weight,
        focus=focus,
        focus_depth=focus_depth,
        package=package,
    )

    if diff_path is not None:
        try:
            before = read_dsm(diff_path)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        if before is None:
            raise click.ClickException(f"no DSM snapshot at {diff_path}.")
        diff = diff_dsm(before, current)
        if fmt == "json":
            click.echo(json.dumps(diff.model_dump(), indent=2, sort_keys=True))
        else:
            click.echo(render_diff_text(diff, current, before))
        return

    if fmt == "json":
        click.echo(json.dumps(render_json(current), indent=2, sort_keys=True))
    else:
        click.echo(render_ascii(current, max_nodes=max_nodes))


@main.command()
@path_argument()
@click.option(
    "--view",
    type=click.Choice(["dsm", "trend"]),
    default="dsm",
    show_default=True,
    help="Which view to render.",
)
@click.option(
    "--out",
    "out_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Write the HTML here. Defaults to stdout.",
)
@_dsm_options(
    helps={
        "group": "dsm view: how to order rows/columns.",
        "weight": (
            "dsm view: cell value, edge presence (imports) or call_count, "
            "floored at 1 for import-only edges (calls)."
        ),
        "focus": "dsm view: qualname to focus on; keeps focus + its N-hop neighborhood.",
        "focus-depth": "dsm view: hop count for --focus.",
        "package": "dsm view: keep only modules whose qualname starts with this prefix.",
        "max-nodes": "dsm view: refuse to render matrices larger than this.",
    },
    max_nodes=RENDER_MAX_NODES,
    show_default=True,
)
@click.option(
    "--last",
    "last_n",
    type=int,
    default=10,
    show_default=True,
    help="trend view: number of most-recent records to plot.",
)
def render(
    path: Path,
    view: str,
    out_path: Path | None,
    group_by: str,
    weight: str,
    focus: str | None,
    focus_depth: int,
    package: str | None,
    max_nodes: int,
    last_n: int,
) -> None:
    """Render a view as a self-contained HTML file (offline, no JS, no CDN).

    `--view=dsm` draws the Design Structure Matrix, back-edges in red;
    `--view=trend` plots the five axes over .archy/history.jsonl. Output is
    byte-stable for a fixed input, so two exports diff cleanly.

    Options are per-view (see the `dsm view:` / `trend view:` help text) and
    ignored by the other view. There is no `graph` view: a node-link diagram
    needs a vendored layout engine and carries the least signal of the three,
    so it stays deferred (docs/SPEC_VISUALIZATION.md).
    """
    if view == "trend":
        _require(last_n >= 1, "last", ">= 1", last_n)
        rows, skipped = read_history_with_skipped(path / ".archy" / "history.jsonl")
        html = render_trend_html(rows, last_n=last_n, skipped=skipped)
    else:
        _require_dsm_bounds(focus_depth, max_nodes)

        matrix = _dsm_from_path(
            path,
            group_by=group_by,
            weight=weight,
            focus=focus,
            focus_depth=focus_depth,
            package=package,
        )
        try:
            html = render_dsm_html(matrix, max_nodes=max_nodes)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

    if out_path is None:
        click.echo(html, nl=False)
        return
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html, encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        safe_path = str(out_path).encode("utf-8", "backslashreplace").decode("utf-8")
        safe_exc = str(exc).encode("utf-8", "backslashreplace").decode("utf-8")
        raise click.ClickException(f"cannot write {safe_path}: {safe_exc}") from exc
    click.echo(f"Wrote {out_path}", err=True)


def _require_dsm_bounds(focus_depth: int, max_nodes: int) -> None:
    """Refuse out-of-range --focus-depth/--max-nodes before the graph is loaded."""
    _require(focus_depth >= 0, "focus-depth", ">= 0", focus_depth)
    _require(max_nodes >= 1, "max-nodes", ">= 1", max_nodes)


def _dsm_from_path(
    path: Path,
    *,
    group_by: str,
    weight: str,
    focus: str | None,
    focus_depth: int,
    package: str | None,
):
    """Load the graph and build the DSM, for `dsm` and `render` (#422).

    The six knobs were written out at both call sites, so adding a seventh
    meant remembering to edit two places. The `archy.dsm` import stays deferred
    here, as it was at both sites: it pulls the matrix machinery in only for the
    two commands that need it.
    """
    from archy.dsm import GroupBy, Weight, build_dsm

    try:
        return build_dsm(
            _load_graph(path, internal_only=False),
            group_by=cast(GroupBy, group_by),
            weight=cast(Weight, weight),
            focus=focus,
            focus_depth=focus_depth,
            package=package,
            suggest=suggest_modules,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


def _affected_test_paths(graph: nx.DiGraph, result: Affected) -> list[str]:
    """File paths for the impacted tests.

    Falls back to the qualname if a node has no resolvable path (which
    shouldn't happen for internal nodes, but degrades safely).
    """
    out: list[str] = []
    for qualname in result.impacted_tests:
        path = graph.nodes[qualname].get("path")
        out.append(str(path) if path else qualname)
    return out


def _graph_to_dot(g: nx.DiGraph) -> str:
    lines = ["digraph imports {", '  rankdir="LR";']
    for n, d in sorted(g.nodes(data=True)):
        style = ' style="dashed" color="gray"' if d.get("external") else ""
        lines.append(f'  "{n}"[{style.strip()}];')
    for u, v in sorted(g.edges()):
        lines.append(f'  "{u}" -> "{v}";')
    lines.append("}")
    return "\n".join(lines)
