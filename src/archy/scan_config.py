"""What archy.yaml says about the scan itself: which directories, which roots, how many modules.

The translation of a DISCOVERED archy.yaml's `exclude:`, `roots:` and
`max_modules:` into scan arguments, shared by the CLI and the MCP server so the
two surfaces cannot see different module sets (#395: they used to carry
byte-identical copies). The `check` paths, which load their config themselves
(possibly from an explicit `--config`), go through `scan_kwargs`, so each field
is translated in exactly one place.

It lives in its own module, beside the two boundaries, rather than in
`archy.layers`: the translation needs `archy.graph`'s defaults, and making the
policy layer import the graph layer lengthened archy's longest import chain
from 7 to 9 for the sake of two small functions.

archy:owns        graph_kwargs, resolve_exclude_type_checking, resolve_max_modules,
                  resolve_run_all, scan_args, scan_kwargs
archy:mirrored-by resolve_exclude_type_checking -> archy.cli_history,
                  archy.mcp_runs_check, resolve_run_all -> archy.cli_graph,
                  archy.mcp_runs_graph, scan_kwargs -> archy.cli_check,
                  archy.mcp_runs_brief, archy.mcp_runs_check
"""

from __future__ import annotations

from pathlib import Path

from archy.graph_models import DEFAULT_IGNORED_DIRS, effective_max_modules
from archy.layers_config import discover_config, load_config
from archy.layers_models import LayerConfig
from archy.run_all import RunAllRule


def graph_kwargs(path: Path) -> dict:
    """`build_graph` / `discover_modules` kwargs from the archy.yaml governing `path`.

    Missing config means `{}`; malformed config is a real bug the user wants to
    see, so `LayerConfigError` propagates.
    """
    config_path = discover_config(path)
    if config_path is None:
        return {}
    return _dir_kwargs(load_config(config_path))


def scan_args(path: Path) -> dict:
    """`graph_kwargs` plus `max_modules`, from ONE read of the archy.yaml governing `path`.

    The CLI sites that used to call `graph_kwargs` and `resolve_max_modules`
    back to back loaded and validated the config twice (#669). Malformed config
    still raises `LayerConfigError`.
    """
    config_path = discover_config(path)
    if config_path is None:
        return {"max_modules": effective_max_modules(None)}
    return scan_kwargs(load_config(config_path))


def scan_kwargs(config: LayerConfig) -> dict:
    """Every scan argument an already-loaded config implies, for the `check` paths.

    `graph_kwargs` leaves out `max_modules` because its callers resolve the guard
    separately (`resolve_max_modules`) and pass it themselves; passing it twice
    would be a TypeError.
    """
    return {**_dir_kwargs(config), "max_modules": effective_max_modules(config.max_modules)}


def _dir_kwargs(config: LayerConfig) -> dict:
    return {
        "ignored_dirs": DEFAULT_IGNORED_DIRS | frozenset(config.exclude),
        "extra_roots": config.roots,
    }


def resolve_max_modules(path: Path) -> int | None:
    """The scan-size guard for `path`: archy.yaml's `max_modules`, else the default."""
    config_path = discover_config(path)
    configured = load_config(config_path).max_modules if config_path is not None else None
    return effective_max_modules(configured)


def resolve_run_all(path: Path) -> RunAllRule | None:
    """The `affected.run_all_when_changed` rule governing `path`, or None without one."""
    config_path = discover_config(path)
    if config_path is None:
        return None
    patterns = load_config(config_path).run_all_when_changed
    return RunAllRule(base=config_path.parent, patterns=patterns) if patterns else None


def resolve_exclude_type_checking(path: Path, override: bool | None) -> bool:
    """Whether `cycles` leaves out TYPE_CHECKING-only edges for `path`.

    An explicit `override` (the CLI flag or the MCP argument) wins in either
    direction; otherwise archy.yaml's `exclude_type_checking_imports`, else off.
    """
    if override is not None:
        return override
    config_path = discover_config(path)
    configured = (
        load_config(config_path).exclude_type_checking_imports if config_path is not None else None
    )
    return bool(configured)
