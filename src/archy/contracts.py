"""Wrap import-linter's contract checks behind a stable archy interface.

archy.yaml ships direct-edge layer rules; import-linter ships transitive
contracts (Layers, Forbidden, Independence, Protected, AcyclicSiblings, and
from 2.17 PrivateModules).
This module surfaces import-linter results as frozen pydantic models, ready
for `archy contracts` (CLI) or `archy_check(contracts=True)` (MCP, which
nests the result under `CheckPayload.contracts`) to consume.

Config resolution order:
  1. Explicit `config_filename` argument (.importlinter or pyproject.toml).
  2. A `[importlinter]` section in `setup.cfg`, else `.importlinter`, else
     `[tool.importlinter]` in `pyproject.toml`, in the project root (#1227, #1584): the
     canonical contracts config.
     Supports every import-linter contract type and `ignore_imports` whitelists for
     legitimate transitive edges. Recommended for any project that needs
     more than a clean direct-edge rule.
  3. `archy.yaml`, translated to a list of Forbidden contracts (one per
     `forbid` rule): the file the caller already checked against
     (`archy_config`), else the one in the project root. Best-effort fallback so a project
     with only an archy.yaml can run `archy contracts` without extra
     config; emits a UserWarning because this path cannot express
     `ignore_imports` (transitive false-positives are unavoidable).

import-linter is an optional dependency. Without it installed, the public
functions raise `ContractsNotAvailable` with an actionable message. The
wrap depends on non-public entry points (`_register_contract_types`, or
`_register_built_in_contract_types` from 2.17, and `_parse_contract_type_string`)
and on the `UserOptions` shape; `pyproject.toml` caps the range at the newest tested minor, and
`tests/test_contracts.py` exercises the surface end-to-end so a pin override
breaks loudly.

archy:owns        ContractsConfigError, ContractsNotAvailable, ContractsResult,
                  run_contracts
archy:mirrored-by ContractsConfigError -> archy.cli_check, archy.mcp_runs_contracts,
                  ContractsNotAvailable -> archy.cli_check, archy.mcp_runs_contracts,
                  run_contracts -> archy.cli_check, archy.mcp_runs_contracts
"""

from __future__ import annotations

import configparser
import contextlib
import os
import re
import sys
import warnings
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import tomli
from pydantic import BaseModel, ConfigDict, computed_field

from archy.contracts_copies import find_spec, foreign_location, import_locations, other_copy_message
from archy.contracts_models import ContractCheck
from archy.graph import build_graph
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.layers import (
    LayerConfig,
    LayerConfigError,
    check_external_patterns,
    is_floating_pattern,
    load_config,
)

if TYPE_CHECKING:
    import networkx as nx
    from grimp import ImportGraph
    from importlinter.application.ports.reporting import Report
    from importlinter.application.user_options import UserOptions
    from importlinter.domain.imports import ModuleExpression


class ContractsResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    kept: int
    broken: int
    module_count: int
    import_count: int
    contracts: tuple[ContractCheck, ...] = ()
    # Directories inside a root package that import-linter's engine (grimp) does
    # not read, because they hold `.py` files but no `__init__.py` (#528). Any
    # path through them is invisible, so a "kept" verdict says nothing about
    # those modules. A NOTE on the verdict, deliberately not part of `verified`:
    # a stray scripts or fixtures directory would otherwise fail every existing
    # `archy contracts` gate with no way to silence it.
    unscanned_dirs: tuple[str, ...] = ()
    # Where the contracts came from, so a message about them can name the file,
    # and whether they were translated from archy.yaml `forbid:` rules (the
    # remedy differs: an import-linter config wants a contract section).
    source: str | None = None
    derived_from_archy_yaml: bool = False

    @property
    def all_kept(self) -> bool:
        return self.broken == 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def unverifiable(self) -> int:
        """How many contracts could not have failed.

        A `@computed_field`, not a plain property: consumers read this off
        `model_dump()` and a plain property is dropped there silently.
        """
        return sum(1 for c in self.contracts if c.matched_nothing)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def verified(self) -> bool:
        """Every contract was both evaluated and held.

        The verdict callers actually want. `all_kept` cannot answer it: a
        contract that matched no module is trivially "kept" (#435). Zero
        contracts is the same fact one step further: nothing was evaluated, so
        nothing was verified (#775).
        """
        return bool(self.contracts) and self.broken == 0 and self.unverifiable == 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def unverified_reason(self) -> str | None:
        """Why a run with no contract to evaluate verified nothing, or None.

        A config that is present but defines no contract (an `.importlinter`
        with no contract sections, an `archy.yaml` with no `forbid:` rules)
        otherwise reads exactly like a clean codebase.
        """
        if self.contracts:
            return None
        where = f" in {self.source}" if self.source else ""
        remedy = (
            "add `forbid:` rules to it"
            if self.derived_from_archy_yaml
            else "add an import-linter contract section to it"
        )
        return f"no contracts defined{where}, so nothing was checked; {remedy}"


class ContractsNotAvailable(RuntimeError):
    """Raised when `import-linter` is not installed."""


class ContractsConfigError(RuntimeError):
    """Raised when the .importlinter file is missing or invalid."""


def run_contracts(
    project_dir: Path,
    config_filename: str | Path | None = None,
    *,
    archy_config: Path | None = None,
) -> ContractsResult:
    """Run import-linter against `project_dir` and return a structured result.

    `project_dir` must contain (or be the parent of) an importable copy of
    the package(s) named in the config; import-linter's graph builder uses
    runtime `import` resolution.

    Config resolution: `config_filename` (if given) wins; otherwise prefers
    import-linter's own config in `project_dir` (a `[importlinter]` section of
    `setup.cfg`, then `.importlinter`, then `[tool.importlinter]` in
    `pyproject.toml`, #1227, #1584);
    otherwise falls back to translating
    `archy_config` (else `project_dir/archy.yaml`) into Forbidden contracts.
    A caller that ran a layer check passes the config it used, so the
    transitive verdict is about the same rules (#1222). Raises
    `ContractsConfigError` if none are present.
    """
    _require_import_linter()
    project_dir = project_dir.resolve()

    if config_filename is not None:
        return _run_config_file(project_dir, _checked_config_path(config_filename))
    discovered = _discovered_config(project_dir)
    if discovered is not None:
        return _run_config_file(project_dir, discovered)

    archy_yaml_path = (
        archy_config.resolve() if archy_config is not None else project_dir / "archy.yaml"
    )
    if not archy_yaml_path.exists():
        raise ContractsConfigError(
            f"no contracts config found in {project_dir}: expected `setup.cfg` "
            "(`[importlinter]`), `.importlinter`, "
            "`pyproject.toml` (`[tool.importlinter]`) "
            "(canonical, supports every import-linter contract type and ignore_imports whitelists) "
            "or `archy.yaml` (best-effort fallback that translates `forbid:` rules to "
            "transitive Forbidden contracts). See "
            "https://import-linter.readthedocs.io/en/stable/contract_types.html"
        )
    user_options = _derive_user_options(archy_yaml_path, project_dir)
    warnings.warn(
        "deriving transitive contracts from archy.yaml `forbid:` is a best-effort "
        "fallback and cannot express ignore_imports / whitelisted edges. For any "
        "project that needs to allow legitimate transitive paths, add a "
        ".importlinter file (the canonical contracts config). See "
        "https://import-linter.readthedocs.io/en/stable/contract_types.html",
        UserWarning,
        stacklevel=2,
    )
    with _ProjectOnSysPath(project_dir):
        return _drive_import_linter(user_options=user_options, derived_from=str(archy_yaml_path))


def _discovered_config(project_dir: Path) -> Path | None:
    """The first file in `project_dir` that carries import-linter contracts.

    `lint-imports` reads `setup.cfg`, `.importlinter` and `pyproject.toml` in order; a
    `setup.cfg` or `pyproject.toml` only counts when it holds the import-linter
    section, since most projects have those files for other tools (#1227).
    """
    setup_cfg = project_dir / "setup.cfg"
    if setup_cfg.is_file() and _cfg_has_section(setup_cfg):
        return setup_cfg
    candidate = project_dir / ".importlinter"
    if candidate.is_file():
        return candidate
    pyproject = project_dir / "pyproject.toml"
    if pyproject.is_file() and _toml_has_section(pyproject):
        return pyproject
    return None


def _cfg_has_section(path: Path) -> bool:
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return False
    return "importlinter" in parser.sections()


def _toml_has_section(path: Path) -> bool:
    try:
        data = tomli.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return False
    tool = data.get("tool")
    return isinstance(tool, dict) and "importlinter" in tool


def _require_import_linter() -> None:
    try:
        from importlinter import configuration as _configuration  # noqa: F401
    except ImportError as exc:
        raise ContractsNotAvailable(
            "import-linter is not installed. "
            "Install with `pip install archy[contracts]` to use this feature."
        ) from exc


def _checked_config_path(config_filename: str | Path) -> Path:
    """The explicitly named config, resolved; refused unless it is an existing file."""
    config_path = Path(config_filename).resolve()
    if not config_path.exists():
        raise ContractsConfigError(f"contracts config not found: {config_path}")
    if not config_path.is_file():
        raise ContractsConfigError(
            f"contracts config must be a file, not a directory: {config_path}"
        )
    return config_path


def _run_config_file(project_dir: Path, config_path: Path) -> ContractsResult:
    with _ProjectOnSysPath(project_dir):
        return _drive_import_linter(
            config_path=config_path, vet_roots=partial(_reject_other_copies, project_dir)
        )


def _reject_other_copies(project_dir: Path, user_options: UserOptions) -> None:
    """The derived run's other-copy refusal, for a config read from a file (#1278).

    A root `project_dir` does not hold is left alone: a config may name a package
    that is not there at all.
    """
    for root in _root_packages(user_options):
        location = foreign_location(root, project_dir)
        if location is not None:
            raise ContractsConfigError(other_copy_message(root, location, project_dir))


def _derive_user_options(archy_yaml_path: Path, project_dir: Path) -> UserOptions:
    try:
        return _archy_yaml_to_user_options(archy_yaml_path, project_dir)
    except LayerConfigError as exc:
        raise ContractsConfigError(
            f"could not derive contracts from {archy_yaml_path}: {exc}"
        ) from exc


@contextlib.contextmanager
def _silenced_consoles() -> Iterator[None]:
    """Mute import-linter's spinner and progress bar for the length of a run.

    Both draw on rich consoles that write to stdout when `FORCE_COLOR` is set, which
    corrupts `--format json` (#1695). The spinner uses import-linter's own console and
    the progress bar rich's global one.
    """
    from importlinter.application import output
    from rich import get_console

    consoles = (output.console, get_console())
    prior = [console.quiet for console in consoles]
    for console in consoles:
        console.quiet = True
    try:
        yield
    finally:
        for console, quiet in zip(consoles, prior, strict=True):
            console.quiet = quiet


def _drive_import_linter(
    *,
    config_path: Path | None = None,
    user_options: UserOptions | None = None,
    derived_from: str | None = None,
    vet_roots: Callable[[UserOptions], None] | None = None,
) -> ContractsResult:
    """The narrow surface we depend on inside import-linter.

    Either pass `config_path` (we delegate reading to import-linter's
    INI/TOML readers) or pass pre-built `user_options` (used when we
    derive contracts from archy.yaml). Imports are deferred so the
    optional-dep guard in `run_contracts` triggers first.
    """
    from grimp.exceptions import GrimpException
    from importlinter import configuration
    from importlinter.application.use_cases import create_report
    from importlinter.application.user_options import InvalidUserOptions
    from importlinter.domain.contract import NoSuchContractType
    from importlinter.domain.helpers import MissingImport

    configuration.configure()
    prior_cwd = Path.cwd()
    try:
        if user_options is None:
            assert config_path is not None
            # import-linter's INI reader resolves config_filename relative to
            # cwd; chdir into the config's directory for the duration of
            # read+report, then restore.
            os.chdir(config_path.parent)
            user_options = _read_user_options(config_path)
        _register_contract_types(user_options)
        if vet_roots is not None:
            vet_roots(user_options)
        report = _silenced_consoles()(create_report)(user_options, cache_dir=None)
    except (
        configparser.Error,
        FileNotFoundError,
        MissingImport,
        NoSuchContractType,
        GrimpException,
        InvalidUserOptions,  # from 2.17, e.g. two contracts sharing an id
        ValueError,  # `_read_user_options`, and TOMLDecodeError from either TOML parser
    ) as exc:
        message = _refusal_message(exc, config_path, user_options, derived_from)
        raise ContractsConfigError(message) from exc
    finally:
        os.chdir(prior_cwd)

    source = str(config_path) if config_path is not None else derived_from
    _reject_unreadable_contracts(report, source)
    return ContractsResult(
        source=str(config_path) if config_path is not None else derived_from,
        derived_from_archy_yaml=config_path is None and derived_from is not None,
        unscanned_dirs=_unscanned_dirs(_root_packages(user_options)),
        kept=int(report.kept_count),
        broken=int(report.broken_count),
        module_count=int(report.module_count),
        import_count=int(report.import_count),
        contracts=_contract_checks(report),
    )


def _read_user_options(config_path: Path) -> UserOptions:
    """Read the config, with a `ValueError` for a shape import-linter would crash on.

    import-linter does not check these and raises a bare `KeyError`, `TypeError` or
    similar (#1759). They are checked here, before the report is built, because the
    same exceptions out of `create_report` can be a bug and must not read as a config
    error.
    """
    from importlinter.application.use_cases import read_user_options

    try:
        user_options = read_user_options(config_filename=config_path.name)
    except KeyError as exc:
        raise ValueError("set `root_package` or `root_packages`") from exc
    except (AttributeError, TypeError) as exc:
        raise ValueError(
            "`tool.importlinter` must be a table and its contracts an array of tables "
            "(`[[tool.importlinter.contracts]]`)"
        ) from exc
    roots = user_options.session_options["root_packages"]
    # A string passes: import-linter reads its letters as names and refuses the first one itself.
    if (
        not isinstance(roots, (list, str))
        or not roots
        or any(not isinstance(r, str) for r in roots)
    ):
        raise ValueError("`root_package` must be one name, `root_packages` a list of names")
    for number, contract in enumerate(user_options.contracts_options, start=1):
        _check_contract_shape(contract, number)
    _check_contract_types(user_options)
    return user_options


def _check_contract_shape(contract: dict[str, object], number: int) -> None:
    from importlinter.application import use_cases

    label = contract.get("name") or contract.get("id") or number
    if "name" not in contract:
        raise ValueError(f"contract {label!r} has no `name`")
    if not isinstance(contract.get("type"), str):
        raise ValueError(f"contract {label!r} needs a `type`, written as one string")
    # From 2.17 a non-string `id` is a `TypeError`; before that it runs, so it is left alone.
    from_2_17 = not hasattr(use_cases, "_register_contract_types")
    if from_2_17 and not isinstance(contract.get("id", ""), str):
        raise ValueError(f"the `id` of contract {label!r} must be a string")


def _check_contract_types(user_options: UserOptions) -> None:
    """Load each custom contract type once, so a bad entry is refused by name."""
    from importlinter.application import use_cases

    parse = use_cases._parse_contract_type_string
    entries = user_options.session_options.get("contract_types") or []
    if not isinstance(entries, list):
        raise ValueError(
            "`contract_types` must be a list of `name: module.Class` entries "
            "(in an INI file, each on its own line below the key)"
        )
    for entry in entries:
        try:
            parse(entry)
        except (AssertionError, AttributeError, ImportError, TypeError, ValueError) as exc:
            reason = f": {exc}" if str(exc) else ""
            raise ValueError(
                f"`contract_types` entry {entry!r} is not a loadable `name: module.Class`{reason}"
            ) from exc


def _reject_unreadable_contracts(report: Report, source: str | None) -> None:
    """Refuse a run in which import-linter could not read a contract.

    It returns rather than raises, and stops there: that contract and every later
    one are missing from the checks, so what is left is not a verdict (#1581).
    """
    if not report.could_not_run:
        return
    reasons = "; ".join(
        f"contract {name!r} is not configured correctly: "
        + ", ".join(f"{field}: {error}" for field, error in invalid.errors.items())
        for name, invalid in report.invalid_contract_options.items()
    )
    raise ContractsConfigError(f"{source}: {reasons}")


def _contract_checks(report: Report) -> tuple[ContractCheck, ...]:
    contracts: list[ContractCheck] = []
    for contract, check in report.get_contracts_and_checks():
        unmatched, matched_nothing = _expression_coverage(contract, report.graph)
        contracts.append(
            ContractCheck(
                name=str(contract.name),
                contract_type=type(contract).__name__,
                kept=bool(check.kept),
                # import-linter keeps some metadata as sets (layers'
                # undeclared_modules); sort them so JSON output is stable.
                metadata={
                    k: sorted(v, key=str) if isinstance(v, (set, frozenset)) else v
                    for k, v in check.metadata.items()
                },
                warnings=tuple(check.warnings),
                unmatched_expressions=unmatched,
                matched_nothing=matched_nothing,
            )
        )
    return tuple(contracts)


def _register_contract_types(user_options: UserOptions) -> None:
    """Fill import-linter's contract-type registry before `create_report`.

    Both names are private. Up to 2.16 one function registers the built-in and the
    config's custom types; 2.17 registers only the built-ins here and resolves the
    custom ones itself while building the report.
    """
    from importlinter.application import use_cases

    register = getattr(use_cases, "_register_contract_types", None)
    if register is not None:
        register(user_options)
    else:
        use_cases._register_built_in_contract_types()  # ty: ignore[unresolved-attribute]


def _refusal_message(
    exc: Exception,
    config_path: Path | None,
    user_options: UserOptions | None,
    derived_from: str | None,
) -> str:
    """Why import-linter could not run, prefixed with the config at fault."""
    from grimp.exceptions import NotATopLevelModule

    derived_name = Path(derived_from or "archy.yaml").name
    source = (
        str(config_path) if config_path is not None else f"contracts derived from {derived_name}"
    )
    reason = " ".join(str(exc).splitlines()) or type(exc).__name__
    if isinstance(exc, NotATopLevelModule) and user_options is not None:
        reason += _top_level_hint(user_options)
    elif _is_single_module_root_error(exc, reason):
        reason += "; root_package must name a package, but the configured root is a module"
    elif isinstance(exc, ValueError) and re.fullmatch(r"Module '.+' does not exist\.", reason):
        reason = _unknown_module_reason(reason, derived_name)
    return f"{source}: {reason}"


def _is_single_module_root_error(exc: Exception, reason: str) -> bool:
    """Whether import-linter rejected a single-file module as a package root."""
    from importlinter.application.user_options import InvalidUserOptions

    return isinstance(exc, InvalidUserOptions) and "is a module, not a package" in reason


def _top_level_hint(user_options: UserOptions) -> str:
    """What to write instead of a root package that is not a package."""
    dotted = [root for root in _root_packages(user_options) if "." in root]
    if not dotted:
        return "; root_package must name a package, but the configured root is a module"
    got = ", ".join(repr(root) for root in dotted)
    tops = dict.fromkeys(root.split(".")[0] for root in dotted)
    use = ", ".join(repr(top) for top in tops)
    return f"; root_package must be a top-level package (got {got}; use {use})"


def _unknown_module_reason(reason: str, derived_name: str) -> str:
    return (
        f"a contract names a module that is not in the import graph: {reason} "
        f"Check the layer patterns in {derived_name} (or the module names in "
        ".importlinter) against the modules archy discovers, which "
        "`archy graph . --format json` lists."
    )


def _root_packages(user_options: UserOptions) -> tuple[str, ...]:
    """The root package names the run was configured with, plural or singular."""
    options = user_options.session_options
    names = options.get("root_packages") or options.get("root_package") or ()
    return (names,) if isinstance(names, str) else tuple(str(n) for n in names)


def _unscanned_dirs(root_packages: Iterable[str]) -> tuple[str, ...]:
    """Dotted names of directories grimp skips inside each regular root package.

    Mirrors grimp's own rule (`adaptors/modulefinder.py`: "we won't include
    'orphans'"): once inside a regular package, a directory with no
    `__init__.py` is pruned together with everything below it. Reimplemented as
    a filesystem walk because comparing against archy's graph would flag
    tests, examples and `roots:` layouts that import-linter was never asked to
    cover, and standalone `archy contracts` never builds that graph.

    Only a directory whose subtree holds a `.py` file is reported, so a data or
    docs directory stays quiet. A root with no `__init__.py` is a namespace
    package and is left to import-linter. Must run while the project is on
    `sys.path`, since the root is located the way import-linter locates it.
    """
    found: list[str] = []
    for root in root_packages:
        top = _regular_package_dir(root)
        if top is not None:
            found.extend(_orphan_dirs(top, root))
    return tuple(found)


def _regular_package_dir(root: str) -> Path | None:
    """The directory of `root`'s `__init__.py`; None for anything but a regular package."""
    spec = find_spec(root)
    if spec is None or spec.origin is None:
        return None
    if not spec.submodule_search_locations:
        return None
    return Path(spec.origin).parent


def _orphan_dirs(directory: Path, dotted: str) -> list[str]:
    found: list[str] = []
    for child in sorted(p for p in directory.iterdir() if p.is_dir()):
        if child.name.startswith(".") or child.name == "__pycache__":
            continue
        name = f"{dotted}.{child.name}"
        if (child / "__init__.py").exists():
            found.extend(_orphan_dirs(child, name))
        elif any(child.rglob("*.py")):
            found.append(name)
    return found


def _expression_coverage(contract: object, graph: ImportGraph) -> tuple[tuple[str, ...], bool]:
    """`(expressions matching no module, whether the contract could not fail)`.

    A contract whose `source_modules` (or any other populated module-expression
    field) resolves to nothing holds no matter what the code does, and
    import-linter reports it as kept. That is #435: the verdict is
    indistinguishable from a contract that was evaluated and held.

    Fields are read off the contract class's declared `*Field` descriptors, so
    every contract type that names modules is covered without this function
    knowing any of them.

    `LayersContract.layers` is deliberately not reached: its names sit inside
    `Layer` objects rather than a flat expression collection, and it needs no
    coverage here because import-linter already validates it. A required layer
    whose module is absent aborts the run (`Missing layer in container 'x'`),
    which `_drive_import_linter` turns into a `ContractsConfigError`; an
    OPTIONAL layer, written `(name)`, is absent by design and flagging it would
    be wrong. `containers` is a flat expression field and is covered normally.
    """
    from importlinter.domain.imports import ModuleExpression

    unmatched: list[str] = []
    matched_nothing = False
    for name in _module_expression_fields(type(contract)):
        value = getattr(contract, name, None)
        expressions = [e for e in _as_iterable(value) if isinstance(e, ModuleExpression)]
        if not expressions:
            # An optional field the config never populated governs nothing and
            # claims nothing. A REQUIRED field that is empty (a derived rule
            # naming a layer with `modules: []`, #1223) is the opposite: the
            # contract has nothing to check, so it cannot fail.
            matched_nothing = matched_nothing or _is_required(type(contract), name)
            continue
        counts = _match_counts(graph, expressions)
        unmatched.extend(str(expression) for expression, count in counts if count == 0)
        if not any(count for _, count in counts):
            matched_nothing = True
    return tuple(dict.fromkeys(unmatched)), matched_nothing


def _is_required(contract_type: type, field_name: str) -> bool:
    """True when the contract class declares `field_name` as a required field."""
    return bool(getattr(getattr(contract_type, field_name, None), "required", False))


def _match_counts(
    graph: ImportGraph, expressions: list[ModuleExpression]
) -> list[tuple[ModuleExpression, int]]:
    """Each expression with its module count, leaving out any that cannot be resolved."""
    from importlinter.domain.helpers import module_expression_to_modules

    counts: list[tuple[ModuleExpression, int]] = []
    for expression in expressions:
        try:
            count = len(module_expression_to_modules(graph, expression))
        except Exception:  # not listed as unmatched; if all fail, the field matched nothing
            continue
        counts.append((expression, count))
    return counts


def _module_expression_fields(contract_type: type) -> tuple[str, ...]:
    """Names of the contract's fields that hold module expressions.

    Read from the class's `*Field` descriptors rather than a hardcoded list, so
    a new contract type in import-linter is covered the day it lands.
    """
    from importlinter.domain.fields import ModuleExpressionField

    names: list[str] = []
    for klass in contract_type.__mro__:
        for name, field in vars(klass).items():
            subfield = getattr(field, "subfield", None)
            if isinstance(field, ModuleExpressionField) or isinstance(
                subfield, ModuleExpressionField
            ):
                names.append(name)
    return tuple(dict.fromkeys(names))


def _as_iterable(value: object) -> tuple[object, ...]:
    if isinstance(value, (set, frozenset, list, tuple)):
        return tuple(value)
    return (value,) if value is not None else ()


def _archy_yaml_to_user_options(archy_yaml_path: Path, project_dir: Path) -> UserOptions:
    """Translate archy.yaml's `forbid` rules into import-linter UserOptions.

    Each `{from: A, to: B}` rule becomes one Forbidden contract whose
    source_modules are layer A's patterns and forbidden_modules are layer
    B's. Forbidden checks transitively, so the resulting contracts are a
    strictness upgrade over `archy check` (direct edges only).

    `project_dir` is the scanned tree, which need not be the directory holding
    the config (`--config`, or a config discovered above PATH).

    Root packages are inferred from the top-level dotted token of every
    layer pattern, deduplicated. Multi-root projects are handled via
    `root_packages = ...` rather than `root_package = ...`.
    """
    from importlinter.application.user_options import UserOptions

    config: LayerConfig = load_config(archy_yaml_path)
    _reject_floating_forbidden_layers(config)
    pattern_roots = {root for layer in config.layers for root in _pattern_roots(layer.patterns)}
    internal_roots, external_graph = _scanned_roots(project_dir, config)
    # An external root is one the SCANNED TREE does not contain, decided against
    # the tree and not guessed from the pattern's spelling (#527). import-linter
    # cannot take a package it cannot import as a root, which is what turned
    # `sqlalchemy.**` into "Could not find package 'sqlalchemy'".
    check_external_patterns(external_graph, config)
    external_roots = pattern_roots - internal_roots
    roots = sorted(pattern_roots & internal_roots)
    _reject_external_sources(config, external_roots)
    if not roots:
        raise LayerConfigError(
            f"could not infer root_package from {archy_yaml_path}: no layer patterns"
        )
    _reject_unscanned_copies(external_graph, roots, project_dir)

    # Always emit `root_packages` (list). import-linter normalizes singular
    # `root_package` -> list inside `read_user_options`, but we bypass that
    # path when building UserOptions directly, so `create_report` would
    # KeyError on the missing list. Plural-list works in both shapes.
    session_options: dict[str, object] = {"root_packages": roots}
    if _forbids_external_package(config, external_roots):
        # The STRING "True": import-linter compares the option against "True" /
        # "true", so a real bool is read as false and the contract then raises
        # "must have include_external_packages=True".
        session_options["include_external_packages"] = "True"

    return UserOptions(
        session_options=session_options, contracts_options=_forbidden_contracts(config)
    )


def _pattern_roots(patterns: Iterable[str]) -> Iterator[str]:
    """The root package of each pattern that has one; a floating pattern has none."""
    return (p.split(".", 1)[0] for p in patterns if not is_floating_pattern(p))


def _reject_floating_forbidden_layers(config: LayerConfig) -> None:
    forbidden_layers = {name for rule in config.forbid for name in (rule.from_layer, rule.to_layer)}
    for layer in config.layers:
        floating = [p for p in layer.patterns if is_floating_pattern(p)]
        if floating and layer.name in forbidden_layers:
            raise LayerConfigError(
                f"layer {layer.name!r} pattern {floating[0]!r} has no root package, so "
                "import-linter contracts cannot be derived from it. Use `archy check` "
                "(it enforces floating patterns), or write a `.importlinter` file."
            )


def _reject_external_sources(config: LayerConfig, external_roots: set[str]) -> None:
    for rule in config.forbid:
        source = next(layer for layer in config.layers if layer.name == rule.from_layer)
        named = sorted(set(_pattern_roots(source.patterns)) & external_roots)
        if named:
            raise LayerConfigError(
                f"layer {rule.from_layer!r} is the source of a forbid rule but names the "
                f"external package {named[0]!r}; import-linter reads imports made by the "
                "project's own modules, so an external package cannot be a source."
            )


def _forbids_external_package(config: LayerConfig, external_roots: set[str]) -> bool:
    return any(
        root in external_roots
        for rule in config.forbid
        for layer in config.layers
        if layer.name == rule.to_layer
        for root in _pattern_roots(layer.patterns)
    )


def _forbidden_contracts(config: LayerConfig) -> list[dict[str, object]]:
    layer_modules = {layer.name: list(layer.patterns) for layer in config.layers}
    return [
        {
            # No "id": 2.17 rejects a repeated one, or one holding ":", which a
            # repeated rule or a layer name can produce, and archy never reads it.
            "name": f"{rule.from_layer} layer must not reach {rule.to_layer} layer",
            "type": "forbidden",
            "source_modules": _to_import_linter_expressions(layer_modules.get(rule.from_layer, ())),
            "forbidden_modules": _to_import_linter_expressions(
                layer_modules.get(rule.to_layer, ())
            ),
        }
        for rule in config.forbid
    ]


def _scanned_roots(project_dir: Path, config: LayerConfig) -> tuple[set[str], nx.DiGraph]:
    """Top-level packages of the scanned tree's own modules, and the graph read.

    Scoped by the config's `exclude:` and `roots:` exactly as `archy check` scopes
    its scan, and without the module-count guard: import-linter walks the tree
    itself, so the guard would only refuse a contracts run it does not protect.
    """
    graph = build_graph(
        project_dir,
        ignored_dirs=DEFAULT_IGNORED_DIRS | frozenset(config.exclude),
        extra_roots=config.roots,
    )
    return {n.split(".", 1)[0] for n, d in graph.nodes(data=True) if not d.get("external")}, graph


def _reject_unscanned_copies(graph: nx.DiGraph, roots: list[str], project_dir: Path) -> None:
    """Refuse when import-linter would analyse a different copy of a root package.

    It locates each root by import, not by path: an install, another checkout or
    an already-imported package can win over the tree archy scanned (the usual
    case when PATH is the package itself, so its parent is not on `sys.path`).
    A "kept" verdict would then describe code nobody checked (#1222).

    `find_spec` under the same `sys.path` is how grimp resolves a root, so this
    sees what it will see, `sys.modules` included. A root it cannot resolve at
    all is left to import-linter, which says so.
    """
    with _ProjectOnSysPath(project_dir):
        for root in roots:
            scanned = _scanned_dirs(graph, root)
            for location in import_locations(root):
                if not any(_same_file(location, directory) for directory in scanned):
                    raise LayerConfigError(other_copy_message(root, location, project_dir))


def _scanned_dirs(graph: nx.DiGraph, root: str) -> set[Path]:
    """The directories the scan read as top-level package `root`."""
    found: set[Path] = set()
    for name, data in graph.nodes(data=True):
        parts = name.split(".")
        if data.get("external") or parts[0] != root:
            continue
        path = Path(data["path"])
        # `pkg/a/__init__.py` is two parts and `pkg/a/m.py` three; both are
        # under `pkg`, one and two parents up from the file.
        up = len(parts) - (1 if data["is_package"] else 2)
        found.add(path.parents[up] if up >= 0 else path)
    return found


def _same_file(location: str, scanned: Path) -> bool:
    """`os.path.samefile`, so a symlink or a case-folding filesystem still matches."""
    try:
        return os.path.samefile(location, scanned)
    except OSError:
        return False


def _to_import_linter_expressions(patterns: Iterable[str]) -> list[str]:
    """Translate archy layer patterns into import-linter module expressions.

    The two dialects disagree on one thing, and it is the one archy tells
    people to write. archy's `pkg.**` means "pkg AND every descendant"
    (`layers._translate_pattern` collapses the dot so the bare parent
    matches); import-linter's `pkg.**` means the descendants ONLY. So
    `shipping.store.**` on a leaf module resolved to the empty set, the
    Forbidden contract had no source modules, and a project with a real
    forbidden transitive path reported a clean pass at exit 0 (#435).

    Dropping the trailing `.**` restores archy's meaning exactly, because
    import-linter's `as_packages` (on by default) already reads a named
    package as itself plus its descendants. Emitting the wildcard as well
    would add nothing and would report `pkg.**` as matching no module every
    time `pkg` is a leaf, which is noise archy itself generated.

    Nothing else is rewritten. A bare `pkg` keeps whatever `as_packages`
    gives it, which is how every existing config already behaves.
    """
    expressions: list[str] = []
    for pattern in patterns:
        expressions.append(pattern[: -len(".**")] if pattern.endswith(".**") else pattern)
    return list(dict.fromkeys(expressions))


class _ProjectOnSysPath:
    """Context manager that prepends `project_dir` and `project_dir/src` to
    sys.path so import-linter's importlib lookup resolves the project
    correctly when the user hasn't installed the package."""

    def __init__(self, project_dir: Path) -> None:
        self._project_dir = project_dir
        self._added: list[str] = []

    def __enter__(self) -> None:
        for candidate in (self._project_dir, self._project_dir / "src"):
            entry = str(candidate)
            if candidate.is_dir() and entry not in sys.path:
                sys.path.insert(0, entry)
                self._added.append(entry)

    def __exit__(self, *exc: object) -> None:
        for entry in self._added:
            with contextlib.suppress(ValueError):
                sys.path.remove(entry)
        self._added.clear()
