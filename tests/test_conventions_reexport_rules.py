"""Which `from` imports in a package's `__init__` count as re-exports (#889).

A package re-exports only from modules the project has. `conventions --module`
reads the graph's own builder, so each case asserts the lookup it returns.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions_collect import _reexport_maps
from archy.graph_models import Module

KNOWN = frozenset({"pkg", "pkg.impl", "other", "other.impl", "pkgx.impl"})


def _lookup(tmp_path: Path, init: str) -> dict[str, str]:
    path = tmp_path / "__init__.py"
    path.write_text(init)
    module = Module(qualname="pkg", path=path, is_package=True)
    return _reexport_maps([module], KNOWN).get("pkg", {})


def test_a_known_submodule_is_re_exported_under_its_local_name(tmp_path: Path):
    """`from pkg.impl import Thing as Alias` routes Alias to pkg.impl."""
    assert _lookup(tmp_path, "from pkg.impl import Thing as Alias\n") == {"Alias": "pkg.impl"}


def test_an_import_from_the_package_itself_stays_on_it(tmp_path: Path):
    """`from pkg import thing` inside `pkg` names nothing below it."""
    assert _lookup(tmp_path, "from pkg import thing\n") == {"thing": "pkg"}


@pytest.mark.parametrize(
    "init",
    [
        # under the package, but not a module the project has
        "from pkg.missing import x\n",
        # known, but outside `pkg`
        "from other.impl import Thing\n",
        # `pkgx` starts with `pkg` but is not under it
        "from pkgx.impl import Thing\n",
    ],
)
def test_an_import_from_elsewhere_is_not_a_re_export(tmp_path: Path, init: str):
    assert _lookup(tmp_path, init) == {}
