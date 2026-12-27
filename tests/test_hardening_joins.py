"""Where the readers and writers that bypass a scan meet the same refusals."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from archy.contracts import ContractsConfigError, run_contracts
from archy.diff import write_snapshot
from archy.state_paths import UnsafeStatePathError, guard_output_link

pytestmark = pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")


def _package(root: Path) -> Path:
    package = root / "joined_pkg"
    package.mkdir(parents=True)
    for name in ("__init__.py", "a.py", "b.py"):
        (package / name).write_text("")
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = joined_pkg\n[importlinter:contract:x]\nname = x\n"
        "type = forbidden\nsource_modules = joined_pkg.a\nforbidden_modules = joined_pkg.b\n"
    )
    return package


@pytest.mark.parametrize("kind", ["link to a device", "pipe"])
@pytest.mark.parametrize("config", [".importlinter", "archy.yaml"])
def test_contracts_refuse_a_source_that_would_never_finish_reading(
    tmp_path: Path, kind: str, config: str
) -> None:
    pytest.importorskip("importlinter")
    project = tmp_path / "project"
    package = _package(project)
    if config == "archy.yaml":
        (project / ".importlinter").unlink()
        (project / "archy.yaml").write_text(
            "layers:\n  a: {modules: ['joined_pkg.a']}\n  b: {modules: ['joined_pkg.b']}\n"
            "forbid:\n  - {from: a, to: b}\n"
        )
    if kind == "link to a device":
        if not os.path.exists("/dev/zero"):
            pytest.skip("needs /dev/zero")
        (package / "c.py").symlink_to("/dev/zero")
    elif hasattr(os, "mkfifo"):
        os.mkfifo(package / "c.py")
    else:
        pytest.skip("needs mkfifo")

    with pytest.raises(ContractsConfigError, match="contracts not run"):
        run_contracts(project)


def test_contracts_do_not_quote_a_file_outside_the_project(tmp_path: Path) -> None:
    pytest.importorskip("importlinter")
    project = tmp_path / "project"
    package = _package(project)
    (tmp_path / "secret").write_text("SENTINEL not python\n")
    (package / "c.py").symlink_to(tmp_path / "secret")

    with pytest.raises(ContractsConfigError, match=r"c\.py") as caught:
        run_contracts(project)

    assert "SENTINEL" not in str(caught.value)


def test_a_link_leaving_the_output_directory_is_not_written(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("ORIGINAL")
    out = project / "archy-baseline.json"
    out.symlink_to(victim)

    with pytest.raises(UnsafeStatePathError):
        guard_output_link(out)
    with pytest.raises(UnsafeStatePathError):
        write_snapshot(None, out)  # ty: ignore[invalid-argument-type]

    assert victim.read_text() == "ORIGINAL"


def test_a_link_within_the_output_directory_is_written(tmp_path: Path) -> None:
    (tmp_path / "real.json").write_text("")
    (tmp_path / "link.json").symlink_to(tmp_path / "real.json")

    guard_output_link(tmp_path / "link.json")
