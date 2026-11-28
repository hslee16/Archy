"""Which test files touch the MCP surface, and so must run on both SDK majors (#847).

CI's `mcp 2.x compatibility` job runs `pytest -m mcp_sdk`; `conftest.py` puts
that marker on every test in a file this module picks. It used to be a list of
files in `ci.yml`, and a tool-error test in a file nobody added to it failed on
2.x with CI green.
"""

from __future__ import annotations

import re
from pathlib import Path

# An import of the SDK or of archy's MCP modules, or the shared helpers that
# call a tool. Reading the source over-selects on a mention in a comment, which
# only costs seconds; missing a file costs an unnoticed break.
_MCP_SURFACE = re.compile(
    r"\barchy\.mcp"
    r"|\bfrom archy import [^\n(]*\bmcp"
    r"|\bfrom archy import \([^)]*\bmcp"
    r"|\bmcp_helpers\b"
    r"|\bcreate_server\b"
    r"|^\s*(?:from|import) mcp\b"
    r"""|\bimportorskip\(\s*["']mcp\b"""
    # Starting the server: `-m archy.cli mcp`, or `invoke(main, ["mcp"])`.
    r"""|(?:["']archy(?:\.cli)?["'],|\bmain,\s*\[)\s*["']mcp["']""",
    re.MULTILINE,
)


def uses_mcp_sdk(path: Path) -> bool:
    return path.name.startswith("test_mcp") or bool(
        _MCP_SURFACE.search(path.read_text(encoding="utf-8"))
    )
