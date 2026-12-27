"""MCP tool registration for archy_health.

archy:owns        register_archy_health
"""

from __future__ import annotations

from archy.mcp_compat import Server
from archy.mcp_payloads import HealthPayload
from archy.mcp_runs_health import run_health
from archy.mcp_tool_descriptions import ARCHY_HEALTH_DESCRIPTION
from archy.mcp_tools_common import _READ_ONLY_ANNOTATIONS, _project_dir


def register_archy_health(server: Server) -> None:
    @server.tool(
        name="archy_health",
        title="Per-function smells",
        annotations=_READ_ONLY_ANNOTATIONS,
        description=ARCHY_HEALTH_DESCRIPTION,
    )
    def archy_health(
        path: str,
        files: list[str] | None = None,
        include_tests: bool = False,
        since: str | None = None,
        churn: bool = False,
    ) -> HealthPayload:
        return run_health(
            _project_dir(path),
            files=tuple(files or ()),
            include_tests=include_tests,
            since=since,
            churn=churn,
        )
