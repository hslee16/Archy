"""Broken contracts explain their import chains in every CLI text surface (#1221)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_check import _invalid_chain_lines
from archy.contracts import ContractCheck


def _broken_contract(metadata: dict[str, object]) -> ContractCheck:
    return ContractCheck(
        name="broken contract", contract_type="custom", kept=False, metadata=metadata, warnings=()
    )


@pytest.mark.parametrize("command", ["contracts", "check", "brief"])
@pytest.mark.parametrize("indirect", [False, True], ids=["direct", "transitive"])
@pytest.mark.parametrize("contract_type", ["forbidden", "independence", "layers"])
def test_real_contract_prints_import_chain(
    tmp_path: Path, command: str, indirect: bool, contract_type: str
) -> None:
    pkg = tmp_path / "chaincase"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for name in ("low", "high"):
        (pkg / name).mkdir()
        (pkg / name / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "high" / "y.py").write_text("", encoding="utf-8")
    (pkg / "bridge.py").write_text("import chaincase.high.y\n", encoding="utf-8")
    target = "chaincase.bridge" if indirect else "chaincase.high.y"
    (pkg / "low" / "x.py").write_text(f"import {target}\n", encoding="utf-8")
    options = {
        "forbidden": "source_modules = chaincase.low\nforbidden_modules = chaincase.high\n",
        "independence": "modules =\n    chaincase.high\n    chaincase.low\n",
        "layers": "layers =\n    chaincase.high\n    chaincase.low\n",
    }
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = chaincase\n"
        f"[importlinter:contract:broken]\nname = broken contract\ntype = {contract_type}\n"
        + options[contract_type],
        encoding="utf-8",
    )
    (tmp_path / "archy.yaml").write_text(
        "layers:\n  all: {modules: [chaincase.**]}\nforbid: []\n", encoding="utf-8"
    )
    args = [command, str(tmp_path)]
    if command != "contracts":
        args.append("--contracts")

    result = CliRunner().invoke(main, args)

    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == (1 if command == "contracts" else 0), result.output
    assert "0 kept, 1 broken" in result.output
    assert "    chaincase.low -> chaincase.high" in result.output
    if indirect:
        assert "      via chaincase.low.x -> chaincase.bridge -> chaincase.high.y" in result.output
    elif contract_type != "forbidden":
        # One-step detailed routes can connect descendants, rather than the named packages.
        assert "      via chaincase.low.x -> chaincase.high.y" in result.output


def test_forbidden_chain_output_is_unchanged() -> None:
    contract = _broken_contract(
        {
            "invalid_chains": [
                {
                    "downstream_module": "pkg.low",
                    "upstream_module": "pkg.high",
                    "chains": [
                        [{"importer": "pkg.low.x", "imported": "pkg.high.y"}],
                        [
                            {"importer": "pkg.low.x", "imported": "pkg.bridge"},
                            {"importer": "pkg.bridge", "imported": "pkg.high.y"},
                        ],
                    ],
                },
                {
                    "downstream_module": "pkg.other",
                    "upstream_module": "pkg.high",
                    "chains": [[{"importer": "pkg.other", "imported": "pkg.high"}]],
                },
            ]
        }
    )

    assert _invalid_chain_lines(contract) == [
        "    pkg.low -> pkg.high",
        "      via pkg.low.x -> pkg.bridge -> pkg.high.y",
        "    pkg.other -> pkg.high",
    ]


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"future_shape": [{"from": "pkg.low", "to": "pkg.high"}]},
        {"invalid_chains": "unknown"},
        {"invalid_chains": {"chains": []}},
        {"invalid_chains": [None]},
        {"invalid_dependencies": [None]},
        {"invalid_chains": [{}]},
        {"invalid_dependencies": []},
    ],
)
def test_unknown_chain_metadata_prints_one_note(metadata: dict[str, object]) -> None:
    assert _invalid_chain_lines(_broken_contract(metadata)) == [
        "    ! import chain details unavailable for this contract metadata"
    ]


def test_exhaustive_layers_names_undeclared_modules() -> None:
    metadata: dict[str, object] = {
        "invalid_dependencies": [],
        "undeclared_modules": {"pkg.stray", "pkg.extra"},
    }
    assert _invalid_chain_lines(_broken_contract(metadata)) == [
        "    ! not in any layer: pkg.extra",
        "    ! not in any layer: pkg.stray",
    ]


@pytest.mark.parametrize("layers", [False, True], ids=["invalid_chains", "invalid_dependencies"])
@pytest.mark.parametrize(
    "paths",
    [
        None,
        "unknown",
        [],
        ["unknown"],
        [{}],
        [{"chain": None}],
        [{"chain": []}],
        [[None, None]],
        [[{"importer": "pkg.low"}]],
        [[{"importer": "pkg.low", "imported": None}]],
        [{"chain": [None]}],
    ],
)
def test_unknown_path_metadata_prints_one_note(paths: object, layers: bool) -> None:
    metadata: dict[str, object]
    if layers:
        metadata = {
            "invalid_dependencies": [
                {"importer": "pkg.low", "imported": "pkg.high", "routes": paths}
            ]
        }
    else:
        metadata = {
            "invalid_chains": [
                {"downstream_module": "pkg.low", "upstream_module": "pkg.high", "chains": paths}
            ]
        }
    assert _invalid_chain_lines(_broken_contract(metadata)) == [
        "    ! import chain details unavailable for this contract metadata"
    ]
