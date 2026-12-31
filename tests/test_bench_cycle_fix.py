"""The harness of the cycle-fix study (#1262): its sample rule, what it reads from
`archy cycles` on a real repository, and the report's bars."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.affected_recall_helpers import IDENTITY, answer, git_in

# `bench/` is put on `sys.path` by the helpers imported above.
cf = importlib.import_module("cycle_fix")

TOP = "from pkg import a\n"
INSIDE = "def later():\n    from pkg import a\n\n    return a\n"


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-q", "-m", message)
    return git_in(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> dict[str, str]:
    """`src/pkg` where `a` and `b` import each other at the top, then three
    commits on `b`: the import moved into a function, the import removed, and a
    commit that names a cycle and deletes no import."""
    clone = tmp_path / "clones" / "demo"
    clone.mkdir(parents=True)
    git_in(clone, "init", "-q")
    made = {
        "cycle": _commit(
            clone,
            "start",
            {
                "src/pkg/__init__.py": "",
                "src/pkg/a.py": "import os\nfrom pkg import b\n",
                "src/pkg/b.py": TOP,
                "docs/notes.py": "import os\n",
            },
        )
    }
    made["tidy"] = _commit(clone, "tidy", {"src/pkg/a.py": "from pkg import b\n"})
    made["deferred"] = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": INSIDE})
    made["removed"] = _commit(clone, "break the Import Cycle", {"src/pkg/b.py": "X = 1\n"})
    made["no_import"] = _commit(clone, "circular import docs", {"src/pkg/b.py": "X = 2\n"})
    made["elsewhere"] = _commit(clone, "cyclic import", {"docs/notes.py": "X = 3\n"})
    project = {"name": "demo", "sha": made["elsewhere"], "src_dir": "src"}
    monkeypatch.setattr(cf, "CLONES", tmp_path / "clones")
    monkeypatch.setattr(cf, "projects", lambda: [project])
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps({"commits": {f"demo@{made['deferred']}": {"internal": 1}}}))
    monkeypatch.setattr(cf, "TRACE", trace)
    return made


def test_a_commit_is_matched_by_its_message_and_by_touching_the_source_directory(repo, tmp_path):
    """Three messages name a cycle and change `src`; "start" does not name one, and
    "cyclic import" changes only `docs`. Newest first."""
    found = cf.matching_commits(tmp_path / "clones" / "demo", repo["elsewhere"], "src")
    assert found == [repo["no_import"], repo["removed"], repo["deferred"]]
    others = cf.matching_commits(
        tmp_path / "clones" / "demo", repo["elsewhere"], "src", matching=False
    )
    assert others == [repo["tidy"]], "the first commit has no parent to compare with"


def test_deleted_import_lines_are_numbered_in_the_parent_and_relative_to_the_source(repo, tmp_path):
    clone = tmp_path / "clones" / "demo"
    assert cf.deleted_imports(clone, repo["deferred"], "src") == {"pkg/b.py": [1]}
    assert cf.deleted_imports(clone, repo["removed"], "src") == {"pkg/b.py": [2]}
    assert cf.deleted_imports(clone, repo["no_import"], "src") == {}
    assert cf.deleted_imports(clone, repo["elsewhere"], "src") == {}
    assert cf.deleted_imports(clone, repo["elsewhere"], ".") == {"docs/notes.py": [1]}


def test_an_import_like_line_deleted_from_a_file_that_is_not_python_does_not_count(repo, tmp_path):
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "notes", {"src/pkg/notes.txt": "import os\n"})
    gone = _commit(clone, "circular import", {"src/pkg/notes.txt": "nothing\n"})
    assert cf.deleted_imports(clone, gone, "src") == {}


def test_a_deleted_line_that_looks_like_a_file_header_is_read_as_a_line(repo, tmp_path):
    """The parent's line 2 is `-- a/x.py`, so the diff carries `--- a/x.py` between
    the two deleted imports."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "notes", {"src/pkg/n.py": "import os\n-- a/x.py\nimport sys\n"})
    gone = _commit(clone, "circular import", {"src/pkg/n.py": "X = 1\n"})
    assert cf.deleted_imports(clone, gone, "src") == {"pkg/n.py": [1, 3]}


@pytest.mark.parametrize(
    ("setting", "value"),
    [("diff.noprefix", "true"), ("diff.srcPrefix", "zz/"), ("diff.external", "false")],
)
def test_the_diff_is_read_the_same_whatever_the_clone_is_configured_to_print(
    repo, tmp_path, setting, value
):
    clone = tmp_path / "clones" / "demo"
    git_in(clone, "config", setting, value)
    assert cf.deleted_imports(clone, repo["removed"], "src") == {"pkg/b.py": [2]}


def test_a_file_whose_name_has_a_space_or_an_accent_is_read_by_its_name(repo, tmp_path):
    """git ends such a header with a tab, and quotes the second kind unless told not to."""
    clone = tmp_path / "clones" / "demo"
    names = ("src/pkg/my file.py", "src/pkg/caf\u00e9.py")
    _commit(clone, "odd names", dict.fromkeys(names, "import os\n"))
    gone = _commit(clone, "import cycle", dict.fromkeys(names, "X = 1\n"))
    assert cf.deleted_imports(clone, gone, "src") == {
        "pkg/my file.py": [1],
        "pkg/caf\u00e9.py": [1],
    }


def test_a_renamed_file_loses_only_the_import_lines_the_commit_took_out(repo, tmp_path):
    """`m.py` becomes `n.py` and loses the second of its three imports. Read as a
    deletion and an addition, all three would be deleted lines."""
    clone = tmp_path / "clones" / "demo"
    body = "import os\nimport sys\nimport json\n" + "".join(f"V{n} = {n}\n" for n in range(20))
    _commit(clone, "a module", {"src/pkg/m.py": body})
    git_in(clone, "mv", "src/pkg/m.py", "src/pkg/n.py")
    moved = _commit(clone, "circular import", {"src/pkg/n.py": body.replace("import sys\n", "")})
    assert cf.deleted_imports(clone, moved, "src") == {"pkg/m.py": [2]}


def test_one_line_replaced_in_each_of_two_files_keeps_each_import_with_its_file(repo, tmp_path):
    """A hunk of one line is printed without its length (`@@ -1 +1 @@`)."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "two", {"src/pkg/m.py": "import os\n", "src/pkg/n.py": "import sys\n"})
    gone = _commit(clone, "cyclic import", {"src/pkg/m.py": "X = 1\n", "src/pkg/n.py": "Y = 2\n"})
    assert cf.deleted_imports(clone, gone, "src") == {"pkg/m.py": [1], "pkg/n.py": [1]}


def test_a_merge_and_the_commits_it_brings_in_are_not_fix_commits(repo, tmp_path):
    """A merge that names a cycle and differs from its first parent under `src`,
    and the commit on its side branch, which names one too."""
    clone = tmp_path / "clones" / "demo"
    git_in(clone, "checkout", "-q", "-b", "side")
    _commit(clone, "circular import on the side", {"src/pkg/c.py": "X = 1\n"})
    git_in(clone, "checkout", "-q", "-")
    git_in(clone, "merge", "-q", "--no-ff", "-m", "merge the circular import work", "side")
    tip = git_in(clone, "rev-parse", "HEAD")
    assert git_in(clone, "rev-list", "--count", "--merges", tip) == "1"
    found = cf.matching_commits(clone, tip, "src")
    assert found == [repo["no_import"], repo["removed"], repo["deferred"]]


def _unit(name: str, lines: int) -> dict:
    return {"project": "demo", "commit": name, "deleted": {"m.py": list(range(1, lines + 1))}}


def test_each_focused_fix_gets_the_nearest_older_focused_commit_not_yet_taken(repo, monkeypatch):
    """Three fix commits, one of them wide (6 lines): two controls, each looked for
    from the fix's parent back. The wide candidate is passed over, and `o2`, taken
    for `f1`, is not given to `f3`."""
    fixes = [_unit("f1", 1), _unit("f2", 6), _unit("f3", 5)]
    others = [_unit("o1", 6), _unit("o2", 1), _unit("o3", 5), _unit("o4", 1)]
    tips = []

    def deleting(project, tip, *, matching):
        tips.append((tip, matching))
        return iter(fixes if matching else others)

    monkeypatch.setattr(cf, "_deleting", deleting)
    monkeypatch.setattr(cf, "_landed_once", lambda project, found: found)
    controls = [
        {**_unit("o2", 1), "control": True, "for": "f1"},
        {**_unit("o3", 5), "control": True, "for": "f3"},
    ]
    assert cf.sample() == [*fixes, *controls]
    assert tips == [(repo["elsewhere"], True), ("f1^", False), ("f3^", False)]


def test_the_sample_keeps_only_commits_that_delete_an_import_and_caps_each_project(
    repo, monkeypatch
):
    """Two fix commits. The one older commit that names no cycle and deletes an
    import is the control of the newer fix, and the older fix is left without."""
    removed = {"project": "demo", "commit": repo["removed"], "deleted": {"pkg/b.py": [2]}}
    deferred = {"project": "demo", "commit": repo["deferred"], "deleted": {"pkg/b.py": [1]}}
    tidy = {"project": "demo", "commit": repo["tidy"], "deleted": {"pkg/a.py": [1]}}
    control = {**tidy, "control": True, "for": repo["removed"]}
    assert cf.sample() == [removed, deferred, control]
    monkeypatch.setattr(cf, "PER_PROJECT", 1)
    assert cf.sample() == [removed, control]
    monkeypatch.setattr(cf, "FOCUSED_AT_MOST", 0)
    assert cf.sample() == [removed], "no focused fix commit, so no control"


def test_a_change_landed_twice_is_sampled_once_as_its_newer_commit(repo, tmp_path):
    """A fix, its revert, and the same fix again under the same subject line. The
    reland deletes the same line and is kept; the first landing is dropped, with
    the cap counted before that, so no older commit takes its place."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP})
    first = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": INSIDE})
    _commit(clone, "Revert the fix", {"src/pkg/b.py": TOP})
    again = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": INSIDE})
    project = {"name": "demo", "sha": again, "src_dir": "src"}
    listed = list(cf._deleting(project, again, matching=True))
    assert [unit["commit"] for unit in listed[:2]] == [again, first]
    kept = [unit["commit"] for unit in cf._landed_once(project, listed)]
    assert again in kept
    assert first not in kept
    assert repo["deferred"] not in kept, "the fixture's own fix has that subject and line too"
    assert repo["removed"] in kept, "another subject"


def test_only_the_same_subject_deleting_the_same_lines_is_a_change_landed_twice(
    repo, tmp_path, monkeypatch
):
    """Five fix commits delete an import from `b`: the fixture's `deferred` and
    `removed`, and `again`, `renamed` and `shifted` here. `renamed` deletes line 1
    as `deferred` does, under another subject. `shifted` has the subject of
    `deferred` and deletes line 2. Both are their own change, and so the sample
    has all five but `deferred`, which `again` lands a second time."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP})
    again = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": INSIDE})
    _commit(clone, "bring it back again", {"src/pkg/b.py": TOP})
    renamed = _commit(clone, "Defer the circular import", {"src/pkg/b.py": INSIDE})
    _commit(clone, "a line above", {"src/pkg/b.py": "import os\n" + TOP})
    shifted = _commit(clone, "Fix circular import in b", {"src/pkg/b.py": "import os\n" + INSIDE})
    project = {"name": "demo", "sha": shifted, "src_dir": "src"}
    monkeypatch.setattr(cf, "projects", lambda: [project])

    fixes = [unit for unit in cf.sample() if not unit.get("control")]

    assert [unit["commit"] for unit in fixes] == [shifted, renamed, again, repo["removed"]]
    assert [unit["deleted"] for unit in fixes[:3]] == [
        {"pkg/b.py": [2]},
        {"pkg/b.py": [1]},
        {"pkg/b.py": [1]},
    ]


def test_a_control_is_older_than_its_fix(repo, tmp_path, monkeypatch):
    """A commit after both fixes names no cycle and deletes an import. It is nearer
    the tip than `tidy` and is no control, because it is not before a fix."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "add", {"src/pkg/d.py": "import os\n"})
    late = _commit(clone, "tidy again", {"src/pkg/d.py": "X = 1\n"})
    monkeypatch.setattr(cf, "projects", lambda: [{"name": "demo", "sha": late, "src_dir": "src"}])
    assert cf.deleted_imports(clone, late, "src") == {"pkg/d.py": [1]}
    controls = [unit["commit"] for unit in cf.sample() if unit.get("control")]
    assert controls == [repo["tidy"]]


def test_what_a_row_keeps_cannot_be_changed_once_it_is_set():
    wanted = cf.Wanted(files=frozenset({"pkg/b.py"}))
    with pytest.raises(ValidationError):
        wanted.files = frozenset()
    assert wanted.files == {"pkg/b.py"}


def _measured(repo: dict[str, str], name: str, deleted: dict[str, list[int]]) -> dict:
    return cf.measure({"project": "demo", "commit": repo[name], "deleted": deleted}, IDENTITY)


def test_an_import_moved_into_a_function_is_detected_and_then_labelled(repo):
    """Real `archy cycles`: the parent's cycle has the deleted line as an edge, and
    the commit's cycle is still reported but can no longer fail at import time."""
    row = _measured(repo, "deferred", {"pkg/b.py": [1]})
    assert row["archy"] == IDENTITY
    assert row["control"] is False
    assert row["internal"] == 1, "read from the trace file, by the commit's key"
    kept = [edge["path"] for cycle in row["parent"]["cycles"] for edge in cycle["edges"]]
    assert kept == ["pkg/b.py"], "the edge that starts in a.py is not kept"
    assert [scan["status"] for scan in (row["parent"], row["child"])] == ["ok", "ok"]
    assert row["parent"]["cycles"][0]["import_time"] is True
    assert cf._hits(row) == [("pkg.b", "pkg.a")]
    assert row["child"]["cycles"][0]["import_time"] is False
    assert cf.outcome(row) == "labelled"
    assert cf.in_a_cycle(row)


def test_removing_an_import_archy_had_already_called_deferred_is_set_apart(repo):
    """Real `archy cycles`. The parent is the deferred commit, whose import sits on
    line 2 inside a function: reported, and already unable to fail at import time."""
    row = _measured(repo, "removed", {"pkg/b.py": [2]})
    assert cf._hits(row) == [("pkg.b", "pkg.a")]
    assert row["internal"] is None, "the trace file has no entry for this commit"
    assert row["parent"]["cycles"][0]["import_time"] is False
    assert row["child"]["cycles"] == []
    assert cf.outcome(row) == "parent_labelled"


def test_an_import_that_is_removed_is_detected_and_then_gone(repo, tmp_path):
    """Real `archy cycles`: the top-level import comes back, then goes."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP})
    repo["cut"] = _commit(clone, "circular import", {"src/pkg/b.py": "X = 1\n"})
    row = _measured(repo, "cut", {"pkg/b.py": [1]})
    assert cf._hits(row) == [("pkg.b", "pkg.a")]
    assert row["parent"]["cycles"][0]["import_time"] is True
    assert row["child"]["cycles"] == []
    assert cf.outcome(row) == "gone"


def test_an_import_moved_under_type_checking_is_gone_only_without_those_imports(repo, tmp_path):
    """Real `archy cycles`, with and without `--exclude-type-checking`."""
    clone = tmp_path / "clones" / "demo"
    typed = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from pkg import a\n"
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP})
    repo["typed"] = _commit(clone, "circular import", {"src/pkg/b.py": typed})
    unit = {
        "project": "demo",
        "commit": repo["typed"],
        "deleted": {"pkg/b.py": [1]},
        "control": True,
    }
    row = cf.measure(unit, IDENTITY)
    assert row["control"] is True
    assert len(row["child"]["cycles"]) == 1
    assert row["child_no_type_checking"]["cycles"] == []
    assert len(row["parent_no_type_checking"]["cycles"]) == 1
    assert cf.outcome(row) == "gone_without_type_checking"
    repo["untyped"] = _commit(clone, "import cycle", {"src/pkg/b.py": "X = 1\n"})
    after = _measured(repo, "untyped", {"pkg/b.py": [4]})
    assert cf._hits(after) == [("pkg.b", "pkg.a")]
    assert after["parent_no_type_checking"]["cycles"] == []
    assert cf.outcome(after) == "parent_type_checking_only"


@pytest.mark.parametrize(("code", "status"), [(2, "refused"), (1, "crashed"), (-9, "crashed")])
def test_a_scan_tells_a_refusal_from_a_crash(monkeypatch, tmp_path, code, status):
    monkeypatch.setattr(cf, "_archy", lambda *args: answer(code, err="Error: why"))
    assert cf.scan(tmp_path, cf.Wanted()) == {"status": status, "reason": "Error: why"}


def test_a_scan_that_passes_its_time_limit_is_a_result_of_its_own(monkeypatch, tmp_path):
    def slow(*args):
        raise subprocess.TimeoutExpired(args, 1800)

    monkeypatch.setattr(cf, "_archy", slow)
    assert cf.scan(tmp_path, cf.Wanted())["status"] == "timed_out"


def test_a_scan_of_a_directory_with_no_module_is_not_a_clean_scan(tmp_path):
    """Real `archy cycles`: it exits 0 with no cycle, which a clean tree does too."""
    assert cf.scan(tmp_path, cf.Wanted()) == {"status": "empty", "reason": cf.NOTHING_SCANNED}


def test_a_file_archy_could_not_parse_voids_the_scan_only_if_an_import_was_deleted_from_it(
    tmp_path,
):
    """Real `archy cycles` on `a` and `b` importing each other beside a file that
    does not parse. The scan without that file among the deleted-from ones prints
    an object, and the one of the clean tree a bare list."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from pkg import b\n")
    (pkg / "b.py").write_text(TOP)
    clean = cf.scan(tmp_path, cf.Wanted(files=frozenset({"pkg/b.py"})))
    assert clean["status"] == "ok"
    (pkg / "c.py").write_text("def (:\n")
    assert cf.scan(tmp_path, cf.Wanted(files=frozenset({"pkg/b.py"}))) == clean
    both = cf.Wanted(files=frozenset({"pkg/b.py", "pkg/c.py"}))
    assert cf.scan(tmp_path, both) == {"status": "unparsed", "reason": "pkg/c.py"}
    by_module = cf.scan(tmp_path, cf.Wanted(modules=frozenset({"pkg.a"})))
    assert [e["path"] for cycle in by_module["cycles"] for e in cycle["edges"]] == ["pkg/a.py"]
    assert [edge["path"] for cycle in clean["cycles"] for edge in cycle["edges"]] == ["pkg/b.py"]


RING = {
    "src/ring/__init__.py": "",
    "src/ring/a.py": "from ring import b\n",
    "src/ring/b.py": "from ring import a\nfrom ring import c\n",
    "src/ring/c.py": "from ring import a\n",
}
TYPED_B = (
    "from typing import TYPE_CHECKING\n\nfrom ring import c\n\n"
    "if TYPE_CHECKING:\n    from ring import a\n"
)


def test_inside_a_larger_cycle_a_move_under_type_checking_is_still_told_apart(repo, tmp_path):
    """Real `archy cycles`. `a -> b -> c -> a` keeps all three modules in one cycle
    whatever becomes of `b -> a`. Moving that import under `TYPE_CHECKING` is gone
    without those imports, and deleting it from there afterwards is a commit whose
    import archy had already set aside."""
    clone = tmp_path / "clones" / "demo"
    _commit(clone, "a ring", RING)
    repo["typed"] = _commit(clone, "circular import", {"src/ring/b.py": TYPED_B})
    row = _measured(repo, "typed", {"ring/b.py": [1]})
    assert cf._hits(row) == [("ring.b", "ring.a")]
    assert len(row["child_no_type_checking"]["cycles"][0]["modules"]) == 3
    assert cf.outcome(row) == "gone_without_type_checking"
    repo["untyped"] = _commit(clone, "import cycle", {"src/ring/b.py": "from ring import c\n"})
    after = _measured(repo, "untyped", {"ring/b.py": [6]})
    assert cf._hits(after) == [("ring.b", "ring.a")]
    assert len(after["parent_no_type_checking"]["cycles"][0]["modules"]) == 3
    assert cf.outcome(after) == "parent_type_checking_only"


def test_an_import_kept_in_a_file_the_commit_renames_is_still_followed(repo, tmp_path):
    """Real `archy cycles`. `b.py` becomes `b/__init__.py` and its import of `a`
    moves to the last line: the module and the import are the same, the path is
    not, and the edge is kept."""
    clone = tmp_path / "clones" / "demo"
    filler = "".join(f"V{n} = {n}\n" for n in range(20))
    _commit(clone, "bring the cycle back", {"src/pkg/b.py": TOP + filler})
    git_in(clone, "mv", "src/pkg/b.py", "src/pkg/b_init.py")
    (clone / "src/pkg/b").mkdir()
    git_in(clone, "mv", "src/pkg/b_init.py", "src/pkg/b/__init__.py")
    repo["renamed"] = _commit(clone, "import cycle", {"src/pkg/b/__init__.py": filler + TOP})
    assert cf.deleted_imports(clone, repo["renamed"], "src") == {"pkg/b.py": [1]}
    row = _measured(repo, "renamed", {"pkg/b.py": [1]})
    kept = [edge["path"] for cycle in row["child"]["cycles"] for edge in cycle["edges"]]
    assert kept == ["pkg/b/__init__.py"]
    assert cf.outcome(row) == "kept"


def test_a_deleted_line_that_was_no_edge_of_a_cycle_is_undetected(repo):
    """Line 1 of the deferred `b` is the `def`, not the import."""
    row = _measured(repo, "removed", {"pkg/b.py": [1]})
    assert cf._hits(row) == []
    assert cf.outcome(row) == "undetected"
    assert cf.in_a_cycle(row), "the file still starts an edge of the cycle"


def test_a_source_directory_missing_from_the_commit_is_unmeasured(repo, monkeypatch):
    project = {"name": "demo", "sha": repo["elsewhere"], "src_dir": "lib"}
    monkeypatch.setattr(cf, "projects", lambda: [project])
    row = _measured(repo, "removed", {"pkg/b.py": [2]})
    assert row["parent"] == {"status": "refused", "reason": "lib is not in this commit"}
    assert cf.outcome(row) == "unmeasured"


# --- the run -----------------------------------------------------------------------------


def _run_setup(monkeypatch, tmp_path: Path, unit_list: list[dict]) -> None:
    monkeypatch.setattr(cf, "STATE", tmp_path / "state")
    monkeypatch.setattr(cf, "units", lambda: unit_list)
    monkeypatch.setattr(cf, "archy_identity", lambda: IDENTITY)


def _ledger_rows(tmp_path: Path) -> list[dict]:
    lines = (tmp_path / "state" / "ledger.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


@pytest.mark.parametrize("crash", [RuntimeError("boom"), ValueError("bad"), OSError("gone")])
def test_a_run_records_each_commit_once_and_retries_only_the_ones_that_errored(
    monkeypatch, tmp_path, crash
):
    unit_list = [{"project": "p", "commit": c, "deleted": {}} for c in ("c1", "c2", "c3")]
    _run_setup(monkeypatch, tmp_path, unit_list)
    calls = []

    def measure(unit, identity):
        calls.append(unit["commit"])
        if unit["commit"] == "c2" and calls.count("c2") == 1:
            raise crash
        return {"archy": identity}

    monkeypatch.setattr(cf, "measure", measure)
    with pytest.raises(SystemExit) as first:
        cf.run()
    assert first.value.code == 1
    assert [row["status"] for row in _ledger_rows(tmp_path)] == ["ok", "error", "ok"]
    cf.run()
    assert calls == ["c1", "c2", "c3", "c2"]
    assert [row["status"] for row in _ledger_rows(tmp_path)] == ["ok", "error", "ok", "ok"]


def test_a_run_stops_at_a_row_another_archy_measured(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [{"project": "p", "commit": "c1", "deleted": {}}])
    monkeypatch.setattr(
        cf, "measure", lambda unit, identity: {"archy": {**identity, "commit": "x"}}
    )
    cf.run()
    with pytest.raises(SystemExit, match="another archy"):
        cf.run()


def test_a_run_stops_without_recording_when_archy_changes_under_it(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [{"project": "p", "commit": "c1", "deleted": {}}])
    seen = iter([IDENTITY, {**IDENTITY, "commit": "moved"}])
    monkeypatch.setattr(cf, "archy_identity", lambda: next(seen))
    monkeypatch.setattr(cf, "measure", lambda unit, identity: {"archy": identity})
    with pytest.raises(SystemExit, match="archy changed under the run"):
        cf.run()
    assert not (tmp_path / "state" / "ledger.jsonl").exists()


def _no_sample(error: BaseException):
    def units() -> list[dict]:
        raise error

    return units


def test_archy_is_looked_at_before_the_sample_is_read(monkeypatch, tmp_path):
    """A dirty checkout with no sample file is refused for the checkout."""
    _run_setup(monkeypatch, tmp_path, [])
    monkeypatch.setattr(cf, "units", _no_sample(FileNotFoundError("cycle_fix_sample.json")))
    monkeypatch.setattr(cf, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    with pytest.raises(SystemExit, match="clean checkout"):
        cf.run()


def test_an_interrupt_while_the_sample_is_read_exits_130(monkeypatch, tmp_path, capsys):
    _run_setup(monkeypatch, tmp_path, [])
    monkeypatch.setattr(cf, "units", _no_sample(KeyboardInterrupt()))
    with pytest.raises(SystemExit) as stopped:
        cf.run()
    assert stopped.value.code == 130
    assert "run the same command again to resume" in capsys.readouterr().err


def test_a_checkout_that_turns_dirty_under_the_run_is_a_change(monkeypatch, tmp_path):
    """Only the look that starts the run has to be a clean checkout on main."""
    _run_setup(monkeypatch, tmp_path, [{"project": "p", "commit": "c1", "deleted": {}}])
    seen = iter([IDENTITY, {**IDENTITY, "dirty": True}])
    monkeypatch.setattr(cf, "archy_identity", lambda: next(seen))
    monkeypatch.setattr(cf, "measure", lambda unit, identity: {"archy": identity})
    with pytest.raises(SystemExit, match="archy changed under the run at"):
        cf.run()


def test_a_run_refuses_an_archy_that_is_dirty_or_off_main(monkeypatch, tmp_path):
    _run_setup(monkeypatch, tmp_path, [])
    monkeypatch.setattr(cf, "archy_identity", lambda: {**IDENTITY, "dirty": True})
    with pytest.raises(SystemExit, match="clean checkout"):
        cf.run()


def test_an_interrupt_exits_130_and_keeps_what_was_recorded(monkeypatch, tmp_path):
    unit_list = [{"project": "p", "commit": c, "deleted": {}} for c in ("c1", "c2")]
    _run_setup(monkeypatch, tmp_path, unit_list)

    def measure(unit, identity):
        if unit["commit"] == "c2":
            raise KeyboardInterrupt
        return {"archy": identity}

    monkeypatch.setattr(cf, "measure", measure)
    with pytest.raises(SystemExit) as stopped:
        cf.run()
    assert stopped.value.code == 130
    assert [row["key"] for row in _ledger_rows(tmp_path)] == ["p@c1"]


# --- the stages --------------------------------------------------------------------------


def test_the_sample_stage_writes_the_rule_the_pins_and_the_commits(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "SAMPLE", tmp_path / "sample.json")
    cf._sample_stage()
    written = json.loads((tmp_path / "sample.json").read_text())
    assert (written["message"], written["per_project"]) == (cf.MESSAGE, cf.PER_PROJECT)
    assert written["pins"] == {"demo": repo["elsewhere"]}
    assert [unit["commit"] for unit in written["units"]] == [
        repo["removed"],
        repo["deferred"],
        repo["tidy"],
    ]
    assert cf.units() == written["units"]


@pytest.mark.parametrize("stage", ["sample", "run", "report"])
def test_main_runs_the_stage_it_is_given(monkeypatch, stage):
    ran = []
    monkeypatch.setattr(cf, "_sample_stage", lambda: ran.append("sample"))
    monkeypatch.setattr(cf, "run", lambda: ran.append("run"))
    monkeypatch.setattr(cf, "_report_stage", lambda: ran.append("report"))
    monkeypatch.setattr(sys, "argv", ["cycle_fix.py", stage])
    cf.main()
    assert ran == [stage]


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(cf.SAMPLE.read_text())


def test_the_committed_sample_has_the_fix_commits_the_pre_registration_counts(committed):
    """93 fix commits of 12 repositories, at most 20 each, every one deleting an
    import line; 69 delete five or fewer."""
    fixes = [unit for unit in committed["units"] if not unit.get("control")]
    per_project = Counter(unit["project"] for unit in fixes)
    assert (committed["message"], committed["per_project"]) == (cf.MESSAGE, cf.PER_PROJECT)
    assert (len(fixes), len(per_project), max(per_project.values())) == (93, 12, 20)
    assert all(unit["deleted"] and all(unit["deleted"].values()) for unit in fixes)
    assert sum(map(cf.focused, fixes)) == 69


def test_the_committed_sample_has_one_older_focused_control_for_each_focused_fix(committed):
    """69 controls, all focused, none of them also a fix commit, each named for a
    different focused fix commit of its own repository."""
    controls = [unit for unit in committed["units"] if unit.get("control")]
    fixes = {cf.key(unit) for unit in committed["units"] if not unit.get("control")}
    assert len(controls) == 69
    assert all(map(cf.focused, controls))
    assert len({cf.key(unit) for unit in committed["units"]}) == 162
    paired = {f"{unit['project']}@{unit['for']}" for unit in controls}
    assert len(paired) == 69
    assert paired <= fixes


def test_every_focused_fix_commit_has_a_label_and_forty_six_are_real_cycle_fixes(committed):
    """The labels were written from the messages, the diffs and the parents' files,
    before any scan."""
    fixes = [unit for unit in committed["units"] if not unit.get("control")]
    kinds = cf.labels()
    assert set(kinds) == {cf.key(unit) for unit in fixes if cf.focused(unit)}
    assert set(kinds.values()) <= set(cf.KINDS)
    assert Counter(kinds.values()) == {
        cf.REAL: 46,
        "preventive": 9,
        "not_a_cycle_fix": 6,
        "outside_scan": 4,
        "not_static": 2,
        "python2_implicit": 2,
    }


def test_a_label_says_whether_it_was_given_in_doubt_and_only_a_real_fix_can_be():
    """The doubt rule sends a doubtful commit to `cycle_fix`, so no other label
    carries doubt: 20 of the 46."""
    entries = json.loads(cf.LABELS.read_text()).values()
    assert all(isinstance(entry["doubt"], bool) and entry["why"] for entry in entries)
    kinds = cf.labels()
    assert Counter(kinds[name] for name in cf.doubted()) == {cf.REAL: 20}
