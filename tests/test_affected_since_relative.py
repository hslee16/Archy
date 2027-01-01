"""`affected --since` names a removed file once, however PATH is spelled (#1952)."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_affected_since
from tests.git_helpers import git, init_git_repo


def _renamed(tmp_path: Path) -> Path:
    root = tmp_path / "ren"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "foo.py").write_text("def f():\n    return 1\n")
    (root / "pkg" / "use.py").write_text("from pkg import foo\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "one")
    git(root, "mv", "pkg/foo.py", "pkg/foo2.py")
    (root / "pkg" / "use.py").write_text("from pkg import foo2\n")
    git(root, "commit", "-qam", "two")
    return root


@pytest.mark.parametrize(
    "spelled",  # where it is run, PATH as typed, and the removed file's name
    [
        (".", "ren", "ren/pkg/foo.py"),
        ("ren", ".", "pkg/foo.py"),
        ("ren/pkg", "..", "../pkg/foo.py"),
    ],
)
def test_a_removed_file_is_joined_to_the_path_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelled: tuple[str, str, str]
):
    cwd, path, named = spelled
    _renamed(tmp_path)
    monkeypatch.chdir(tmp_path / cwd)

    run = CliRunner().invoke(main, ["affected", path, "--since", "HEAD~1", "--json"])
    payload = json.loads(run.stdout)
    served = run_affected_since(
        Path(path), since="HEAD~1", depth=None, test_filter=None
    ).model_dump()

    for result in (payload, served):
        assert list(result["deleted"]) == [named]
        assert list(result["unresolved"]) == []
        assert set(result["changed"]) == {"pkg.foo2", "pkg.use"}


@pytest.mark.parametrize("path", ["ren", "./ren"])
@pytest.mark.parametrize("how", ["since", "typed"])
def test_a_hint_for_a_relative_path_joins_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, how: str
):
    root = _renamed(tmp_path)
    # On disk, near `pkg/use.py`, and left out of the graph, so it is only hinted.
    (root / "pkgg").mkdir()
    (root / "pkgg" / "use.py").write_text("")
    (root / "archy.yaml").write_text("exclude: [pkgg]\n")
    monkeypatch.chdir(tmp_path)
    args = ["--since", "HEAD"] if how == "since" else ["pkgg/use.py"]

    run = CliRunner().invoke(main, ["affected", path, *args, "--json"])

    hints = {h["ref"]: h["did_you_mean"] for h in json.loads(run.stdout)["unresolved_hints"]}
    assert hints == {"ren/pkgg/use.py": ["ren/pkg/use.py"]}
