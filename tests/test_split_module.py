"""`bench/split_module.py` (#912): moves definitions, refuses a plan that loses or cycles."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import split_module  # ty: ignore[unresolved-import]  (added to sys.path above)

SOURCE = '''"""The original."""

from __future__ import annotations

import functools
import json
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

LIMIT = 3


# The suffix of a name; the collector and the models both use it.
def suffix(name):
    return name[-LIMIT:]


@functools.cache
def sep():
    return os.sep


class Model:
    def label(self):
        return suffix("abcdef")


def collect(path: Path):
    return json.dumps([Model().label(), sep()])
'''


def _package(tmp_path: Path, source: str = SOURCE) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "big.py").write_text(source)
    return tmp_path


def _spec(**modules: list[str]) -> dict:
    return {
        "source": "pkg/big.py",
        "modules": {m: {"docstring": f"The {m}.", "names": n} for m, n in modules.items()},
    }


def _split(tmp_path: Path) -> dict:
    spec = _spec(consts=["LIMIT", "suffix", "sep"], logic=["Model", "collect"])
    spec["facade"] = {"names": ["Model", "collect"]}
    return spec


def test_definitions_move_verbatim_with_their_comment_decorator_and_imports(
    tmp_path: Path,
) -> None:
    base = _package(tmp_path)
    split_module.write_plan(split_module.plan_split(_split(base), base))

    consts = (base / "pkg" / "consts.py").read_text()
    logic = (base / "pkg" / "logic.py").read_text()
    comment = "# The suffix of a name; the collector and the models both use it.\ndef suffix"
    assert comment in consts
    assert "@functools.cache\ndef sep" in consts
    assert "import os" in consts and "import json" not in consts
    assert "import json" in logic and "import os" not in logic
    assert "from pkg.consts import sep, suffix" in logic
    assert "if TYPE_CHECKING:\n    from pathlib import Path" in logic
    assert "TYPE_CHECKING" not in consts
    assert (base / "pkg" / "big.py").read_text().splitlines()[-1] == (
        "from pkg.logic import Model as Model, collect as collect"
    )


def test_the_split_package_still_runs_through_the_facade(tmp_path: Path) -> None:
    base = _package(tmp_path)
    split_module.write_plan(split_module.plan_split(_split(base), base))
    out = subprocess.run(
        [sys.executable, "-c", "import pkg.big as b; print(b.collect(None))"],
        cwd=base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.stdout.strip() == '["def", "/"]', out.stderr


def test_without_a_facade_the_source_is_removed(tmp_path: Path) -> None:
    base = _package(tmp_path)
    spec = _spec(consts=["LIMIT", "suffix", "sep"], logic=["Model", "collect"])
    split_module.write_plan(split_module.plan_split(spec, base))
    assert not (base / "pkg" / "big.py").exists()


def test_a_plan_that_makes_an_import_cycle_names_the_definitions(tmp_path: Path) -> None:
    """`suffix` is used by Model, `Model` by collect: Model apart from suffix is a cycle."""
    base = _package(tmp_path)
    spec = _spec(models=["Model", "LIMIT"], logic=["suffix", "sep", "collect"])
    with pytest.raises(split_module.SplitError, match="import cycle") as caught:
        split_module.plan_split(spec, base)
    assert "suffix" in str(caught.value) and "Model" in str(caught.value)
    assert not (base / "pkg" / "models.py").exists()


def test_the_same_plan_without_the_cycle_is_accepted(tmp_path: Path) -> None:
    """The control: the cycle test must fail for the cycle, not for something else."""
    base = _package(tmp_path)
    spec = _spec(models=["Model", "suffix", "LIMIT"], logic=["sep", "collect"])
    assert set(split_module.plan_split(spec, base).files) == {
        base / "pkg" / "models.py",
        base / "pkg" / "logic.py",
    }


def test_a_definition_left_out_of_the_spec_is_refused_by_name(tmp_path: Path) -> None:
    base = _package(tmp_path)
    spec = _spec(consts=["LIMIT", "suffix", "sep"], logic=["Model"])
    with pytest.raises(split_module.SplitError, match="unassigned: collect"):
        split_module.plan_split(spec, base)


def test_a_definition_assigned_twice_is_refused(tmp_path: Path) -> None:
    base = _package(tmp_path)
    spec = _spec(a=["LIMIT", "suffix", "sep", "Model"], b=["Model", "collect"])
    with pytest.raises(split_module.SplitError, match="'Model' is assigned to both a and b"):
        split_module.plan_split(spec, base)


def test_a_name_the_source_does_not_define_is_refused(tmp_path: Path) -> None:
    base = _package(tmp_path)
    spec = _spec(a=["LIMIT", "suffix", "sep", "Model", "collect", "ghost"])
    with pytest.raises(split_module.SplitError, match="'ghost' is not defined"):
        split_module.plan_split(spec, base)


def test_a_comment_between_definitions_would_be_lost_so_it_is_refused(tmp_path: Path) -> None:
    base = _package(tmp_path, SOURCE.replace("LIMIT = 3\n", "LIMIT = 3\n\n# A note for readers.\n"))
    spec = _spec(consts=["LIMIT", "suffix", "sep"], logic=["Model", "collect"])
    with pytest.raises(split_module.SplitError, match=r"would be lost.*A note for readers"):
        split_module.plan_split(spec, base)


def test_a_top_level_statement_that_is_not_a_definition_is_refused(tmp_path: Path) -> None:
    base = _package(tmp_path, SOURCE + '\nprint("side effect")\n')
    spec = _spec(consts=["LIMIT", "suffix", "sep"], logic=["Model", "collect"])
    with pytest.raises(split_module.SplitError, match="top-level Expr statement"):
        split_module.plan_split(spec, base)


def test_a_chained_assignment_cannot_be_split_across_modules(tmp_path: Path) -> None:
    base = _package(tmp_path, SOURCE + "\nA = B = 1\n")
    spec = _spec(x=["A", "LIMIT", "suffix", "sep", "Model", "collect"], y=["B"])
    with pytest.raises(split_module.SplitError, match="one statement"):
        split_module.plan_split(spec, base)


def test_a_facade_name_the_source_does_not_define_is_refused(tmp_path: Path) -> None:
    base = _package(tmp_path)
    spec = _split(base)
    spec["facade"] = {"names": ["ghost"]}
    with pytest.raises(split_module.SplitError, match="facade: 'ghost'"):
        split_module.plan_split(spec, base)


def test_a_line_missing_from_the_output_fails_the_proof(tmp_path: Path) -> None:
    base = _package(tmp_path)
    source = split_module._read_source(base / "pkg" / "big.py")
    plan = split_module.plan_split(_split(base), base)
    split_module._assert_nothing_lost(source, plan.files)  # the whole output passes
    dropped = {p: t.replace("    return name[-LIMIT:]\n", "") for p, t in plan.files.items()}
    assert dropped != plan.files
    with pytest.raises(split_module.SplitError, match=r"would lose: return name\[-LIMIT:\]"):
        split_module._assert_nothing_lost(source, dropped)


def test_dry_run_writes_nothing_and_a_refusal_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("tomllib")  # the spec file is TOML; the module is 3.11+
    base = _package(tmp_path)
    monkeypatch.chdir(base)
    spec = base / "spec.toml"
    spec.write_text(
        'source = "pkg/big.py"\n'
        '[modules.consts]\ndocstring = "c"\nnames = ["LIMIT", "suffix", "sep"]\n'
        '[modules.logic]\ndocstring = "l"\nnames = ["Model", "collect"]\n'
    )
    assert split_module.main(["--spec", str(spec), "--dry-run"]) == 0
    assert "would write" in capsys.readouterr().out
    assert not (base / "pkg" / "consts.py").exists()

    spec.write_text(spec.read_text().replace('"collect"', ""))
    assert split_module.main(["--spec", str(spec)]) == 1
    assert "refused: the spec leaves these definitions unassigned" in capsys.readouterr().err
    assert (base / "pkg" / "big.py").exists()
