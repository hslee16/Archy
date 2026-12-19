"""CONTRIBUTING's "run what CI runs" block lists every archy gate ci.yml runs (#769).

The block claims to be complete, and it drifted once: `archy contracts` became a
CI step (#691) and the guide never got it, so a contributor ran the documented
list green and failed CI on the step it did not mention.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _contributing_commands() -> set[str]:
    text = (REPO / "CONTRIBUTING.md").read_text(encoding="utf-8")
    block = re.search(r"```bash\n((?:uv run [^\n]*\n)+)```", text)
    assert block, "CONTRIBUTING.md lost its `uv run` command block"
    return {line.split("#")[0].strip() for line in block.group(1).splitlines()}


def _ci_archy_gates() -> set[str]:
    ci = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    direct = set(re.findall(r"run: (uv run archy [^\n]+)", ci))
    # The `check` and `cycles` steps go through the composite action.
    via_action = {
        "uv run archy cycles . --strict" if cmd == "cycles" else f"uv run archy {cmd} ."
        for cmd in re.findall(r"uses: \./\n\s+with:\n\s+command: (\w+)", ci)
    }
    return direct | via_action


def test_contributing_lists_every_archy_gate_ci_runs():
    gates = _ci_archy_gates()
    # The fixture must reach the thing: CI really runs these four archy gates.
    assert len(gates) >= 4, gates
    assert gates <= _contributing_commands(), sorted(gates - _contributing_commands())
