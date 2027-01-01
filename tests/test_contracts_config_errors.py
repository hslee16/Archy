"""#801/#802: an unreadable or unsupported contracts config is a clear refusal.

Each case first proves import-linter itself refuses the fixture, then checks
that `run_contracts`, the CLI, MCP and brief all report it as a
`ContractsConfigError` naming the file, with process state restored.
"""

from __future__ import annotations

import json
import sys
from importlib.metadata import version
from pathlib import Path
from typing import NamedTuple

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import ContractsConfigError, run_contracts
from archy.contracts_literal import Hops, ScannedTree
from tests.test_contracts import _purge_top, _write_fixture

_VERSION = tuple(int(p) for p in version("import-linter").split(".")[:2])


class _Case(NamedTuple):
    filename: str
    contents: str
    error_type: str
    reasons: tuple[str, ...]


_CASES = {
    "malformed": _Case(
        ".importlinter",
        "not an INI file\n",
        "MissingSectionHeaderError",
        ("File contains no section headers",),
    ),
    "unknown": _Case(
        ".importlinter",
        "[importlinter]\nroot_package = configcase\n\n"
        "[importlinter:contract:bad]\nname = bad\ntype = nosuchtype\n",
        "NoSuchContractType",
        ("nosuchtype",),
    ),
    "no-section": _Case(
        "pyproject.toml",
        '[project]\nname = "example"\n',
        "FileNotFoundError",
        ("Could not read any configuration",),
    ),
    "yaml": _Case(
        "archy.yaml",
        "layers:\n  app:\n    modules: [configcase.**]\n",
        "MissingSectionHeaderError",
        ("File contains no section headers",),
    ),
    "toml": _Case(
        "pyproject.toml",
        "[tool.importlinter]\nroot_packages = [\n",
        "TOMLDecodeError",
        ("Invalid value",),
    ),
    "dotted": _Case(
        ".importlinter",
        "[importlinter]\nroot_package = configcase.sub\n",
        "NotATopLevelModule",
        ("use 'configcase'",),
    ),
    "single-module": _Case(
        ".importlinter",
        "[importlinter]\nroot_package = single\n",
        "NotATopLevelModule",
        ("root_package must name a package",),
    ),
    "overlap": _Case(
        ".importlinter",
        "[importlinter]\nroot_package = configcase\n\n"
        "[importlinter:contract:bad]\nname = overlap\ntype = independence\n"
        "modules =\n    configcase\n    configcase.sub\n",
        "ValueError",
        ("Modules have shared descendants.", "Modules overlap."),
    ),
}


class _Project(NamedTuple):
    root: Path
    name: str
    case: _Case
    config: Path


def _error_class(
    error_type: str,
) -> type[BaseException] | tuple[type[BaseException], ...]:
    import configparser

    from grimp.exceptions import NotATopLevelModule
    from importlinter.adapters.user_options import tomllib
    from importlinter.application.user_options import InvalidUserOptions
    from importlinter.domain.contract import NoSuchContractType

    return {
        "MissingSectionHeaderError": configparser.MissingSectionHeaderError,
        "NoSuchContractType": NoSuchContractType,
        "FileNotFoundError": FileNotFoundError,
        "TOMLDecodeError": tomllib.TOMLDecodeError,
        "NotATopLevelModule": (NotATopLevelModule, InvalidUserOptions),
        "ValueError": ValueError,
    }[error_type]


@pytest.fixture(params=sorted(_CASES))
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> _Project:
    """A `configcase` package whose contracts config import-linter refuses."""
    for name in list(sys.modules):
        if name == "configcase" or name.startswith("configcase."):
            monkeypatch.delitem(sys.modules, name, raising=False)
    sub = tmp_path / "configcase" / "sub"
    sub.mkdir(parents=True)
    (sub / "__init__.py").write_text("")
    (sub.parent / "__init__.py").write_text("")
    (sub.parent / "a.py").write_text("from configcase import b\n")
    (sub.parent / "b.py").write_text("")
    (tmp_path / "archy.yaml").write_text("layers:\n  app:\n    modules: [configcase.**]\n")
    case = _CASES[request.param]
    if request.param == "single-module":
        (tmp_path / "single.py").write_text("\n")
    config = tmp_path / case.filename
    config.write_text(case.contents)
    return _Project(tmp_path, request.param, case, config)


def test_import_linter_itself_refuses_the_fixture(
    project: _Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#801/#802: first prove the real dependency refuses this exact fixture."""
    from importlinter import configuration
    from importlinter.application.use_cases import create_report, read_user_options

    from archy.contracts import _register_contract_types

    with monkeypatch.context() as raw:
        raw.chdir(project.root)
        raw.syspath_prepend(str(project.root))
        configuration.configure()
        with pytest.raises(_error_class(project.case.error_type)) as dependency_error:
            options = read_user_options(config_filename=project.case.filename)
            _register_contract_types(options)
            create_report(options, cache_dir=None)
    if project.name == "dotted":
        assert str(dependency_error.value) == ""
    elif project.name == "single-module":
        message = str(dependency_error.value)
        assert message == "" or "is a module, not a package" in message
    else:
        assert any(reason in str(dependency_error.value) for reason in project.case.reasons)


def test_run_contracts_refusal_names_the_file_and_restores_state(project: _Project) -> None:
    prior_cwd = Path.cwd()
    prior_path = sys.path[:]
    # Repeating the refusal must preserve the process state and the cause.
    for _ in range(2):
        with pytest.raises(ContractsConfigError) as caught:
            run_contracts(project.root, config_filename=project.config)
        message = str(caught.value)
        assert str(project.config) in message
        assert any(reason in message for reason in project.case.reasons)
        assert isinstance(caught.value.__cause__, _error_class(project.case.error_type))
        assert (Path.cwd(), sys.path) == (prior_cwd, prior_path)
    if project.name == "dotted":
        assert "configcase.sub" in message
        assert "NotATopLevelModule" in message
    if project.name == "overlap":
        assert "not in the import graph" not in message
        assert ".." not in message


def test_cli_contracts_refusal_is_one_line(project: _Project) -> None:
    argv = ["contracts", str(project.root), "--config", str(project.config)]
    standalone = CliRunner().invoke(main, argv)
    assert standalone.exit_code == 2, standalone.output
    assert isinstance(standalone.exception, SystemExit), standalone.exception
    assert str(project.config) in standalone.output
    assert any(reason in standalone.output for reason in project.case.reasons)
    assert "Traceback" not in standalone.output
    assert len(standalone.output.strip().splitlines()) == 1


@pytest.mark.parametrize("violates", [False, True])
def test_check_keeps_the_layer_verdict(project: _Project, violates: bool) -> None:
    """Both passing and failing layer verdicts survive the contracts refusal."""
    (project.root / "archy.yaml").write_text(
        "layers:\n  a:\n    modules: [configcase.a]\n  b:\n    modules: [configcase.b]\n"
        + ("forbid:\n  - {from: a, to: b}\n" if violates else "")
    )
    # The explicit yaml config must still be unreadable to import-linter.
    check = ["check", str(project.root), "--format", "json"]
    runner = CliRunner()
    plain = runner.invoke(main, check)
    result = runner.invoke(main, [*check, "--contracts", "--contracts-config", str(project.config)])
    assert plain.exit_code == int(violates), plain.output
    assert result.exit_code == plain.exit_code, result.output
    payload = json.loads(result.stdout)
    assert payload["contracts"]["available"] is True
    assert payload["contracts"]["error"]
    assert payload["violations"] == json.loads(plain.stdout)["violations"]


def test_mcp_and_brief_report_the_contracts_error(project: _Project) -> None:
    from archy.mcp_runs import run_brief
    from archy.mcp_runs import run_contracts as mcp_contracts

    contracts = mcp_contracts(project.root, config_filename=project.config).model_dump()
    # brief has no explicit contracts-config flag: use the canonical INI path.
    (project.root / ".importlinter").write_text(project.case.contents)
    brief = CliRunner().invoke(
        main, ["brief", str(project.root), "--contracts", "--format", "json"]
    )
    assert brief.exit_code == 0, brief.output
    cli_brief = json.loads(brief.stdout)
    mcp_brief = run_brief(
        project.root, top_n=5, with_contracts=True, include_tests=False
    ).model_dump()
    for payload in (cli_brief, mcp_brief):
        assert payload["conventions"] is not None
    for section in (contracts, cli_brief["contracts"], mcp_brief["contracts"]):
        assert section["available"] is True
        assert section["error"]


@pytest.mark.parametrize(
    "stage", ["read_user_options", "_register_contract_types", "create_report"]
)
@pytest.mark.parametrize("error", [RuntimeError("bug"), KeyboardInterrupt()])
def test_contracts_unexpected_failures_restore_process_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, error: BaseException
) -> None:
    """An archy/dependency bug or interruption must still escape, with cleanup."""
    from importlinter.application import use_cases

    import archy.contracts

    _purge_top(monkeypatch)
    _write_fixture(tmp_path, with_violation=False)

    def fail(*args: object, **kwargs: object) -> None:
        raise error

    owner = archy.contracts if stage == "_register_contract_types" else use_cases
    monkeypatch.setattr(owner, stage, fail)
    prior_cwd, prior_path = Path.cwd(), sys.path[:]
    with pytest.raises(type(error)) as caught:
        run_contracts(tmp_path)
    assert caught.value is error
    assert Path.cwd() == prior_cwd
    assert sys.path == prior_path


_INI_ROOT = "[importlinter]\nroot_package = top\n"
_INI_CONTRACT = (
    "[importlinter:contract:x]\nname = x\ntype = forbidden\n"
    "source_modules = top.b\nforbidden_modules = top.a\n"
)
_TOML_ROOT = '[tool.importlinter]\nroot_package = "top"\n'
_TOML_CONTRACT = (
    '[[tool.importlinter.contracts]]\nname = "x"\ntype = "forbidden"\n'
    'source_modules = ["top.b"]\nforbidden_modules = ["top.a"]\n'
)
_BAD_SHAPES = {
    "no-name": (_INI_ROOT + _INI_CONTRACT.replace("name = x\n", ""), "contract 'x' has no `name`"),
    "no-type": (_INI_ROOT + "[importlinter:contract:x]\nname = x\n", "contract 'x' needs a `type`"),
    "multiline-type": (
        _INI_ROOT + _INI_CONTRACT.replace("type = ", "type =\n  "),
        "contract 'x' needs a `type`",
    ),
    "ini-no-root": ("[importlinter]\nverbose = 1\n" + _INI_CONTRACT, "set `root_package`"),
    "toml-no-root": ("[tool.importlinter]\n" + _TOML_CONTRACT, "set `root_package`"),
    "toml-no-roots": (
        "[tool.importlinter]\nroot_packages = []\n" + _TOML_CONTRACT,
        "`root_packages` a list of names",
    ),
    "toml-contracts-table": (
        _TOML_ROOT + _TOML_CONTRACT.replace("[[", "[").replace("]]", "]"),
        "an array of tables",
    ),
    "toml-int-id": (_TOML_ROOT + _TOML_CONTRACT + "id = 1\n", "the `id` of contract 'x'"),
    "types-one-line": (
        _INI_ROOT + "contract_types = mine: importlinter.contracts.Mine\n" + _INI_CONTRACT,
        "`contract_types` must be a list",
    ),
    "types-no-colon": (_INI_ROOT + "contract_types =\n  mine\n" + _INI_CONTRACT, "entry 'mine'"),
    "types-no-module": (
        _INI_ROOT + "contract_types =\n  mine: no_such_module.Mine\n" + _INI_CONTRACT,
        "No module named 'no_such_module'",
    ),
    "types-no-class": (
        _INI_ROOT + "contract_types =\n  mine: importlinter.contracts.Mine\n" + _INI_CONTRACT,
        "has no attribute 'Mine'",
    ),
    "types-no-dot": (
        _INI_ROOT + "contract_types =\n  mine: Mine\n" + _INI_CONTRACT,
        "entry 'mine: Mine'",
    ),
}


@pytest.mark.parametrize("case", sorted(_BAD_SHAPES))
def test_a_config_of_the_wrong_shape_is_refused_on_every_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """#1759: import-linter raises `KeyError`, `TypeError` and the like for these."""
    from archy.mcp_runs import run_contracts as mcp_contracts

    if case == "toml-int-id" and _VERSION < (2, 17):
        pytest.skip("ids are only validated from 2.17")

    # Past the opt-in, so the shape of each entry is what gets judged.
    monkeypatch.setenv("ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES", "1")
    _purge_top(monkeypatch)
    _write_fixture(tmp_path, with_violation=False)
    (tmp_path / ".importlinter").unlink()
    contents, reason = _BAD_SHAPES[case]
    config = tmp_path / ("pyproject.toml" if "[tool." in contents else ".importlinter")
    config.write_text(contents)

    for extra in ([], ["--format", "json"]):
        result = CliRunner().invoke(main, ["contracts", str(tmp_path), *extra])
        assert result.exit_code == 2, result.exception
        assert f"{config}: " in result.output
        assert reason in result.output
        assert len(result.output.strip().splitlines()) == 1
    payload = mcp_contracts(tmp_path, config_filename=None).model_dump()
    assert payload["available"] is True
    assert payload["error"].startswith(f"{config}: ")
    assert reason in payload["error"]


@pytest.mark.parametrize(
    "contents",
    [
        _INI_ROOT + "contract_types =\n" + _INI_CONTRACT,
        _INI_ROOT + _INI_CONTRACT.replace("name = x", "name ="),
        _TOML_ROOT + _TOML_CONTRACT.replace('name = "x"', "name = 5"),
        pytest.param(
            _TOML_ROOT + _TOML_CONTRACT + "id = 1\n",
            marks=pytest.mark.skipif(_VERSION >= (2, 17), reason="2.17 cannot read it"),
        ),
    ],
    ids=["blank-contract-types", "blank-name", "int-name", "int-id"],
)
def test_an_odd_config_import_linter_accepts_is_still_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: str
) -> None:
    _purge_top(monkeypatch)
    _write_fixture(tmp_path, with_violation=False)
    (tmp_path / ".importlinter").unlink()
    name = "pyproject.toml" if "[tool." in contents else ".importlinter"
    (tmp_path / name).write_text(contents)
    result = run_contracts(tmp_path)
    assert (result.kept, result.broken) == (1, 0)


@pytest.mark.parametrize("stage", ["_register_contract_types", "create_report"])
@pytest.mark.parametrize("error", [AssertionError("bug"), KeyError("bug"), TypeError("bug")])
def test_the_same_exceptions_after_reading_the_config_still_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, error: Exception
) -> None:
    """Outside the config reader these mean a bug, not a bad config (#1759)."""
    from importlinter.application import use_cases

    import archy.contracts

    _purge_top(monkeypatch)
    _write_fixture(tmp_path, with_violation=False)

    def fail(*args: object, **kwargs: object) -> None:
        raise error

    owner = archy.contracts if stage == "_register_contract_types" else use_cases
    monkeypatch.setattr(owner, stage, fail)
    with pytest.raises(type(error)) as caught:
        run_contracts(tmp_path)
    assert caught.value is error


def test_derived_contracts_empty_grimp_error_names_its_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from grimp.exceptions import GrimpException
    from importlinter.application import use_cases
    from importlinter.application.user_options import UserOptions

    from archy.contracts import _drive_import_linter

    def fail(*args: object, **kwargs: object) -> None:
        raise GrimpException()

    monkeypatch.setattr(use_cases, "create_report", fail)
    with pytest.raises(
        ContractsConfigError, match=r"contracts derived from archy\.yaml: GrimpException"
    ) as caught:
        options = UserOptions(session_options={}, contracts_options=[])
        _drive_import_linter(tree=ScannedTree(Path.cwd(), Hops), user_options=options)
    assert isinstance(caught.value.__cause__, GrimpException)
