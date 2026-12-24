"""A middle `**` is zero or more segments in archy, so derived contracts must say both (#1582)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.contracts import _to_import_linter_expressions, run_contracts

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
        ("a.**.b", {"a.b", "a.x.b"}, ["a.**.b", "a.b"]),
        ("a.**.b", {"a.x.y.b"}, ["a.**.b"]),
        ("a.**.b", {"a.b"}, ["a.b"]),
        ("a.**.b", {"a.c"}, ["a.**.b"]),
        ("a.**.b.**", {"a.b"}, ["a.b"]),
        ("a.**.b.**.c", {"a.b.c", "a.x.b.c", "a.b.x.c"}, ["a.b.**.c", "a.**.b.c", "a.b.c"]),
        ("a.*.**.c", {"a.x.c"}, ["a.*.c"]),
        ("a.b.**", {"a.b"}, ["a.b"]),
        ("a.*", set(), ["a.*"]),
    ],
)
def test_the_spellings_written_for_a_pattern(pattern: str, modules: set[str], expected: list[str]):
    assert _to_import_linter_expressions([pattern], modules) == expected
