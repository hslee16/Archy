"""`importlinter.toml`, and the other things import-linter 2.18 added (#1792, #1793).

CI runs the suite on the oldest import-linter the range admits and on the newest,
so a test that needs 2.18 is skipped on one and run on the other. The refusal for
an older import-linter is run on both, by taking the file name away from the reader.
"""

from __future__ import annotations

from importlib import metadata
from pathlib import Path

import pytest
from click.testing import CliRunner
from importlinter.adapters.user_options import TomlFileUserOptionReader

from archy.cli import main
from archy.contracts import ContractsConfigError, run_contracts


def _at_least(package: str, minor: tuple[int, int]) -> bool:
    return tuple(int(part) for part in metadata.version(package).split(".")[:2]) >= minor


AT_2_18 = _at_least("import-linter", (2, 18))
# The graph library decides this one, and an older import-linter can sit on a new grimp.
GRIMP_CHECKS_OVERLAP = _at_least("grimp", (3, 21))
needs_2_18 = pytest.mark.skipif(not AT_2_18, reason="import-linter 2.18 added it")

_CONTRACT = (
    'name = "no a from b"\ntype = "forbidden"\n'
    'source_modules = ["pkg.a"]\nforbidden_modules = ["pkg.b"]\n'
)
FLAT = 'root_package = "pkg"\n[[contracts]]\n' + _CONTRACT
NESTED = '[tool.importlinter]\nroot_package = "pkg"\n[[tool.importlinter.contracts]]\n' + _CONTRACT
# The same two layers the other way round, so a run that fell through to it is KEPT.
ARCHY_YAML = (
    "layers:\n  hi: {modules: [pkg.b.**]}\n  lo: {modules: [pkg.a.**]}\n"
    "forbid:\n  - {from: hi, to: lo}\n"
)


def _project(tmp_path: Path, **files: str) -> Path:
    """`pkg.a` imports `pkg.b` and `pkg.c`: "no a from b" is BROKEN by one import."""
    sources = {"": "", "/a": "import pkg.b\nimport pkg.c\n", "/b": "", "/c": ""}
    for name, source in sources.items():
        (tmp_path / f"pkg{name}").mkdir(parents=True, exist_ok=True)
        (tmp_path / f"pkg{name}" / "__init__.py").write_text(source, encoding="utf-8")
    for name, text in files.items():
        (tmp_path / name.replace("__", ".")).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.fixture
def an_older_import_linter(monkeypatch):
    """The reader as it was before 2.18: it looks for `pyproject.toml` alone."""
    monkeypatch.setattr(TomlFileUserOptionReader, "potential_config_filenames", ["pyproject.toml"])


@needs_2_18
@pytest.mark.parametrize("text", [FLAT, NESTED], ids=["flat", "nested"])
def test_importlinter_toml_is_found_and_its_contract_evaluated(tmp_path: Path, text: str):
    """With an `archy.yaml` beside it whose one rule is kept: the broken contract
    can only be the file's."""
    project = _project(tmp_path, importlinter__toml=text, archy__yaml=ARCHY_YAML)
    result = run_contracts(project)
    assert [contract.name for contract in result.contracts] == ["no a from b"]
    assert result.broken == 1


@pytest.mark.usefixtures("an_older_import_linter")
@pytest.mark.parametrize("text", [FLAT, NESTED], ids=["flat", "nested"])
def test_an_import_linter_that_does_not_read_the_file_is_a_refusal_and_not_archy_yaml(
    tmp_path: Path, text: str
):
    project = _project(tmp_path, importlinter__toml=text, archy__yaml=ARCHY_YAML)
    with pytest.raises(ContractsConfigError) as refused:
        run_contracts(project)
    said = str(refused.value)
    assert str(project / "importlinter.toml") in said
    assert f"import-linter {metadata.version('import-linter')} does not read that file" in said
    assert "2.18 or later" in said
    assert "move the contracts to .importlinter or pyproject.toml" in said


@pytest.mark.usefixtures("an_older_import_linter")
def test_the_refusal_reaches_the_command_line(tmp_path: Path):
    project = _project(tmp_path, importlinter__toml=FLAT, archy__yaml=ARCHY_YAML)
    result = CliRunner().invoke(main, ["contracts", str(project)])
    assert result.exit_code == 2, result.output
    assert "does not read that file" in result.output


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
@pytest.mark.usefixtures("an_older_import_linter")
@pytest.mark.parametrize(
    "text",
    ["[tool.ruff]\nline-length = 100\n", 'title = "notes"\n', ""],
    ids=["tool", "flat", "empty"],
)
def test_a_toml_of_that_name_that_is_not_import_linters_is_passed_over(tmp_path: Path, text: str):
    """No `[tool.importlinter]` and no root package: import-linter would not take
    it either, so the `archy.yaml` rule is the one checked, on any import-linter."""
    project = _project(tmp_path, importlinter__toml=text, archy__yaml=ARCHY_YAML)
    result = run_contracts(project)
    assert [contract.name for contract in result.contracts] == ["hi layer must not reach lo layer"]
    assert result.broken == 0


def test_an_importlinter_toml_that_does_not_parse_is_refused(tmp_path: Path):
    project = _project(tmp_path, importlinter__toml="root_package = \n", archy__yaml=ARCHY_YAML)
    with pytest.raises(ContractsConfigError, match=r"importlinter\.toml is not valid TOML"):
        run_contracts(project)


@pytest.mark.usefixtures("an_older_import_linter")
def test_pyproject_toml_comes_before_importlinter_toml(tmp_path: Path):
    """import-linter's order. The file after it is not even asked about, so this
    holds on an import-linter that could not read it."""
    pyproject = NESTED.replace("no a from b", "from pyproject")
    project = _project(tmp_path, pyproject__toml=pyproject, importlinter__toml=FLAT)
    assert [contract.name for contract in run_contracts(project).contracts] == ["from pyproject"]


EMPTY_SECTIONS = ["[tool.importlinter]\n", "[tool]\nimportlinter = 1\n"]


@pytest.mark.usefixtures("an_older_import_linter")
@pytest.mark.parametrize("pyproject", EMPTY_SECTIONS, ids=["empty", "not a table"])
def test_a_pyproject_section_holding_nothing_is_passed_over_for_importlinter_toml(
    tmp_path: Path, pyproject: str
):
    """As `lint-imports` 2.18 does. That the next file was asked about shows in the
    refusal an older import-linter gets for it, on any version."""
    project = _project(tmp_path, pyproject__toml=pyproject, importlinter__toml=FLAT)
    with pytest.raises(ContractsConfigError, match=r"importlinter\.toml holds import-linter"):
        run_contracts(project)


@needs_2_18
@pytest.mark.parametrize("pyproject", EMPTY_SECTIONS, ids=["empty", "not a table"])
def test_the_contract_after_a_pyproject_section_holding_nothing_is_evaluated(
    tmp_path: Path, pyproject: str
):
    project = _project(tmp_path, pyproject__toml=pyproject, importlinter__toml=FLAT)
    assert run_contracts(project).broken == 1


@pytest.mark.parametrize("pyproject", EMPTY_SECTIONS, ids=["empty", "not a table"])
def test_a_pyproject_section_holding_nothing_and_no_other_file_is_not_archy_yaml(
    tmp_path: Path, pyproject: str
):
    """The section says the project meant import-linter to read it, so the run
    refuses on that file and does not check `archy.yaml` in its place."""
    project = _project(tmp_path, pyproject__toml=pyproject, archy__yaml=ARCHY_YAML)
    with pytest.raises(ContractsConfigError, match=r"pyproject\.toml"):
        run_contracts(project)


@pytest.mark.parametrize("pyproject", EMPTY_SECTIONS, ids=["empty", "not a table"])
def test_nor_is_it_archy_yaml_beside_an_importlinter_toml_that_is_another_tool_s(
    tmp_path: Path, pyproject: str
):
    files = {"pyproject__toml": pyproject, "importlinter__toml": "[tool.ruff]\nline-length = 9\n"}
    project = _project(tmp_path, archy__yaml=ARCHY_YAML, **files)
    with pytest.raises(ContractsConfigError, match=r"pyproject\.toml"):
        run_contracts(project)


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_a_pyproject_whose_tool_is_not_a_table_has_no_section(tmp_path: Path):
    project = _project(tmp_path, pyproject__toml="tool = 1\n", archy__yaml=ARCHY_YAML)
    assert [contract.name for contract in run_contracts(project).contracts] == [
        "hi layer must not reach lo layer"
    ]


@pytest.mark.usefixtures("an_older_import_linter")
def test_root_packages_at_the_top_level_marks_the_file_as_import_linters(tmp_path: Path):
    flat = FLAT.replace('root_package = "pkg"', 'root_packages = ["pkg"]')
    project = _project(tmp_path, importlinter__toml=flat, archy__yaml=ARCHY_YAML)
    with pytest.raises(ContractsConfigError, match="does not read that file"):
        run_contracts(project)


def test_a_toml_nested_too_deep_to_parse_is_refused(tmp_path: Path, monkeypatch):
    def too_deep(text: str):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr("archy.contracts.tomli.loads", too_deep)
    project = _project(tmp_path, importlinter__toml=FLAT, archy__yaml=ARCHY_YAML)
    with pytest.raises(ContractsConfigError, match=r"importlinter\.toml is not valid TOML"):
        run_contracts(project)


def test_the_missing_config_error_names_importlinter_toml(tmp_path: Path):
    with pytest.raises(ContractsConfigError, match=r"`importlinter\.toml`"):
        run_contracts(_project(tmp_path))


def _ini(option: str) -> str:
    return (
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:x]\nname = a reaches only c\ntype = forbidden\n"
        "source_modules =\n    pkg.a\nforbidden_modules =\n    pkg.b\n    pkg.c\n"
        f"{option} =\n    pkg.a -> pkg.c\n"
    )


@needs_2_18
@pytest.mark.parametrize(
    ("option", "warned"),
    [
        (
            "ignore_imports",
            ("The 'ignore_imports' option is deprecated. Use 'ignored_imports' instead.",),
        ),
        ("ignored_imports", ()),
        ("allowed_imports", ()),
    ],
)
def test_each_spelling_of_an_allowed_import_is_honoured_and_the_old_one_says_so(
    tmp_path: Path, option: str, warned: tuple[str, ...]
):
    """`pkg.a` imports `pkg.b` and `pkg.c`, and the option lets `pkg.c` through:
    the contract is broken by the import of `pkg.b` alone."""
    project = _project(tmp_path, __importlinter=_ini(option))
    (contract,) = run_contracts(project).contracts
    (pair,) = contract.model_dump()["metadata"]["invalid_chains"]
    imported = [[link["imported"] for link in chain] for chain in pair["chains"]]
    assert (pair["upstream_module"], imported) == ("pkg.b", [["pkg.b"]])
    assert contract.warnings == warned


def test_a_contract_whose_sides_overlap_is_checked_from_grimp_3_21_and_refused_before(
    tmp_path: Path,
):
    """`pkg` holds `pkg.b`. Before grimp 3.21 the pair is refused; from 3.21 it is
    checked, leaving out imports inside `pkg.b`, and finds `pkg.a -> pkg.b`."""
    overlapping = (
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:x]\nname = nothing reaches b\ntype = forbidden\n"
        "source_modules =\n    pkg\nforbidden_modules =\n    pkg.b\n"
    )
    project = _project(tmp_path, __importlinter=overlapping)
    if not GRIMP_CHECKS_OVERLAP:
        with pytest.raises(ContractsConfigError, match="shared descendants"):
            run_contracts(project)
        return
    result = run_contracts(project)
    assert result.broken == 1
    (pair,) = result.contracts[0].model_dump()["metadata"]["invalid_chains"]
    assert [[link["importer"] for link in chain] for chain in pair["chains"]] == [["pkg.a"]]
