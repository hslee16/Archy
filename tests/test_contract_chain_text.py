"""A broken contract prints its offending import in text, per type (#1221)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_contracts import _contract_lines


def _ring(tmp_path: Path, contract_type: str) -> Path:
    """Three sibling packages importing in a ring a -> b -> c -> a."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for name, target in (("a", "b"), ("b", "c"), ("c", "a")):
        (pkg / name).mkdir()
        (pkg / name / "__init__.py").write_text(f"import pkg.{target}\n", encoding="utf-8")
    kind = "modules" if contract_type == "independence" else "layers"
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        f"[importlinter:contract:x]\nname = x\ntype = {contract_type}\n"
        f"{kind} =\n    pkg.a\n    pkg.b\n    pkg.c\n",
        encoding="utf-8",
    )
    (tmp_path / "archy.yaml").write_text(
        "layers:\n  a: {modules: [pkg.a.**]}\nforbid: []\n", encoding="utf-8"
    )
    return tmp_path


def _run(root: Path) -> str:
    result = CliRunner().invoke(main, ["contracts", str(root)])
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    assert result.exit_code == 1, result.output
    return result.output


def test_independence_contract_names_each_offending_import(tmp_path: Path):
    out = _run(_ring(tmp_path, "independence"))
    assert "[IndependenceContract]" in out
    for line in ("pkg.c -> pkg.a", "pkg.a -> pkg.b", "pkg.b -> pkg.c"):
        assert line in out


def test_layers_contract_names_the_offending_import(tmp_path: Path):
    out = _run(_ring(tmp_path, "layers"))
    assert "[LayersContract]" in out
    assert "pkg.c -> pkg.a" in out


def _contract_text(tmp_path: Path, body: str) -> list[str]:
    """`archy contracts` output lines for one contract over the a -> b -> c -> a ring."""
    root = _ring(tmp_path, "layers")
    (root / ".importlinter").write_text(
        f"[importlinter]\nroot_package = pkg\n[importlinter:contract:x]\nname = x\n{body}",
        encoding="utf-8",
    )
    out = _run(root)
    assert "names no offending import" not in out
    return out.splitlines()


def test_forbidden_contract_names_the_offending_import(tmp_path: Path):
    body = "type = forbidden\nsource_modules = pkg.a\nforbidden_modules = pkg.b\n"
    lines = _contract_text(tmp_path, body)
    assert "X  x  [ForbiddenContract]" in lines
    assert "    pkg.a -> pkg.b" in lines


def test_protected_contract_names_importer_imported_and_line(tmp_path: Path):
    body = "type = protected\nprotected_modules = pkg.b\nallowed_importers = pkg.c\n"
    lines = _contract_text(tmp_path, body)
    assert "X  x  [ProtectedContract]" in lines
    assert "    pkg.a -> pkg.b  (line: 1)" in lines


def test_acyclic_siblings_contract_names_the_import_to_remove(tmp_path: Path):
    lines = _contract_text(tmp_path, "type = acyclic_siblings\nancestors = pkg\n")
    assert "X  x  [AcyclicSiblingsContract]" in lines
    at = lines.index("    cycle between the children of pkg, broken by removing:")
    # Removing any one import breaks the ring; grimp chooses which one.
    assert lines[at + 1].strip() in {"pkg.a -> pkg.b", "pkg.b -> pkg.c", "pkg.c -> pkg.a"}


def test_exhaustive_layers_contract_names_the_undeclared_module(tmp_path: Path):
    body = "type = layers\ncontainers = pkg\nexhaustive = true\nlayers =\n    a\n    b\n"
    lines = _contract_text(tmp_path, body)
    assert "X  x  [LayersContract]" in lines
    assert "    pkg.c is not listed as a layer" in lines


def test_cycle_breakers_print_in_sorted_order():
    pairs = {(f"p.m{i}", "p.z") for i in range(8)}
    lines = _contract_lines(_contract({"cycle_breakers_by_package": {"p": pairs}}))
    assert lines[2:] == [f"      p.m{i} -> p.z" for i in range(8)]


def _contract(metadata: dict) -> SimpleNamespace:
    return SimpleNamespace(
        name="n",
        contract_type="T",
        kept=False,
        matched_nothing=False,
        unmatched_expressions=(),
        warnings=(),
        metadata=metadata,
    )


def _step(importer: str, imported: str) -> dict:
    return {"importer": importer, "imported": imported, "line_numbers": [1]}


@pytest.mark.parametrize(
    ("metadata", "header", "via"),
    [
        (
            {
                "invalid_chains": [
                    {
                        "downstream_module": "d",
                        "upstream_module": "u",
                        "chains": [{"chain": [_step("d", "m"), _step("m", "u")]}],
                    }
                ]
            },
            "    d -> u",
            "      via d -> m -> u",
        ),
        (
            {
                "invalid_dependencies": [
                    {
                        "importer": "low",
                        "imported": "high",
                        "routes": [{"chain": [_step("low", "m"), _step("m", "high")]}],
                    }
                ]
            },
            "    low -> high",
            "      via low -> m -> high",
        ),
    ],
    ids=["independence", "layers"],
)
def test_multi_step_route_is_shown_as_a_path(metadata: dict, header: str, via: str):
    lines = _contract_lines(_contract(metadata))
    assert header in lines
    assert via in lines


def test_unknown_metadata_shapes_degrade_to_one_note_not_a_traceback():
    for metadata in (
        {},
        {"invalid_chains": "oops"},
        {"invalid_chains": [1, None]},
        {"invalid_chains": [{"chains": 3}]},
        {"invalid_dependencies": {"x": 1}},
        {"invalid_dependencies": [{"routes": [{"chain": 5}, 7]}]},
        {"undeclared_modules": 3},
        {"illegal_imports": [1, None]},
        {"cycle_breakers_by_package": [1]},
    ):
        lines = _contract_lines(_contract(metadata))
        assert lines[0].startswith("X "), metadata
        assert len(lines) >= 2, metadata
