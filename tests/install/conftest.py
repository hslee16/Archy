"""Shared fixtures for the installer test layers.

The single monkeypatch surface for cross-OS simulation is :mod:`archy.install.paths`
(see docs/SPEC_INSTALL_TESTING.md, "Single path-resolution helper"). `simulate_os`
fakes the platform and every path root from one Linux runner, and `tokenize_path`
turns an absolute emitted path back into a `<HOME>` / `<APPDATA>` token string so
snapshots are stable regardless of tmp_path or the runner's real OS.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

from archy.install import base, paths

# The three OSes every adapter must pass detection/snapshot tests on.
PLATFORMS = ["linux", "darwin", "win32"]


class FakeOS(BaseModel):
    model_config = ConfigDict(frozen=True)

    platform: str
    home: Path
    appdata: Path | None
    local_appdata: Path | None

    def tokenize(self, path: Path) -> str:
        # Snapshots must stay stable across runners and tmp_path values, so the
        # volatile absolute roots are swapped for tokens and separators forced to
        # POSIX rather than baking OS-specific assertions into each test.
        text = str(path)
        roots = [
            (self.local_appdata, "<LOCALAPPDATA>"),
            (self.appdata, "<APPDATA>"),
            (self.home, "<HOME>"),
        ]
        for root, token in roots:
            if root is not None:
                text = text.replace(str(root), token)
        return text.replace("\\", "/")


@pytest.fixture
def simulate_os(monkeypatch, tmp_path):
    """Factory: fake an OS and its path roots under a tmp directory.

    All four `paths` accessors are patched here and nowhere else, so adapters
    that resolve via `paths.*` behave as if running on the requested platform.
    `shutil.which` is forced to miss for every client CLI so detection exercises
    the config probes, and to find `uvx`.
    Client directory overrides are cleared so a variable set on the machine
    cannot move paths off the fake home.
    """

    def _simulate(platform: str) -> FakeOS:
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        appdata: Path | None = None
        local_appdata: Path | None = None
        if platform == "win32":
            appdata = tmp_path / "AppData" / "Roaming"
            local_appdata = tmp_path / "AppData" / "Local"
            appdata.mkdir(parents=True, exist_ok=True)
            local_appdata.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(paths, "current_platform", lambda: platform)
        monkeypatch.setattr(paths, "home", lambda: home)
        monkeypatch.setattr(paths, "appdata", lambda: appdata)
        monkeypatch.setattr(paths, "local_appdata", lambda: local_appdata)
        # No client CLI is on PATH; `uvx`, the command install writes, is, so the
        # warning for a machine without it (#1883) is the business of its own test.
        monkeypatch.setattr(
            base.shutil,
            "which",
            lambda name: "/usr/bin/uvx" if name == base.MCP_COMMAND else None,
        )
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
        monkeypatch.delenv("COPILOT_HOME", raising=False)
        monkeypatch.delenv("GEMINI_CLI_HOME", raising=False)
        monkeypatch.delenv("CODEX_HOME", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        return FakeOS(platform=platform, home=home, appdata=appdata, local_appdata=local_appdata)

    return _simulate
