"""A broken contract prints its offending import in text, per type (#1221)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_check import _contract_lines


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


def test_independence_multi_step_route_is_shown_as_a_path():
    step = lambda a, b: {"importer": a, "imported": b, "line_numbers": [1]}  # noqa: E731
    metadata = {
        "invalid_chains": [
            {
                "downstream_module": "d",
                "upstream_module": "u",
                "chains": [{"chain": [step("d", "m"), step("m", "u")], "extra_firsts": []}],
            }
        ]
    }
    lines = _contract_lines(_contract(metadata))
    assert "    d -> u" in lines
    assert "      via d -> m -> u" in lines


def test_layers_multi_step_route_is_shown_as_a_path():
    step = lambda a, b: {"importer": a, "imported": b, "line_numbers": [1]}  # noqa: E731
    metadata = {
        "invalid_dependencies": [
            {
                "importer": "low",
                "imported": "high",
                "routes": [{"chain": [step("low", "m"), step("m", "high")]}],
            }
        ]
    }
    lines = _contract_lines(_contract(metadata))
    assert "    low -> high" in lines
    assert "      via low -> m -> high" in lines


def test_unknown_metadata_shapes_degrade_to_one_note_not_a_traceback():
    for metadata in (
        {},
        {"invalid_chains": "oops"},
        {"invalid_chains": [1, None]},
        {"invalid_chains": [{"chains": 3}]},
        {"invalid_dependencies": {"x": 1}},
        {"invalid_dependencies": [{"routes": [{"chain": 5}, 7]}]},
    ):
        lines = _contract_lines(_contract(metadata))
        assert lines[0].startswith("X "), metadata
        assert len(lines) >= 2, metadata
