"""A contract import-linter cannot read refuses the run (#1581).

import-linter records it on the report and stops, so without a refusal the
contracts before it passed for the whole config and the rest went unchecked.
2.16 widened this to unknown options, and 2.17 raises on a duplicate id.
"""

from __future__ import annotations

import json
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
from click.testing import CliRunner

pytest.importorskip("importlinter")

from archy.cli import main
from archy.mcp_runs import run_contracts as mcp_contracts

_VERSION = tuple(int(p) for p in version("import-linter").split(".")[:2])

_KEPT = (
    "[importlinter:contract:ok]\nname = fine\ntype = forbidden\n"
    "source_modules = badpkg.b\nforbidden_modules = badpkg.a\n"
)


def _project(root: Path, monkeypatch: pytest.MonkeyPatch, config: str) -> Path:
    for name in list(sys.modules):
        if name == "badpkg" or name.startswith("badpkg."):
            monkeypatch.delitem(sys.modules, name)
    (root / "badpkg").mkdir()
    (root / "badpkg" / "__init__.py").write_text("")
    (root / "badpkg" / "a.py").write_text("from badpkg import b\n")
    (root / "badpkg" / "b.py").write_text("")
    (root / "archy.yaml").write_text("layers:\n  app: {modules: [badpkg.**]}\n")
    (root / ".importlinter").write_text("[importlinter]\nroot_package = badpkg\n\n" + config)
    return root


def _assert_refused_everywhere(root: Path, reason: str) -> None:
    standalone = CliRunner().invoke(main, ["contracts", str(root)])
    assert standalone.exit_code == 2, standalone.output
    assert reason in standalone.output
    nested = CliRunner().invoke(main, ["check", str(root), "--contracts", "--format", "json"])
    for payload in (
        json.loads(nested.stdout)["contracts"],
        mcp_contracts(root, config_filename=None).model_dump(mode="json"),
    ):
        assert reason in payload["error"]
        assert not payload.get("verified")


@pytest.mark.parametrize("invalid_first", [False, True])
def test_a_contract_with_a_missing_field_refuses_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid_first: bool
) -> None:
    bad = (
        "[importlinter:contract:bad]\nname = broken\ntype = forbidden\nsource_modules = badpkg.a\n"
    )
    parts = [bad, _KEPT] if invalid_first else [_KEPT, bad]
    root = _project(tmp_path, monkeypatch, "\n".join(parts))

    _assert_refused_everywhere(root, "contract 'broken' is not configured correctly")


@pytest.mark.skipif(_VERSION < (2, 16), reason="earlier versions ignore unknown options")
def test_an_unknown_option_on_a_violated_contract_does_not_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = (
        "[importlinter:contract:bad]\nname = violated\ntype = forbidden\n"
        "source_modules = badpkg.a\nforbidden_modules = badpkg.b\ndescription = x\n"
    )
    root = _project(tmp_path, monkeypatch, _KEPT + "\n" + bad)

    _assert_refused_everywhere(root, "contract 'violated' is not configured correctly")


@pytest.mark.skipif(_VERSION < (2, 17), reason="ids are only validated from 2.17")
def test_a_duplicate_contract_id_is_a_refusal_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, monkeypatch, "")
    (root / ".importlinter").unlink()
    contract = (
        '[[tool.importlinter.contracts]]\nid = "x"\nname = "{}"\ntype = "forbidden"\n'
        'source_modules = ["badpkg.b"]\nforbidden_modules = ["badpkg.a"]\n'
    )
    (root / "pyproject.toml").write_text(
        '[tool.importlinter]\nroot_package = "badpkg"\n'
        + contract.format("one")
        + contract.format("two")
    )

    _assert_refused_everywhere(root, "More than one contract")


def test_a_single_module_root_package_is_a_refusal_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2.16 raises `InvalidUserOptions` here; earlier versions refused another way."""
    root = _project(tmp_path, monkeypatch, _KEPT)
    (root / "badmod.py").write_text("")
    monkeypatch.delitem(sys.modules, "badmod", raising=False)
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = badmod\n\n" + _KEPT.replace("badpkg.", "badmod.")
    )

    # The wording differs by version, so assert what every one owes: a refusal
    # that names the config.
    _assert_refused_everywhere(root, ".importlinter: ")


@pytest.mark.parametrize(
    ("layer", "rules"),
    [("high", 2), ('"x:high"', 1)],
    ids=["repeated-rule", "colon-in-layer-name"],
)
def test_a_valid_forbid_rule_is_not_refused_over_a_generated_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: str, rules: int
) -> None:
    root = _project(tmp_path, monkeypatch, "")
    (root / ".importlinter").unlink()
    rule = f"  - {{from: {layer}, to: low}}\n"
    (root / "archy.yaml").write_text(
        f"layers:\n  low: {{modules: [badpkg.a]}}\n  {layer}: {{modules: [badpkg.b]}}\n"
        "forbid:\n" + rule * rules
    )

    payload = mcp_contracts(root, config_filename=None).model_dump(mode="json")

    assert payload["error"] is None
    assert payload["verified"] is True
    assert len(payload["contracts"]) == rules
