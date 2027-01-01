"""A file name that is not UTF-8 reaches the wire as an escape, not an error (#1947)."""

import subprocess
from pathlib import Path

import pytest
from pydantic import BaseModel

from archy.mcp import create_server
from archy.mcp_printable import serializable
from tests.mcp_helpers import call_tool


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    command = ["git", "-C", str(root), "-c", "user.email=a@b.c", "-c", "user.name=a", *args]
    return subprocess.run(command, input=stdin, capture_output=True, check=True).stdout


def _repo(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "one")
    blob = _git(root, "hash-object", "-w", "--stdin", stdin=b"y = 1\n").strip()
    # Straight into the index, so it works where the disk refuses the name.
    entry = b"100644 " + blob + b"\tpkg/caf\xe9.py\0"
    _git(root, "update-index", "-z", "--index-info", stdin=entry)
    _git(root, "commit", "-qm", "two")
    return root


def test_health_since_names_a_removed_non_utf8_file(tmp_path: Path):
    result = call_tool(
        create_server(), "archy_health", {"path": str(_repo(tmp_path)), "since": "HEAD"}
    )

    assert "pkg/caf\\\\udce9.py" in str(result)


class _Inner(BaseModel):
    names: tuple[str, ...]


class _Outer(BaseModel):
    inner: list[_Inner]
    by_name: dict[str, Path]


def test_every_container_is_escaped():
    bad = "caf\udce9"
    result = serializable(_Outer(inner=[_Inner(names=(bad, "ok"))], by_name={bad: Path(bad)}))

    assert isinstance(result, _Outer)
    result.model_dump_json()
    assert result.inner[0].names == ("caf\\udce9", "ok")
    assert result.by_name == {"caf\\udce9": Path("caf\\udce9")}


def test_an_encodable_result_is_returned_as_it_is():
    model = _Inner(names=("café",))

    assert serializable(model) is model


@pytest.mark.parametrize("value", ["caf\udce9", None])
def test_a_result_that_is_not_a_model_is_left_alone(value: str | None):
    assert serializable(value) is value
