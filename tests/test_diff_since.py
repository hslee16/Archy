"""`archy diff --since REF` (#905): the baseline is the project at a git ref, not a snapshot.

The repository is built here and every expectation is read off it by hand. A test
that depends on the history first asserts the history holds the case it is about.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_app import _load_graph_pair
from archy.diff_since import baseline_at_ref
from archy.gitcheckout import checkout_at
from archy.gitlog import changed_python_since
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

CLEAN_A = "from pkg import b\n"
CLEAN_B = "X = 1\n"
CYCLIC_B = "from pkg import a\nX = 1\n"


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def _git_out(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`pkg` with `a -> b` and no cycle, committed, then `b -> a` added in the working tree."""
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text(CLEAN_A)
    (root / "pkg" / "b.py").write_text(CLEAN_B)
    _commit(root, "base")
    (root / "pkg" / "b.py").write_text(CYCLIC_B)
    return root


def _diff_json(repo: Path, *args: str) -> dict:
    result = CliRunner().invoke(main, ["diff", str(repo), "--format", "json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def _cycle_members(payload: dict, side: str) -> list[list[str]]:
    return [sorted(c["modules"]) for c in payload["cycles"][side]]


def _tree_listing(repo: Path) -> list[str]:
    return sorted(str(p.relative_to(repo)) for p in repo.rglob("*") if ".git" not in p.parts)


def test_a_cycle_added_since_head_is_reported_with_no_snapshot(repo: Path):
    assert not (repo / ".archy").exists()  # no snapshot to read, by construction

    payload = _diff_json(repo, "--since", "HEAD")

    assert _cycle_members(payload, "added") == [["pkg.a", "pkg.b"]]
    assert _cycle_members(payload, "resolved") == []


def test_a_clean_sparse_checkout_does_not_compare_absent_files(tmp_path: Path):
    """#1623: `git archive` exports files this sparse checkout leaves out."""
    root = tmp_path / "sparse"
    (root / "pkg" / "sub").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("from pkg.sub import b\n")
    (root / "pkg" / "sub" / "__init__.py").write_text("")
    (root / "pkg" / "sub" / "b.py").write_text("from pkg import a\n")
    _commit(root, "cycle")

    git(root, "sparse-checkout", "set", "--no-cone", "/*", "!/pkg/sub/")
    assert not (root / "pkg" / "sub").exists()

    with checkout_at(root, "HEAD") as base:
        assert (base / "pkg" / "a.py").exists()
        assert not (base / "pkg" / "sub" / "b.py").exists()

    payload = _diff_json(root, "--since", "HEAD")
    assert _cycle_members(payload, "added") == []
    assert _cycle_members(payload, "resolved") == []
    assert payload["score_delta"]["overall"] == 0.0


def test_a_changed_submodule_contributes_its_files(tmp_path: Path):
    """#1625: a gitlink is one path to git, but its contents can change."""
    root = tmp_path / "repo"
    vendor = root / "vendor"
    vendor.mkdir(parents=True)
    init_git_repo(root)
    init_git_repo(vendor)
    (vendor / "s.py").write_text("X = 1\n")
    _commit(vendor, "vendor base")
    _commit(root, "gitlink")

    (vendor / "s.py").write_text("X = 2\n")
    dirty = changed_python_since(root, "HEAD")
    assert "vendor/s.py" in dirty.present

    _commit(vendor, "vendor change")
    bumped = changed_python_since(root, "HEAD")
    assert "vendor/s.py" in bumped.present


def test_the_baseline_is_the_ref_and_not_the_working_tree(repo: Path):
    """Committed cycle, then removed in the working tree: against HEAD it is resolved."""
    _commit(repo, "introduce the cycle")
    (repo / "pkg" / "b.py").write_text(CLEAN_B)

    payload = _diff_json(repo, "--since", "HEAD")

    assert _cycle_members(payload, "resolved") == [["pkg.a", "pkg.b"]]
    assert _cycle_members(payload, "added") == []


def test_since_names_the_commit_it_compares_against(repo: Path):
    """The cycle is committed, so the working tree equals HEAD and differs from HEAD~1."""
    _commit(repo, "introduce the cycle")

    assert _cycle_members(_diff_json(repo, "--since", "HEAD~1"), "added") == [["pkg.a", "pkg.b"]]
    at_head = _diff_json(repo, "--since", "HEAD")
    assert _cycle_members(at_head, "added") == []
    assert _cycle_members(at_head, "resolved") == []


def test_since_leaves_the_working_tree_and_index_as_they_were(repo: Path):
    listing = _tree_listing(repo)
    assert _git_out(repo, "status", "--porcelain").strip() == "M pkg/b.py"

    result = CliRunner().invoke(main, ["diff", str(repo), "--since", "HEAD"])

    assert result.exit_code == 0, result.output
    assert _tree_listing(repo) == listing
    assert (repo / "pkg" / "b.py").read_text() == CYCLIC_B
    # The edit the fixture made, unstaged, and nothing else.
    assert _git_out(repo, "status", "--porcelain").strip() == "M pkg/b.py"
    assert _git_out(repo, "worktree", "list").count("\n") == 1  # no worktree was registered


def test_a_ref_that_does_not_exist_is_refused_naming_it(repo: Path):
    result = CliRunner().invoke(main, ["diff", str(repo), "--since", "no-such-ref"])

    assert result.exit_code != 0
    assert "'no-such-ref' is not a git ref" in result.output


def test_a_project_outside_git_is_refused(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")

    result = CliRunner().invoke(main, ["diff", str(tmp_path), "--since", "HEAD"])

    assert result.exit_code != 0
    assert "is not inside a git repository" in result.output


def test_since_cannot_be_combined_with_a_stored_baseline(repo: Path):
    result = CliRunner().invoke(
        main, ["diff", str(repo), "--since", "HEAD", "--baseline", "b.json"]
    )

    assert result.exit_code != 0
    assert "--since reads the baseline from git" in result.output


def _strict(repo: Path, *extra: str):
    return CliRunner().invoke(main, ["diff", str(repo), "--since", "HEAD", "--strict", *extra])


def test_strict_against_a_ref_fails_on_a_cycle_the_ref_does_not_have(repo: Path):
    """The fixture's `b -> a` edge is uncommitted, so HEAD has no cycle and it is new."""
    result = _strict(repo, "--format", "json")

    assert result.exit_code == 1, result.output
    strict = json.loads(result.output)["strict"]
    assert strict["passed"] is False
    assert strict["baseline"] == "HEAD"  # the ref, not a file
    assert [sorted(f["modules"]) for f in strict["findings"]] == [["pkg.a", "pkg.b"]]


def test_strict_against_a_ref_carries_what_the_ref_already_has(repo: Path):
    """Commit the cycle, change nothing: HEAD records it, so it is carried, not new."""
    _commit(repo, "introduce the cycle")

    result = _strict(repo, "--format", "json")

    assert result.exit_code == 0, result.output
    strict = json.loads(result.output)["strict"]
    assert strict["passed"] is True
    assert strict["findings"] == []
    assert strict["carried_cycles"] == 1  # the fixture reaches the carried branch


def test_a_refused_ratchet_against_a_ref_says_to_pick_another_ref(tmp_path: Path):
    """A recorded layer violation whose rules are then deleted cannot be judged; the
    remedy must name a ref, not the baseline-file command that cannot help here."""
    root = tmp_path / "repo"
    for rel in ("app/__init__.py", "app/domain.py", "app/infra.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("from app import infra\n" if rel.endswith("domain.py") else "")
    (root / "archy.yaml").write_text(
        "layers:\n  domain:\n    modules: [app.domain]\n  infra:\n    modules: [app.infra]\n"
        "forbid:\n  - {from: domain, to: infra}\n"
    )
    init_git_repo(root)
    _commit(root, "base with a recorded violation")
    (root / "archy.yaml").unlink()

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--strict"])

    assert result.exit_code == 1, result.output
    assert "no archy.yaml was found" in result.output
    assert "--since <another ref> --strict" in result.output
    assert "archy snapshot" not in result.output


def test_the_temporary_checkout_is_gone_after_success_failure_and_an_interrupt(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    checkouts = tmp_path / "checkouts"
    checkouts.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(checkouts))

    with checkout_at(repo, "HEAD") as base:
        assert (base / "pkg" / "b.py").read_text() == CLEAN_B  # the ref, not the edit
        # One scratch directory, holding the project under the repository's own name (#1232).
        assert list(checkouts.iterdir()) == [base.parent.parent]
        assert base.name == repo.name
    assert not any(checkouts.iterdir())

    with pytest.raises(ValueError, match="no-such-ref"):
        baseline_at_ref(repo, "no-such-ref", _load_graph_pair, lambda _: {})
    assert not any(checkouts.iterdir())

    def interrupted(path: Path):
        assert list(checkouts.iterdir()) == [path.parent.parent]
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        baseline_at_ref(repo, "HEAD", interrupted, lambda _: {})
    assert not any(checkouts.iterdir())


def test_a_project_below_the_repository_root_is_found_in_the_checkout(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "app" / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "app" / "pkg" / "__init__.py").write_text("")
    (root / "app" / "pkg" / "a.py").write_text(CLEAN_A)
    (root / "app" / "pkg" / "b.py").write_text(CYCLIC_B)
    # A second project, outside `app/`, with a cycle of its own: a checkout read from
    # the repository root would see it and report it resolved.
    (root / "other").mkdir()
    (root / "other" / "__init__.py").write_text("")
    (root / "other" / "x.py").write_text("from other import y\n")
    (root / "other" / "y.py").write_text("from other import x\n")
    _commit(root, "base, with the cycles")

    payload = _diff_json(root / "app", "--since", "HEAD")

    # Same project on both sides: found at `app/` in the checkout, so nothing differs.
    assert _cycle_members(payload, "added") == []
    assert _cycle_members(payload, "resolved") == []


def _union_payload(wire: dict | None) -> dict:
    """A tool returning a union nests its payload under `result` on the wire."""
    assert wire is not None
    return wire["result"] if set(wire) == {"result"} else wire


def test_mcp_reports_the_same_diff(repo: Path):
    _content, wire = call_tool(create_server(), "archy_diff", {"path": str(repo), "since": "HEAD"})
    assert _cycle_members(_union_payload(wire), "added") == [["pkg.a", "pkg.b"]]


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"since": "no-such-ref"}, "'no-such-ref' is not a git ref"),
        ({"since": "HEAD", "baseline": "b.json"}, "cannot be combined"),
        ({"baseline": ""}, "`baseline` is empty"),
        ({"strict": True}, "strict=True needs `baseline`"),
        ({"strict": True, "baseline": ".archy/baseline.json"}, "`archy snapshot` overwrites"),
        ({"since": "HEAD", "strict_smells": True}, "applies to `strict=True`"),
    ],
)
def test_mcp_raises_for_a_wrong_argument(repo: Path, args: dict, said: str):
    """The caller has to change the call, so it is `isError`, as in the other tools (#1960)."""
    with pytest.raises(ToolError, match=re.escape(said)):
        call_tool(create_server(), "archy_diff", {"path": str(repo), **args})


def test_mcp_answers_in_band_before_the_first_commit(tmp_path: Path):
    """`HEAD` is the documented way to ask, so the call is not what is wrong (#1960)."""
    (tmp_path / "a.py").write_text("")
    git(tmp_path, "init", "-q")

    _content, wire = call_tool(
        create_server(), "archy_diff", {"path": str(tmp_path), "since": "HEAD"}
    )

    assert "has no commit yet" in _union_payload(wire)["error"]


def test_mcp_answers_in_band_outside_a_git_repository(tmp_path: Path):
    """Nothing is wrong with the call there, so it stays a result (#1960)."""
    (tmp_path / "a.py").write_text("")

    _content, wire = call_tool(
        create_server(), "archy_diff", {"path": str(tmp_path), "since": "HEAD"}
    )

    assert "is not inside a git repository" in _union_payload(wire)["error"]


def test_mcp_strict_against_a_ref_reports_the_new_cycle(repo: Path):
    _content, wire = call_tool(
        create_server(), "archy_diff", {"path": str(repo), "since": "HEAD", "strict": True}
    )
    strict = _union_payload(wire)["strict"]

    assert strict["passed"] is False
    assert strict["baseline"] == "HEAD"
    assert [sorted(f["modules"]) for f in strict["findings"]] == [["pkg.a", "pkg.b"]]


def _commit_case_pair(tmp_path: Path) -> Path:
    root = tmp_path / "case-repo"
    root.mkdir()
    init_git_repo(root)

    def _hash_object(content: bytes) -> str:
        proc = subprocess.run(
            ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
            input=content,
            check=True,
            capture_output=True,
        )
        return proc.stdout.decode().strip()

    blob_upper = _hash_object(b"VALUE = 'upper'\n")
    blob_lower = _hash_object(b"VALUE = 'lower'\n")
    for path, sha in (("pkg/Case.py", blob_upper), ("pkg/case.py", blob_lower)):
        subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "update-index",
                "--add",
                "--cacheinfo",
                f"100644,{sha},{path}",
            ],
            check=True,
            capture_output=True,
        )
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "add case-colliding files"],
        check=True,
        capture_output=True,
    )
    return root


def test_checkout_at_refuses_case_colliding_files_on_case_insensitive_fs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _commit_case_pair(tmp_path)
    monkeypatch.setattr("archy.gitcheckout._is_case_insensitive", lambda _dir: True)

    with (
        pytest.raises(ValueError, match="paths differ only in case") as exc_info,
        checkout_at(root, "HEAD"),
    ):
        pass

    message = str(exc_info.value)
    assert "pkg/Case.py" in message
    assert "pkg/case.py" in message


def test_diff_since_reports_case_collision_error_on_case_insensitive_fs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _commit_case_pair(tmp_path)
    monkeypatch.setattr("archy.gitcheckout._is_case_insensitive", lambda _dir: True)

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])

    assert result.exit_code == 2, result.output
    assert "paths differ only in case" in result.output


def test_a_ref_with_an_empty_tree_is_refused_in_one_line_not_a_traceback(tmp_path: Path):
    """#1371: `git archive` of an empty tree is not a readable tar; the base holds nothing."""
    root = tmp_path / "repo"
    root.mkdir()
    init_git_repo(root)
    git(root, "commit", "-q", "--allow-empty", "-m", "empty")
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("X = 1\n")
    _commit(root, "code")
    assert _git_out(root, "ls-tree", "-r", "HEAD~1").strip() == ""

    with (
        pytest.raises(ValueError, match="could not extract 'HEAD~1' from git: no readable"),
        checkout_at(root, "HEAD~1"),
    ):
        pass

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD~1"])

    assert result.exit_code == 2, result.output
    assert "no readable archive" in result.output
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
