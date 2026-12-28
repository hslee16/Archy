"""`scan_args` reads the governing archy.yaml once (#669)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy import scan_config
from archy.graph import DEFAULT_MAX_MODULES
from archy.layers import LayerConfigError, load_config
from archy.scan_config import graph_kwargs, resolve_max_modules, scan_args


def _count_loads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    seen: list[Path] = []

    def counting(path: Path, *, scan_root: Path):
        seen.append(path)
        return load_config(path, scan_root=scan_root)

    monkeypatch.setattr(scan_config, "load_config", counting)
    return seen


def test_scan_args_loads_the_config_once_and_matches_the_two_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "archy.yaml").write_text("exclude: [vendor]\nmax_modules: 7\nlayers: {}\n")
    seen = _count_loads(monkeypatch)
    args = scan_args(tmp_path)
    assert len(seen) == 1
    assert args["max_modules"] == 7
    assert "vendor" in args["ignored_dirs"]
    # The old paired calls, as the answer to compare against.
    assert {k: v for k, v in args.items() if k != "max_modules"} == graph_kwargs(tmp_path)
    assert args["max_modules"] == resolve_max_modules(tmp_path)


def test_scan_args_without_config_is_the_default_guard(tmp_path: Path) -> None:
    assert scan_args(tmp_path) == {"max_modules": DEFAULT_MAX_MODULES}


def test_scan_args_malformed_config_raises(tmp_path: Path) -> None:
    (tmp_path / "archy.yaml").write_text("layers: [\n")
    with pytest.raises(LayerConfigError):
        scan_args(tmp_path)
