"""A broken contract's text output names the chain that broke it, for every contract type (#1221).

import-linter gives each contract type its own metadata shape, so the text renderer has to
read each one, and a shape it does not know must still leave a reason under the verdict.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_check import _contract_lines
from archy.contracts import ContractCheck
from tests.cli_helpers import _make_pkg, _write_transitive_violation_project


def _write_contract_project(tmp_path: Path, contract: str, modules: dict[str, str]) -> Path:
    """`pkg` with one module per `modules` entry (`x/y` nests) and one `.importlinter` contract."""
    pkg = _make_pkg(tmp_path)
    for name, source in modules.items():
        module = pkg / f"{name}.py"
        module.parent.mkdir(exist_ok=True)
        module.write_text(source, encoding="utf-8")
    (tmp_path / ".importlinter").write_text(
        f"[importlinter]\nroot_package = pkg\n[importlinter:contract:one]\n{contract}",
        encoding="utf-8",
    )
    return tmp_path


def _contracts_text(root: Path) -> str:
    result = CliRunner().invoke(main, ["contracts", str(root)])
    # A crash also exits 1, so the exit code alone cannot tell a broken contract from one.
    assert result.exception is None or isinstance(result.exception, SystemExit), repr(
        result.exception
    )
    assert result.exit_code == 1, result.output
    assert "0 kept, 1 broken" in result.output, result.output
    return result.output


def _lines_under(lines: list[str], header: str) -> list[str]:
    assert header in lines, lines
    return lines[lines.index(header) + 1 :]


def _blocks_under(lines: list[str], header: str) -> list[tuple[str, ...]]:
    """Each edge line under `header` with its via lines, in a canonical order.

    import-linter orders broken pairs and routes by the hash seed, so only the set is stable.
    """
    blocks: list[list[str]] = []
    for line in _lines_under(lines, header):
        if line.startswith("      via ") and blocks:
            blocks[-1].append(line)
        else:
            blocks.append([line])
    return sorted((block[0], *sorted(block[1:])) for block in blocks)


def test_broken_forbidden_contract_prints_its_chain(tmp_path: Path) -> None:
    """Pins the existing forbidden lines exactly, so reading other shapes leaves them alone."""
    root = _write_transitive_violation_project(tmp_path, store_pattern="top.store.**")

    lines = _contracts_text(root).splitlines()

    assert _lines_under(lines, "X  store layer must not reach api layer  [ForbiddenContract]") == [
        "    top.store -> top.api",
        "      via top.store -> top.service -> top.api",
    ]


def test_broken_forbidden_contract_prints_every_group_and_path(tmp_path: Path) -> None:
    """Source groups with two paths, one path, and one direct import from a submodule, which
    forbidden has always left to the edge line alone."""
    root = _write_contract_project(
        tmp_path,
        "name = no z\ntype = forbidden\nsource_modules =\n    pkg.a\n    pkg.b\n    pkg.c\n"
        "forbidden_modules =\n    pkg.z\n",
        {
            "a": "import pkg.m\nimport pkg.n\n",
            "b": "import pkg.m\n",
            "c/__init__": "",
            "c/x": "import pkg.z\n",
            "m": "import pkg.z\n",
            "n": "import pkg.z\n",
            "z": "",
        },
    )

    lines = _contracts_text(root).splitlines()

    assert _lines_under(lines, "X  no z  [ForbiddenContract]") == [
        "    pkg.a -> pkg.z",
        "      via pkg.a -> pkg.m -> pkg.z",
        "      via pkg.a -> pkg.n -> pkg.z",
        "    pkg.b -> pkg.z",
        "      via pkg.b -> pkg.m -> pkg.z",
        "    pkg.c -> pkg.z",
    ]


def test_broken_independence_contract_prints_its_chains(tmp_path: Path) -> None:
    root = _write_contract_project(
        tmp_path,
        "name = independent\ntype = independence\nmodules =\n    pkg.a\n    pkg.b\n    pkg.c\n",
        {
            "a": "import pkg.b\n",
            "b": "",
            "c": "import pkg.shared\nimport pkg.other\n",
            "shared": "import pkg.a\n",
            "other": "import pkg.a\n",
        },
    )

    lines = _contracts_text(root).splitlines()

    assert _blocks_under(lines, "X  independent  [IndependenceContract]") == [
        ("    pkg.a -> pkg.b",),
        (
            "    pkg.c -> pkg.a",
            "      via pkg.c -> pkg.other -> pkg.a",
            "      via pkg.c -> pkg.shared -> pkg.a",
        ),
    ]


def test_broken_layers_contract_prints_its_chains(tmp_path: Path) -> None:
    """Two broken pairs, one of them with two multi-step routes, so every pair and route shows."""
    root = _write_contract_project(
        tmp_path,
        "name = abc\ntype = layers\nlayers =\n    pkg.a\n    pkg.b\n    pkg.c\n",
        {
            "a": "",
            "b": "",
            "c": "import pkg.b\nimport pkg.s\nimport pkg.t\n",
            "s": "import pkg.a\n",
            "t": "import pkg.u\n",
            "u": "import pkg.a\n",
        },
    )

    lines = _contracts_text(root).splitlines()

    assert _blocks_under(lines, "X  abc  [LayersContract]") == [
        (
            "    pkg.c -> pkg.a",
            "      via pkg.c -> pkg.s -> pkg.a",
            "      via pkg.c -> pkg.t -> pkg.u -> pkg.a",
        ),
        ("    pkg.c -> pkg.b",),
    ]


@pytest.mark.parametrize(
    ("contract", "header"),
    [
        ("name = L\ntype = layers\nlayers =\n    pkg.a\n    pkg.b\n", "X  L  [LayersContract]"),
        (
            "name = I\ntype = independence\nmodules =\n    pkg.a\n    pkg.b\n",
            "X  I  [IndependenceContract]",
        ),
    ],
    ids=["layers", "independence"],
)
def test_a_direct_import_between_package_members_names_the_modules(
    tmp_path: Path, contract: str, header: str
) -> None:
    """Layers and independence members are usually packages, and import-linter names the pair by
    them, so a one-link route between their submodules must still show which modules import."""
    root = _write_contract_project(
        tmp_path,
        contract,
        {"a/__init__": "", "a/api": "", "b/__init__": "", "b/db": "import pkg.a.api\n"},
    )

    lines = _contracts_text(root).splitlines()

    assert _lines_under(lines, header) == ["    pkg.b -> pkg.a", "      via pkg.b.db -> pkg.a.api"]


def _broken(metadata: dict[str, object]) -> ContractCheck:
    return ContractCheck(
        name="c", contract_type="CustomContract", kept=False, metadata=metadata, warnings=()
    )


def test_unknown_metadata_shape_gets_one_note_line() -> None:
    """A verdict without a reason reads like a bug in archy, so an unread shape says so once."""
    lines = _contract_lines(_broken({"illegal_imports": [{"importer": "pkg.b"}]}))

    assert lines[0] == "X  c  [CustomContract]"
    assert len(lines) == 2, lines
    assert lines[1].startswith("    ! "), lines
    assert "--format json" in lines[1], lines


def _hostile_values() -> list[object]:
    link = {"importer": "pkg.a", "imported": "pkg.b"}
    values: list[object] = [None, "ab", 1, {}, {"chains": []}, [], [None], ["ab"], [[link]], [{}]]
    for inner in ("chains", "routes"):
        for routes in (None, "ab", 1, {}, [None], ["ab"], [[None, "ab"]], [[link, "ab", None]]):
            values.append([{inner: routes}])
        for chain in (None, "ab", 1, {}, [None, 1], [link, None], [["ab"], link]):
            values.append([{inner: [{"chain": chain}]}])
        values.append([{inner: [{"chain": [link, link]}, [link, link]]}])
    return values


@pytest.mark.parametrize("value", _hostile_values())
@pytest.mark.parametrize("key", ["invalid_chains", "invalid_dependencies"])
def test_no_metadata_shape_makes_the_renderer_raise(key: str, value: object) -> None:
    """import-linter's metadata is not archy's format, so no shape of it may crash `contracts`,
    and a broken contract always keeps at least one line saying why."""
    try:
        lines: list[str] | Exception = _contract_lines(_broken({key: value}))
    except Exception as exc:
        lines = exc

    assert isinstance(lines, list), f"renderer raised {lines!r}"
    assert len(lines) >= 2, lines
    assert all(isinstance(line, str) for line in lines), lines
