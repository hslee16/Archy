"""`private_modules` (import-linter 2.17) and `protected` contracts (#1194).

Both report their breaks under `illegal_imports`, which the text renderer used to
answer with "names no offending import". `private_modules` exists only from 2.17,
which needs Python 3.11.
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

_HAS_PRIVATE_MODULES = tuple(int(p) for p in version("import-linter").split(".")[:2]) >= (2, 17)

_CONTRACTS = {
    "private_modules": "type = private_modules\n",
    "protected": (
        "type = protected\nprotected_modules = privpkg.sub._hidden\n"
        "allowed_importers = privpkg.sub\n"
    ),
}


def _project(root: Path, monkeypatch: pytest.MonkeyPatch, kind: str, *, broken: bool) -> Path:
    for name in list(sys.modules):
        if name == "privpkg" or name.startswith("privpkg."):
            monkeypatch.delitem(sys.modules, name)
    sub = root / "privpkg" / "sub"
    sub.mkdir(parents=True)
    (root / "privpkg" / "__init__.py").write_text("")
    (sub / "__init__.py").write_text("from privpkg.sub import _hidden\n")
    (sub / "_hidden.py").write_text("")
    outside = "from privpkg.sub import _hidden\n" if broken else ""
    (root / "privpkg" / "peek.py").write_text(outside)
    (root / "archy.yaml").write_text("layers:\n  app: {modules: [privpkg.**]}\n")
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = privpkg\n\n"
        f"[importlinter:contract:c]\nname = keep it private\n{_CONTRACTS[kind]}"
    )
    return root


KINDS = [
    pytest.param(
        "private_modules",
        marks=pytest.mark.skipif(not _HAS_PRIVATE_MODULES, reason="needs import-linter 2.17"),
    ),
    "protected",
]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("broken", [True, False])
def test_every_surface_reports_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, broken: bool
) -> None:
    root = _project(tmp_path, monkeypatch, kind, broken=broken)
    offending = "privpkg.peek -> privpkg.sub._hidden (line: 1)"

    for command in (["contracts", str(root)], ["check", str(root), "--contracts"]):
        text = CliRunner().invoke(main, command)
        assert (offending in text.output) is broken, text.output
        assert "names no offending import" not in text.output
        assert ("1 broken" if broken else "1 kept") in text.output

    standalone = CliRunner().invoke(main, ["contracts", str(root), "--format", "json"])
    assert standalone.exit_code == (1 if broken else 0), standalone.output
    nested = CliRunner().invoke(main, ["check", str(root), "--contracts", "--format", "json"])
    payloads = [
        json.loads(standalone.stdout),
        json.loads(nested.stdout)["contracts"],
        mcp_contracts(root, config_filename=None).model_dump(mode="json"),
    ]
    for payload in payloads:
        assert payload["verified"] is not broken
        (contract,) = payload["contracts"]
        assert contract["kept"] is not broken
        assert ("privpkg.peek" in json.dumps(contract["metadata"])) is broken


def test_a_broken_acyclic_siblings_contract_names_the_dependency_to_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, monkeypatch, "protected", broken=True)
    (root / "privpkg" / "sub" / "_hidden.py").write_text("from privpkg import peek\n")
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = privpkg\n\n"
        "[importlinter:contract:c]\nname = no cycles\n"
        "type = acyclic_siblings\nancestors = privpkg\n"
    )

    text = CliRunner().invoke(main, ["contracts", str(root)]).output

    assert "names no offending import" not in text
    assert "cycle in privpkg: remove " in text
    assert " (1 import)" in text
