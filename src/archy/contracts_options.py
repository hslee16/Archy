"""Read an import-linter config and refuse a shape import-linter would crash on (#1759).

import-linter does not check these and raises a bare `KeyError`, `TypeError` or
similar. They are checked here, before the report is built, because the same
exceptions out of `create_report` can be a bug and must not read as a config error.
Uses the non-public `_parse_contract_type_string`.

archy:owns        read_checked_options
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from importlinter.application.user_options import UserOptions

# Read from the environment only: a setting the analysed project could write would
# let that project opt itself in.
ALLOW_CUSTOM_TYPES_ENV = "ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES"


def read_checked_options(config_path: Path) -> UserOptions:
    """Read the config from the current directory; a wrong shape is a `ValueError`."""
    user_options = _read(config_path)
    _check_roots(user_options.session_options["root_packages"])
    for number, contract in enumerate(user_options.contracts_options, start=1):
        _check_contract(contract, _label(contract, number))
    _check_contract_types(user_options.session_options.get("contract_types") or [])
    return user_options


def _read(config_path: Path) -> UserOptions:
    from importlinter.application.use_cases import read_user_options

    try:
        return read_user_options(config_filename=config_path.name)
    except KeyError as exc:
        raise ValueError("set `root_package` or `root_packages`") from exc
    except (AttributeError, TypeError) as exc:
        raise ValueError(
            "`tool.importlinter` must be a table and its contracts an array of tables "
            "(`[[tool.importlinter.contracts]]`)"
        ) from exc


def _check_roots(roots: object) -> None:
    # A string passes: import-linter reads its letters as names and refuses the first one itself.
    names = list(roots) if isinstance(roots, (list, str)) else []
    if not names or any(not isinstance(name, str) for name in names):
        raise ValueError("`root_package` must be one name, `root_packages` a list of names")


def _label(contract: dict[str, object], number: int) -> object:
    return contract.get("name") or contract.get("id") or number


def _check_contract(contract: dict[str, object], label: object) -> None:
    if "name" not in contract:
        raise ValueError(f"contract {label!r} has no `name`")
    if not isinstance(contract.get("type"), str):
        raise ValueError(f"contract {label!r} needs a `type`, written as one string")
    _check_id(contract.get("id", ""), label)


def _check_id(contract_id: object, label: object) -> None:
    """From 2.17 a non-string `id` is a `TypeError`; before that it runs, so it is left alone."""
    from importlinter.application import use_cases

    before_2_17 = hasattr(use_cases, "_register_contract_types")
    if not before_2_17 and not isinstance(contract_id, str):
        raise ValueError(f"the `id` of contract {label!r} must be a string")


def _refuse_unless_allowed(entries: list[str]) -> None:
    """Custom contract types are the project's own code, so they need an opt-in."""
    if entries and os.environ.get(ALLOW_CUSTOM_TYPES_ENV) != "1":
        raise ValueError(
            "`contract_types` names Python classes that import-linter would import and run, "
            "so archy refuses it by default. If you trust this project's code, set "
            f"{ALLOW_CUSTOM_TYPES_ENV}=1 in the environment that runs archy"
        )


def _check_contract_types(entries: list[str]) -> None:
    if not isinstance(entries, list):
        raise ValueError(
            "`contract_types` must be a list of `name: module.Class` entries "
            "(in an INI file, each on its own line below the key)"
        )
    _refuse_unless_allowed(entries)
    for entry in entries:
        _check_contract_type(entry)


def _check_contract_type(entry: str) -> None:
    """Load a custom contract type once, so a bad entry is refused by name."""
    from importlinter.application import use_cases

    try:
        use_cases._parse_contract_type_string(entry)
    except (AssertionError, AttributeError, ImportError, TypeError, ValueError) as exc:
        reason = f": {exc}" if str(exc) else ""
        raise ValueError(
            f"`contract_types` entry {entry!r} is not a loadable `name: module.Class`{reason}"
        ) from exc
