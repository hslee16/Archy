"""`_package_reexports`: which `from` imports in a package count (#889).

A package's `__init__` re-exports only from inside itself, and only from a
module the project has. Each case below is one import, so the expected map
is read straight off it.
"""

from __future__ import annotations

from archy.conventions_collect import _ModuleFacts, _package_reexports

KNOWN = frozenset({"pkg", "pkg.impl", "other", "other.impl", "pkgx.impl"})


def _package(*imports: tuple[str, tuple[tuple[str, str], ...]]) -> _ModuleFacts:
    facts = _ModuleFacts("pkg")
    facts.is_package = True
    facts.import_froms = [(base, names, False) for base, names in imports]
    return facts


def test_a_known_submodule_is_re_exported_under_its_local_name():
    """`from pkg.impl import Thing as Alias` maps Alias to (pkg.impl, Thing)."""
    facts = _package(("pkg.impl", (("Thing", "Alias"),)))
    assert _package_reexports("pkg", facts, KNOWN) == {"Alias": ("pkg.impl", "Thing")}


def test_an_import_from_the_package_itself_is_not_a_re_export():
    """`from pkg import thing` inside `pkg`: `pkg` is known, but it is itself."""
    facts = _package(("pkg", (("thing", "thing"),)))
    assert "pkg" in KNOWN
    assert _package_reexports("pkg", facts, KNOWN) == {}


def test_a_submodule_the_project_does_not_have_is_not_a_re_export():
    """`from pkg.missing import x`: under the package, but not in `known`."""
    facts = _package(("pkg.missing", (("x", "x"),)))
    assert "pkg.missing" not in KNOWN
    assert _package_reexports("pkg", facts, KNOWN) == {}


def test_a_module_outside_the_package_is_not_a_re_export():
    """`from other.impl import Thing`: known, but outside `pkg`."""
    facts = _package(("other.impl", (("Thing", "Thing"),)))
    assert _package_reexports("pkg", facts, KNOWN) == {}


def test_a_package_sharing_the_name_prefix_is_outside_it():
    """`from pkgx.impl import Thing`: `pkgx` starts with `pkg` but is not under it."""
    facts = _package(("pkgx.impl", (("Thing", "Thing"),)))
    assert "pkgx.impl" in KNOWN
    assert _package_reexports("pkg", facts, KNOWN) == {}
