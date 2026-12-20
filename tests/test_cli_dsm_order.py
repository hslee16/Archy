"""Filtered DSMs keep their topological ordering and cell indices across hash seeds (#1595)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(("flag", "value"), [("--package", "pkg"), ("--focus", "pkg.hub")])
def test_dsm_topological_order_survives_hash_seed_changes(tmp_path: Path, flag: str, value: str):
    # Keep less than half the nodes, so a NetworkX subgraph can iterate its filter set.
    for i in range(16):
        (tmp_path / f"other{i}.py").touch()
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").touch()
    for name in "abcde":
        (pkg / f"{name}.py").write_text("import pkg.hub\n", encoding="utf-8")
    (pkg / "hub.py").touch()

    args = [sys.executable, "-m", "archy", "dsm", str(tmp_path), flag, value]
    outputs = [
        subprocess.check_output(
            [*args, "--group", "topological", "--format", "json"],
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        for seed in ("1", "2")
    ]
    ordering = json.loads(outputs[0])["ordering"]
    assert {"pkg.a", "pkg.e", "pkg.hub"} <= set(ordering)
    assert "other0" not in ordering
    assert outputs[0] == outputs[1]
