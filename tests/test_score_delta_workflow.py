"""Exercise the health step's shell failure path before its base-report work."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/score-delta.yml"


@pytest.mark.parametrize("status", [0, 7])
def test_head_health_status_reaches_the_gate(tmp_path: Path, status: int) -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["score-delta"]["steps"]
    health = next(step for step in steps if step.get("id") == "health-delta")
    gate = next(
        step for step in steps if step.get("name") == "Require successful head health analysis"
    )
    assert health["continue-on-error"] is True
    assert "steps.health-delta.outcome == 'failure'" in gate["if"]
    assert gate["run"] == "exit 1"

    bash = shutil.which("bash")
    if os.name == "nt":
        bash = str(Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Git/bin/bash.exe")
    if not bash or not Path(bash).exists():
        pytest.skip("bash is required to exercise the workflow shell")
    (tmp_path / "score").mkdir()
    head_script = health["run"].split("# Only files", 1)[0]
    stub = f"uv() {{ printf '%s\\n' '{{}}'; return {status}; }}\n"
    result = subprocess.run(
        [bash, "-c", stub + head_script],
        env={**os.environ, "RUNNER_TEMP": tmp_path.as_posix(), "BASE_SHA": "base"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == status, result.stderr
    assert (tmp_path / "score/health_head.json").read_text().strip() == "{}"
