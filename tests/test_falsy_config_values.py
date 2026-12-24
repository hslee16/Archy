"""A falsy scalar is not an empty list, and a half-written `sdp:` is refused (#1591)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers import LayerConfigError, load_config
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check


def _config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "archy.yaml"
    path.write_text(text)
    return path


@pytest.mark.parametrize("key", ["exclude", "roots", "required"])
@pytest.mark.parametrize("value", ["false", "0", "{}", "''"])
def test_a_falsy_scalar_is_refused(tmp_path: Path, key: str, value: str):
    with pytest.raises(LayerConfigError, match=f"`{key}` must be a list"):
        load_config(_config(tmp_path, f"{key}: {value}\n"))


@pytest.mark.parametrize("key", ["exclude", "roots", "required"])
@pytest.mark.parametrize("value", ["", " []"])
def test_an_empty_key_is_still_an_empty_list(tmp_path: Path, key: str, value: str):
    assert getattr(load_config(_config(tmp_path, f"{key}:{value}\n")), key) == ()


@pytest.mark.parametrize("body", ["{mode: error}", "{tolerance: 0.5}"])
def test_sdp_settings_without_enabled_are_refused(tmp_path: Path, body: str):
    with pytest.raises(LayerConfigError, match="without `enabled`"):
        load_config(_config(tmp_path, f"sdp: {body}\n"))


@pytest.mark.parametrize("enabled", [True, False])
def test_both_surfaces_say_whether_sdp_ran(tmp_path: Path, enabled: bool):
    (tmp_path / "app.py").write_text("")
    _config(
        tmp_path, f"layers:\n  a: {{modules: [app]}}\nsdp: {{enabled: {str(enabled).lower()}}}\n"
    )

    cli = CliRunner().invoke(main, ["check", str(tmp_path), "--format", "json"])
    payload = run_check(tmp_path, config_path=None)

    assert isinstance(payload, CheckPayload)
    assert json.loads(cli.stdout)["sdp_enabled"] is enabled
    assert payload.model_dump()["sdp_enabled"] is enabled
