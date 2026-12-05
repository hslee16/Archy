"""The human-readable text of `archy affected` and `archy impact`, pinned (#1147).

Nothing else asserted the section layout (blank line, header, `  - item` per entry), so the
text renderers could be rewritten with every test green. The project is three modules,
read off by hand:

    pkg/a.py        x = 1
    pkg/b.py        from pkg import a
    tests/test_b.py from pkg import b

so `a` is imported by `b`, which `tests.test_b` imports; `tests.test_b` is imported by
nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n")
    (tmp_path / "pkg" / "b.py").write_text("from pkg import a\n")
    (tmp_path / "tests" / "test_b.py").write_text("from pkg import b\n")
    return tmp_path


def _text(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.stdout.rstrip("\n")


def test_affected_text_lists_tests_and_other_modules_in_their_own_sections(project: Path):
    assert _text("affected", str(project), "pkg/a.py") == "\n".join(
        [
            "# depth=5, 1 test(s), 1 module(s) affected by 1 changed module(s)",
            "",
            "Changed:",
            "  - pkg.a",
            "",
            "Tests to run:",
            "  - tests.test_b",
            "",
            "Other modules touched:",
            "  - pkg.b",
        ]
    )


def test_impact_text_lists_dependents_then_the_chain_that_reaches_each(project: Path):
    assert _text("impact", str(project), "--file", "pkg/a.py") == "\n".join(
        [
            "# 2 module(s) depend on 1 changed module(s)",
            "# propagation_cost: 0.750",
            "",
            "Changed:",
            "  - pkg.a",
            "",
            "Impacted (transitive dependents):",
            "  - pkg.b",
            "  - tests.test_b",
            "",
            "Why (shortest import path to a changed module):",
            "  - pkg.b -> pkg.a",
            "      pkg.b imports pkg.a  (line: 1)",
            "  - tests.test_b -> pkg.b -> pkg.a",
            "      tests.test_b imports pkg.b  (line: 1)",
            "      pkg.b imports pkg.a  (line: 1)",
        ]
    )


def test_impact_text_says_how_many_chains_were_left_out(project: Path):
    out = _text("impact", str(project), "--file", "pkg/a.py", "--max-chains", "1")

    assert out.endswith(
        "      pkg.b imports pkg.a  (line: 1)\n"
        "  # 1 more impacted module(s) not shown (raise --max-chains)."
    )


@pytest.mark.parametrize(
    "args", [("affected", "{p}", "pkg/orphan.py"), ("impact", "{p}", "--file", "pkg/orphan.py")]
)
def test_a_module_nothing_imports_gets_the_empty_caveat_after_a_blank_line(
    project: Path, args: tuple[str, ...]
):
    """No dependents: no `Tests to run` or `Impacted` section, only the caveat."""
    (project / "pkg" / "orphan.py").write_text("x = 1\n")
    lines = _text(*(a.replace("{p}", str(project)) for a in args)).splitlines()

    assert lines[-2] == ""
    assert lines[-1].startswith("# Empty means no statically resolvable import or call edge")
    assert not any(ln.startswith(("Tests to run", "Impacted", "Other modules")) for ln in lines)


def test_impact_json_matches_run_impact_keys_including_propagation_cost(project: Path):
    from archy.mcp_runs_graph import run_impact

    result = CliRunner().invoke(
        main, ["impact", str(project), "--file", "pkg/a.py", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    mcp_dump = run_impact(project, files=[Path("pkg/a.py")]).model_dump()

    assert set(payload) == set(mcp_dump) - {"co_changed"}
    assert payload["propagation_cost"] == pytest.approx(mcp_dump["propagation_cost"])
    assert payload["propagation_cost"] > 0
