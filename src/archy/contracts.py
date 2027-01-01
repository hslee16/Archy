"""Wrap import-linter's contract checks behind a stable archy interface.

archy.yaml ships direct-edge layer rules; import-linter ships transitive
contracts (Layers, Forbidden, Independence, Protected, AcyclicSiblings, and
from 2.17 PrivateModules).
This module surfaces import-linter results as frozen pydantic models, ready
for `archy contracts` (CLI) or `archy_check(contracts=True)` (MCP, which
nests the result under `CheckPayload.contracts`) to consume.

Config resolution order:
  1. Explicit `config_filename` argument (any file import-linter reads).
  2. A `[importlinter]` section in `setup.cfg`, else `.importlinter`, else
     `[tool.importlinter]` in `pyproject.toml`, else `importlinter.toml` (read by
     import-linter 2.18 and later), in the project root (#1227, #1584, #1792): the
     canonical contracts config.
     Supports every import-linter contract type and `ignored_imports` whitelists
     (`ignore_imports` before import-linter 2.18) for legitimate transitive edges.
     Recommended for any project that needs
     more than a clean direct-edge rule.
  3. `archy.yaml`, translated to a list of Forbidden contracts (one per
     `forbid` rule): the file the caller already checked against
     (`archy_config`), else the one in the project root. Best-effort fallback so a project
     with only an archy.yaml can run `archy contracts` without extra
     config; emits a UserWarning because this path cannot express
     `ignored_imports` (transitive false-positives are unavoidable).

import-linter is an optional dependency. Without it installed, the public
functions raise `ContractsNotAvailable` with an actionable message. The
wrap depends on non-public entry points (`_register_contract_types`, or
`_register_built_in_contract_types` from 2.17) and on the `UserOptions`
shape; `pyproject.toml` caps the range at the newest tested minor, and
`tests/test_contracts.py` exercises the surface end-to-end so a pin override
breaks loudly.

archy:owns        ContractsConfigError, ContractsNotAvailable, ContractsResult,
                  ContractsSourceError, run_contracts
archy:mirrored-by ContractsConfigError -> archy.cli_check, archy.mcp_runs_contracts,
                  ContractsNotAvailable -> archy.cli_check, archy.mcp_runs_contracts,
                  run_contracts -> archy.cli_check, archy.mcp_runs_contracts
"""

from __future__ import annotations

import configparser
import contextlib
import os
import re
import warnings
from collections.abc import Callable, Collection, Generator, Iterable, Iterator
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING

import networkx as nx
import tomli
from pydantic import BaseModel, ConfigDict, InstanceOf, computed_field

from archy.contracts_copies import foreign_location, import_locations, other_copy_message
from archy.contracts_coverage import expression_coverage
from archy.contracts_imports import ProjectImports
from archy.contracts_literal import (
    Hops,
    ScannedTree,
    absent_edges,
    scanned_tree,
    type_only_imports,
    with_literal_imports,
)
from archy.contracts_models import ContractCheck
from archy.contracts_options import read_checked_options
from archy.contracts_sources import reject_submodule_root, unread_source
from archy.contracts_spellings import annotated, forbidden_contracts, holds_by_absence
from archy.contracts_unscanned import unscanned_dirs
from archy.entrypoints import repo_root
from archy.graph import build_graph
from archy.graph_models import LayerConfigError
from archy.layer_spec import is_floating_pattern
from archy.layers_check import check_external_patterns
from archy.layers_config import MAX_CONFIG_BYTES, load_config, refuse_unsafe_config
from archy.layers_models import LayerConfig
from archy.layers_open import with_open_layers
from archy.source_files import refusal, require_enterable

if TYPE_CHECKING:
    from importlinter.application.ports.reporting import Report
    from importlinter.application.user_options import UserOptions

# The index of contract types in import-linter's docs, named in the no-config error
# and the archy.yaml fallback warning (#1900).
_CONTRACT_TYPES_URL = "https://import-linter.readthedocs.io/en/stable/contract_types/"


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
        if any(c.unchecked for c in self.contracts):
            return False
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
            return next((c.unchecked for c in self.contracts if c.unchecked), None)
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
    """Raised when a contract or its inputs could not be checked."""


class ContractsSourceError(ContractsConfigError):
    """The scanner could not read the modules a contract covers."""


@contextlib.contextmanager
def _scanning_sources() -> Generator[None]:
    """Both module discovery and the report call grimp's native scanner."""
    try:
        yield
    except BaseException as exc:
        # PyO3's panic type is not importable. Let interrupts and all other
        # unexpected failures through, including ordinary Python exceptions.
        kind = type(exc)
        native_panic = (kind.__module__, kind.__name__) == ("pyo3_runtime", "PanicException")
        if not isinstance(exc, OSError) and not native_panic:
            raise
        reason = " ".join(str(exc).splitlines()) or kind.__name__
        raise ContractsSourceError(f"could not scan contract sources: {reason}") from exc


def run_contracts(
    project_dir: Path,
    config_filename: str | Path | None = None,
    *,
    archy_config: Path | None = None,
    graph: InstanceOf[nx.DiGraph] | None = None,
) -> ContractsResult:
    """Run import-linter against `project_dir` and return a structured result.

    `project_dir` must contain (or be the parent of) an importable copy of
    the package(s) named in the config; import-linter's graph builder uses
    runtime `import` resolution.

    Config resolution: `config_filename` (if given) wins; otherwise prefers
    import-linter's own config in `project_dir` (a `[importlinter]` section of
    `setup.cfg`, then `.importlinter`, then `[tool.importlinter]` in
    `pyproject.toml`, then `importlinter.toml`, #1227, #1584, #1792);
    otherwise falls back to translating
    `archy_config` (else `project_dir/archy.yaml`) into Forbidden contracts.
    A caller that ran a layer check passes the config it used, so the
    transitive verdict is about the same rules (#1222). It can also pass its
    full graph (including external nodes) to avoid scanning the same tree again.
    Raises `ContractsConfigError` if no config is present.
    """
    _require_import_linter()
    project_dir = project_dir.resolve()
    require_enterable(project_dir)

    if config_filename is not None:
        return _run_config_file(project_dir, _checked_config_path(config_filename), graph)
    discovered = _discovered_config(project_dir)
    if discovered is not None:
        return _run_config_file(project_dir, discovered, graph)

    archy_yaml_path = (
        archy_config.resolve() if archy_config is not None else project_dir / "archy.yaml"
    )
    if not archy_yaml_path.exists():
        raise ContractsConfigError(
            f"no contracts config found in {project_dir}: expected `setup.cfg` "
            "(`[importlinter]`), `.importlinter`, "
            "`pyproject.toml` (`[tool.importlinter]`), `importlinter.toml` "
            "(canonical, supports every import-linter contract type and ignored_imports "
            "whitelists) "
            "or `archy.yaml` (best-effort fallback that translates `forbid:` rules to "
            "transitive Forbidden contracts). See "
            f"{_CONTRACT_TYPES_URL}"
        )
    # A config the caller named may be anywhere; one found here may not.
    if archy_config is None:
        refuse_unsafe_config(archy_yaml_path)
    notes: dict[str, tuple[str, ...]] = {}
    user_options = _derive_user_options(archy_yaml_path, project_dir, notes, graph)
    warnings.warn(
        "deriving transitive contracts from archy.yaml `forbid:` is a best-effort "
        "fallback and cannot express ignored_imports / whitelisted edges. For any "
        "project that needs to allow legitimate transitive paths, add a "
        ".importlinter file (the canonical contracts config). See "
        f"{_CONTRACT_TYPES_URL}",
        UserWarning,
        stacklevel=2,
    )
    result = _drive_import_linter(
        tree=scanned_tree(project_dir, archy_yaml_path, graph, build_graph),
        user_options=user_options,
        derived_from=str(archy_yaml_path),
    )
    config = _config_after_run(archy_yaml_path, project_dir)
    rules = () if config is None else config.forbid
    checks = annotated(result.contracts, notes, rules)
    checks = holds_by_absence(checks, config, user_options.contracts_options)
    return result.model_copy(update={"contracts": checks})


def _config_after_run(archy_yaml_path: Path, project_dir: Path) -> LayerConfig | None:
    """`archy.yaml`, read again for reasons and layers once the run is over. A
    file that changed under the run costs those and not the verdict."""
    try:
        return load_config(archy_yaml_path, scan_root=project_dir)
    except (LayerConfigError, OSError):
        return None


def _discovered_config(project_dir: Path) -> Path | None:
    """The first file in `project_dir` that carries import-linter contracts.

    `lint-imports` reads `setup.cfg`, `.importlinter`, `pyproject.toml` and, from
    import-linter 2.18, `importlinter.toml`, in that order. A `setup.cfg` or
    `pyproject.toml` only counts when it holds the import-linter section, since most
    projects have those files for other tools (#1227), and an `importlinter.toml`
    when it holds that section or names a root package at its top level (#1792).
    """
    setup_cfg = project_dir / "setup.cfg"
    if _is_config_file(setup_cfg, project_dir) and _cfg_has_section(setup_cfg):
        return setup_cfg
    candidate = project_dir / ".importlinter"
    if _is_config_file(candidate, project_dir):
        return candidate
    return _discovered_toml(project_dir)


def _discovered_toml(project_dir: Path) -> Path | None:
    """`pyproject.toml`, else `importlinter.toml`. A `pyproject.toml` whose
    `tool.importlinter` holds nothing is passed over for an `importlinter.toml`,
    as `lint-imports` does, and is the answer only when there is no such file:
    import-linter then says it could read no configuration."""
    pyproject = project_dir / "pyproject.toml"
    section = _is_config_file(pyproject, project_dir) and _toml_section(pyproject)
    if section:
        return pyproject
    own = project_dir / "importlinter.toml"
    if _is_config_file(own, project_dir) and _own_toml_is_config(own):
        _require_reader_of(own)
        return own
    return pyproject if section is not False else None


def _own_toml_is_config(own: Path) -> bool:
    """Whether `importlinter.toml` is import-linter's: it holds `[tool.importlinter]`
    or names a root package at its top level, which is how import-linter tells.

    One that does not parse is refused. The name says whose it is, and passing over
    it would check `archy.yaml` instead.
    """
    try:
        data = tomli.loads(own.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ContractsConfigError(f"contracts not run: {own} is not valid TOML: {exc}") from exc
    return _names_importlinter(data) or bool({"root_package", "root_packages"} & data.keys())


def _require_reader_of(own: Path) -> None:
    """Refuse an `importlinter.toml` the installed import-linter would not find.

    Falling through to `archy.yaml` would check other rules and say nothing.
    """
    from importlinter.adapters.user_options import TomlFileUserOptionReader

    if own.name not in TomlFileUserOptionReader.potential_config_filenames:
        raise ContractsConfigError(
            f"contracts not run: {own} holds import-linter contracts, but import-linter "
            f"{metadata.version('import-linter')} does not read that file. "
            "Upgrade import-linter to 2.18 or later (it needs Python 3.11), or move "
            "the contracts to .importlinter or pyproject.toml."
        )


def _is_config_file(path: Path, project_dir: Path) -> bool:
    """Whether `path` is there to read; refused when archy will not read it.

    It is found, not named by the caller, and a parse error quotes its lines.
    """
    if not path.is_file():
        return False
    reason = refusal(path, inside=repo_root(project_dir) or project_dir, limit=MAX_CONFIG_BYTES)
    if reason is not None:
        raise ContractsConfigError(f"contracts not run: {path}: {reason}")
    return True


def _cfg_has_section(path: Path) -> bool:
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return False
    return "importlinter" in parser.sections()


def _toml_section(path: Path) -> object:
    """What `tool.importlinter` holds in a TOML file; False when the file has no
    such key. A table with contracts is truthy, and an empty one is not."""
    try:
        data = tomli.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return False
    tool = data.get("tool")
    if not isinstance(tool, dict) or "importlinter" not in tool:
        return False
    held = tool["importlinter"]
    return held if isinstance(held, dict) else None


def _names_importlinter(data: dict[str, object]) -> bool:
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


def _run_config_file(
    project_dir: Path, config_path: Path, graph: nx.DiGraph | None
) -> ContractsResult:
    tree = scanned_tree(project_dir, project_dir / "archy.yaml", graph, build_graph)
    return _drive_import_linter(tree=tree, config_path=config_path)


def _reject_other_copies(project_dir: Path, user_options: UserOptions) -> None:
    """The derived run's other-copy refusal, for a config read from a file (#1278).

    Submodule roots and sources that would never finish reading are refused here too.

    A root `project_dir` does not hold is left alone: a config may name a package
    that is not there at all.
    """
    for root in _root_packages(user_options):
        reject_submodule_root(root)
        location = foreign_location(root, project_dir)
        if location is not None:
            raise ContractsConfigError(other_copy_message(root, location, project_dir))
    _reject_unread_sources(project_dir, _root_packages(user_options))


def _reject_unread_sources(project_dir: Path, roots: Iterable[str]) -> None:
    """Refuse a run over a source archy will not have grimp open (`unread_source`)."""
    message = unread_source(project_dir, roots)
    if message is not None:
        raise ContractsConfigError(message)


def _derive_user_options(
    archy_yaml_path: Path,
    project_dir: Path,
    notes: dict[str, tuple[str, ...]],
    graph: nx.DiGraph | None,
) -> UserOptions:
    try:
        return _archy_yaml_to_user_options(archy_yaml_path, project_dir, notes, graph=graph)
    except LayerConfigError as exc:
        raise ContractsConfigError(
            f"could not derive contracts from {archy_yaml_path}: {exc}"
        ) from exc


@contextlib.contextmanager
def _silenced_consoles() -> Generator[None]:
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
    tree: ScannedTree,
    config_path: Path | None = None,
    user_options: UserOptions | None = None,
    derived_from: str | None = None,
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

    # The imports above stay outside: inside, the project could shadow what they load.
    vet_dir, hops = tree
    with ProjectImports(vet_dir) as imports:
        configuration.configure()
        prior_cwd = Path.cwd()
        try:
            if user_options is None:
                assert config_path is not None
                # import-linter's INI reader resolves config_filename relative to
                # cwd; chdir into the config's directory for the duration of
                # read+report, then restore.
                os.chdir(config_path.parent)
                user_options = read_checked_options(config_path)
            _register_contract_types(user_options)
            imports.serve(_root_packages(user_options))
            # A config read from a file names its own roots; derived ones were vetted
            # while they were derived.
            if config_path is not None:
                _reject_other_copies(vet_dir, user_options)
            with _scanning_sources(), _silenced_consoles():
                report = create_report(user_options, cache_dir=None)
        except (
            configparser.Error,
            FileNotFoundError,
            MissingImport,
            NoSuchContractType,
            GrimpException,
            InvalidUserOptions,  # from 2.17, e.g. two contracts sharing an id
            ValueError,  # `read_checked_options`, and TOMLDecodeError from either TOML parser
        ) as exc:
            _withhold_outside_source(exc, vet_dir)
            message = _refusal_message(exc, config_path, user_options, derived_from)
            raise ContractsConfigError(message) from exc
        finally:
            os.chdir(prior_cwd)

        source = str(config_path) if config_path is not None else derived_from
        _reject_unreadable_contracts(report, source)
        contracts = _contract_checks(report, hops, _root_packages(user_options))
        return ContractsResult(
            source=str(config_path) if config_path is not None else derived_from,
            derived_from_archy_yaml=config_path is None and derived_from is not None,
            unscanned_dirs=unscanned_dirs(_root_packages(user_options)),
            kept=sum(c.kept for c in contracts),
            broken=sum(not c.kept for c in contracts),
            module_count=int(report.module_count),
            import_count=int(report.import_count),
            contracts=contracts,
        )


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


def _contract_checks(
    report: Report, hops: Callable[[], Hops], roots: tuple[str, ...]
) -> tuple[ContractCheck, ...]:
    contracts: list[ContractCheck] = []
    checks = tuple(report.get_contracts_and_checks())
    # Read only when a contract is kept: nothing else can change.
    found = hops() if any(check.kept for _, check in checks) else Hops()
    missing = absent_edges(report.graph, found.pairs, roots)
    for contract, check in checks:
        unmatched, matched_nothing = expression_coverage(contract, report.graph)
        check = with_literal_imports(contract, check, report.graph, missing)
        unchecked = found.unread if check.kept else ""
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
                warnings=(*check.warnings, *filter(None, [unchecked])),
                unchecked=unchecked,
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
        use_cases._register_built_in_contract_types()  # ty: ignore[missing-attribute]


def _withhold_outside_source(exc: Exception, project_dir: Path) -> None:
    """Drop the quoted line from a syntax error in a file outside the project.

    A link can point at any file, and a file that is not Python fails to parse.
    """
    from grimp.exceptions import SourceSyntaxError

    if isinstance(exc, SourceSyntaxError) and not (
        Path(exc.filename).resolve().is_relative_to(project_dir)
    ):
        exc.text = None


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


def _archy_yaml_to_user_options(
    archy_yaml_path: Path,
    project_dir: Path,
    notes: dict[str, tuple[str, ...]] | None = None,
    *,
    graph: nx.DiGraph | None = None,
) -> UserOptions:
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

    config: LayerConfig = load_config(archy_yaml_path, scan_root=project_dir)
    _reject_floating_forbidden_layers(config)
    internal_roots, external_graph = _scanned_roots(project_dir, config, graph)
    config = with_open_layers(config, external_graph)
    pattern_roots = {root for layer in config.layers for root in _pattern_roots(layer.patterns)}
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

    contracts = forbidden_contracts(
        config, _engine_modules(roots, project_dir), {} if notes is None else notes
    )
    if config.forbid_exclude_type_checking_imports:
        _ignore_type_only(contracts, external_graph, roots, project_dir)
    return UserOptions(session_options=session_options, contracts_options=contracts)


def _ignore_type_only(
    contracts: list[dict[str, object]], graph: nx.DiGraph, roots: list[str], project_dir: Path
) -> None:
    """Have each derived contract skip the type-only imports `forbid` skips."""
    with ProjectImports(project_dir) as imports:
        imports.serve(roots)
        ignored = type_only_imports(graph, roots)
    for contract in contracts:
        contract["ignore_imports"] = ignored
        # The engine may not have an edge archy has, which is nothing to report.
        contract["unmatched_ignore_imports_alerting"] = "none"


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
    by_name = {layer.name: layer for layer in config.layers}
    # Keep rule order so the first invalid source still owns the diagnostic.
    for name in dict.fromkeys(rule.from_layer for rule in config.forbid):
        source = by_name[name]
        named = sorted(set(_pattern_roots(source.patterns)) & external_roots)
        if named:
            raise LayerConfigError(
                f"layer {name!r} is the source of a forbid rule but names the "
                f"external package {named[0]!r}; import-linter reads imports made by the "
                "project's own modules, so an external package cannot be a source."
            )


def _forbids_external_package(config: LayerConfig, external_roots: set[str]) -> bool:
    targets = {rule.to_layer for rule in config.forbid}
    return any(
        root in external_roots
        for layer in config.layers
        if layer.name in targets
        for root in _pattern_roots(layer.patterns)
    )


def _scanned_roots(
    project_dir: Path, config: LayerConfig, graph: nx.DiGraph | None
) -> tuple[set[str], nx.DiGraph]:
    """Top-level packages of the scanned tree's own modules, and the graph read.

    Scoped by the config's `exclude:` and `roots:` exactly as `archy check` scopes
    its scan, and without the module-count guard: import-linter walks the tree
    itself, so the guard would only refuse a contracts run it does not protect.
    """
    if graph is None:
        graph = build_graph(
            project_dir,
            ignored_dirs=config.ignored_dirs(),
            extra_roots=config.roots,
        )
    return {n.split(".", 1)[0] for n, d in graph.nodes(data=True) if not d.get("external")}, graph


def _reject_unscanned_copies(graph: nx.DiGraph, roots: list[str], project_dir: Path) -> None:
    """Refuse when import-linter would analyse a different copy of a root package.

    It locates each root by import, not by path: an install, another checkout or
    an already-imported package can win over the tree archy scanned (the usual
    case when PATH is the package itself, so its parent is not on `sys.path`).
    A "kept" verdict would then describe code nobody checked (#1222).

    `find_spec` under the same `ProjectImports` is how grimp resolves a root, so this
    sees what it will see, `sys.modules` included. A root it cannot resolve at
    all is left to import-linter, which says so.
    """
    with ProjectImports(project_dir) as imports:
        imports.serve(roots)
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
    """`Path.samefile`, so a symlink or a case-folding filesystem still matches."""
    try:
        return Path(location).samefile(scanned)
    except OSError:
        return False


def _engine_modules(roots: list[str], project_dir: Path) -> Collection[str]:
    """The modules import-linter will check.

    Leave invalid package names and syntax to the report. A failed source
    read cannot give a verdict, so refuse before the second scan. A source
    archy refuses to read raises `ContractsConfigError` here.
    """
    import grimp
    from grimp.exceptions import GrimpException

    with ProjectImports(project_dir) as imports:
        imports.serve(roots)
        # This is the first place grimp opens the sources.
        _reject_unread_sources(project_dir, roots)
        try:
            with _scanning_sources():
                return grimp.build_graph(*roots, cache_dir=None).modules
        except (GrimpException, SyntaxError, ValueError):
            return ()
