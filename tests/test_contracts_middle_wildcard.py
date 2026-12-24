"""A middle `**` is zero or more segments in archy, so derived contracts must say both (#1582)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.contracts import run_contracts
from archy.contracts_spellings import translate

pytest.importorskip("importlinter")


def _project(tmp_path: Path, files: dict[str, str], layers: str) -> Path:
    for name, text in {"app/__init__.py": "", **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "archy.yaml").write_text(
        f"layers:\n{layers}forbid: [{{from: domain, to: infra}}]\n"
    )
    return tmp_path


@pytest.mark.parametrize(
    ("domain", "infra"),
    [("app.**.model", "app.db"), ("app.model", "app.**.db"), ("app.**.model.**", "app.**.db")],
)
def test_a_transitive_path_between_zero_segment_matches_breaks(
    tmp_path: Path, domain: str, infra: str
):
    files = {
        "app/model.py": "from app import util\n",
        "app/util.py": "from app import db\n",
        "app/db.py": "",
    }
    layers = f'  domain: {{modules: ["{domain}"]}}\n  infra: {{modules: ["{infra}"]}}\n'

    result = run_contracts(_project(tmp_path, files, layers))

    assert [c.kept for c in result.contracts] == [False]
    assert result.contracts[0].unmatched_expressions == ()


@pytest.mark.parametrize(
    ("pattern", "modules", "expected"),
    [
        ("a.**.b", {"a.b", "a.x.b"}, ("a.**.b", "a.b")),
        ("a.**.b", {"a.x.y.b"}, ("a.**.b",)),
        ("a.**.b", {"a.b"}, ("a.b",)),
        ("a.**.b", {"a.c"}, ("a.**.b",)),
        ("a.**.b.**", {"a.b"}, ("a.b",)),
        ("a.**.b.**.c", {"a.b.c", "a.x.b.c", "a.b.x.c"}, ("a.b.**.c", "a.**.b.c", "a.b.c")),
        ("a.*.**.c", {"a.x.c"}, ("a.*.c",)),
        ("a.b.**", {"a.b"}, ("a.b",)),
    ],
)
def test_the_spellings_written_for_a_pattern(
    pattern: str, modules: set[str], expected: tuple[str, ...]
):
    assert translate([pattern], [], modules).expressions == expected


@pytest.mark.parametrize(
    ("files", "rule", "note"),
    [
        # `a.b` would hold `a.b.c`, the other side.
        ({"app/b/c.py": "", "app/x/b.py": "from app.b import c\n"}, ("app.**.b", "app.b.c"), True),
        (
            {"app/api/db.py": "", "app/x/api.py": "from app.api import db\n"},
            ("app.**.api", "app.**.db"),
            True,
        ),
        (
            {"app/core/util.py": "", "app/x/core.py": "", "app/core/x.py": ""},
            ("app.core.util", "app.**.core"),
            True,
        ),
        # Only archy sees a directory without `__init__.py`, or a stub.
        ({"app/ns/model.py": "", "app/db.py": ""}, ("app.**.ns.model", "app.db"), False),
        ({"app/b.pyi": "", "app/x/b.py": "", "app/db.py": ""}, ("app.**.b", "app.db"), False),
    ],
)
def test_a_spelling_import_linter_would_refuse_is_not_written(
    tmp_path: Path, files: dict[str, str], rule: tuple[str, str], note: bool
):
    packages = {
        f"{Path(name).parent.as_posix()}/__init__.py": ""
        for name in files
        if not name.startswith("app/ns/")
    }
    domain, infra = rule
    layers = f'  domain: {{modules: ["{domain}"]}}\n  infra: {{modules: ["{infra}"]}}\n'

    result = run_contracts(_project(tmp_path, {**packages, **files}, layers))

    (contract,) = result.contracts
    assert any("is not checked" in warning for warning in contract.warnings) is note


def test_an_overlap_the_config_wrote_itself_is_left_to_be_refused():
    """Only a spelling archy adds is withheld; `a.b` against `a.b.c` stays the config's."""
    result = translate(["a.b"], ["a.b.c"], {"a.b", "a.b.c"})

    assert (result.expressions, result.notes) == (("a.b",), ())


def test_a_spelling_archy_cannot_see_still_breaks(tmp_path: Path):
    """A symlinked directory is in import-linter's graph only; the wildcard must stay."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "__init__.py").write_text("")
    (real / "b.py").write_text("import app.db\n")
    files = {"app/b.py": "", "app/db.py": "", "app/x/__init__.py": ""}
    layers = '  domain: {modules: ["app.**.b"]}\n  infra: {modules: ["app.db"]}\n'
    project = _project(tmp_path / "p", files, layers)
    (project / "app" / "x" / "s").symlink_to(real, target_is_directory=True)

    result = run_contracts(project)

    assert [c.kept for c in result.contracts] == [False]
