"""A derived contract wider than its rule says so (#1586)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("importlinter")

from archy.contracts import ContractsConfigError, run_contracts


def _project(root: Path, files: dict[str, str], domain: str, infra: str) -> Path:
    packages = {
        f"{parent.as_posix()}/__init__.py": ""
        for name in files
        for parent in Path(name).parents
        if parent != Path(".")
    }
    for name, text in {**packages, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    (root / "archy.yaml").write_text(
        f"layers:\n  domain: {{modules: ['{domain}']}}\n  infra: {{modules: ['{infra}']}}\n"
        "forbid: [{from: domain, to: infra}]\n"
    )
    return root


@pytest.mark.parametrize(
    ("domain", "importer"),
    [("app.domain", "app/domain/model.py"), ("app.domain.*", "app/domain/sub/deep.py")],
    ids=["exact", "one-star"],
)
def test_a_contract_that_takes_in_more_than_the_pattern_says_so(
    tmp_path: Path, domain: str, importer: str
):
    files = {importer: "from app.infra import db\n", "app/infra/db.py": ""}

    result = run_contracts(_project(tmp_path, files, domain, "app.infra.**"))

    (contract,) = result.contracts
    assert not contract.kept
    (warning,) = contract.warnings
    assert warning.startswith(f"wider than `archy check`: `{domain}`")


@pytest.mark.parametrize("domain", ["app.domain.**", "app.domain.model"])
def test_a_contract_as_narrow_as_the_pattern_says_nothing(tmp_path: Path, domain: str):
    files = {"app/domain/model.py": "from app.infra import db\n", "app/infra/db.py": ""}

    result = run_contracts(_project(tmp_path, files, domain, "app.infra.**"))

    (contract,) = result.contracts
    assert not contract.kept
    assert contract.warnings == ()


def test_a_rule_with_a_module_on_both_sides_is_named_in_the_refusal(tmp_path: Path):
    project = _project(tmp_path, {"app/db.py": ""}, "app.**", "app.**")

    with pytest.raises(ContractsConfigError, match=r"from: domain, to: infra.*on both sides"):
        run_contracts(project)


def test_a_withheld_spelling_is_not_called_wider(tmp_path: Path):
    files = {"app/x/inner.py": "", "app/q/x/__init__.py": ""}

    result = run_contracts(_project(tmp_path, files, "app.**.x", "app.x.inner"))

    (contract,) = result.contracts
    (warning,) = contract.warnings
    assert "is not checked" in warning
