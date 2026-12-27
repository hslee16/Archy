"""`bench/mutmut_run.py`: the parts that decide what is mutated, copied and reported (#1388).

The mutmut run itself is not started here; it takes minutes and needs Python 3.12. What
can go quietly wrong without it is the name glob (a wrong one measures nothing and looks
clean), the copy (a file missing from it makes a test fail inside the copy), the
deselect list (a rotted entry deselects nothing) and the status tally.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutmut_run  # ty: ignore[unresolved-import]  (added to sys.path above)

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("path", "glob"),
    [
        ("src/archy/headers.py", "archy.headers.*"),
        ("src/archy/install/merge.py", "archy.install.merge.*"),
    ],
)
def test_a_module_path_becomes_the_mutmut_name_glob(path, glob):
    assert mutmut_run.module_glob(path) == glob


@pytest.mark.parametrize(
    "path", ["src/archy/__init__.py", "tests/test_x.py", "src/archy/notes.txt", "bench/mutate.py"]
)
def test_a_path_that_is_not_a_module_under_src_archy_is_refused(path):
    with pytest.raises(ValueError, match="not a module under src/archy"):
        mutmut_run.module_glob(path)


def test_the_deselect_file_gives_node_ids_without_comments_or_blanks(tmp_path):
    listing = tmp_path / "d.txt"
    listing.write_text("# why\n\ntests/a.py::test_one\n  tests/b.py::test_two  \n# end\n")
    assert mutmut_run.deselected(listing) == ["tests/a.py::test_one", "tests/b.py::test_two"]


def test_every_deselected_test_still_exists():
    """A renamed test would otherwise stay listed, deselect nothing, and fail the stats run."""
    ids = mutmut_run.deselected()
    assert ids, "the list is empty, so the stats run would fail inside mutmut's copy"
    for node in ids:
        file, _, name = node.partition("::")
        assert f"def {name.split('[')[0]}(" in (ROOT / file).read_text(encoding="utf-8"), node


def test_the_config_names_every_deselect_and_the_rest_of_the_repository():
    import tomli

    table = tomli.loads(mutmut_run.build_config(["docs", "action.yml"], ["tests/a.py::t"]))
    config = table["tool"]["mutmut"]
    assert config["source_paths"] == ["src/archy/"]
    assert config["also_copy"] == ["docs", "action.yml"]
    assert config["pytest_add_cli_args"] == ["--deselect=tests/a.py::t"]


def test_the_copy_holds_tracked_and_untracked_files_but_not_ignored_ones(tmp_path):
    repo, dest = tmp_path / "repo", tmp_path / "copy"
    (repo / "src" / "archy").mkdir(parents=True)
    dest.mkdir()
    init_git_repo(repo)
    (repo / ".gitignore").write_text("cache/\n")
    (repo / "src" / "archy" / "m.py").write_text("x = 1\n")
    (repo / "docs.md").write_text("tracked\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    (repo / "new.md").write_text("untracked\n")
    (repo / "cache").mkdir()
    (repo / "cache" / "big.bin").write_text("ignored\n")

    top = mutmut_run.copy_tree(repo, dest)

    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()) == [
        ".gitignore",
        "docs.md",
        "new.md",
        "src/archy/m.py",
    ]
    assert top == [".gitignore", "docs.md", "new.md"]


def test_the_copy_is_a_git_repository_with_a_head(tmp_path):
    (tmp_path / "a.txt").write_text("x\n")

    mutmut_run.commit_copy(tmp_path)

    head = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert head.returncode == 0, head.stderr


def test_the_tally_groups_mutants_by_status_and_ignores_other_lines():
    out = (
        "    archy.a.x_f__mutmut_1: killed\n"
        "    archy.a.x_f__mutmut_2: survived\n"
        "    archy.a.x_g__mutmut_1: timeout\n"
        "some banner: not a mutant\n"
        "    archy.a.x_g__mutmut_2: survived\n"
    )
    assert mutmut_run.tally(out, ["archy.a.*"]) == {
        "killed": ["archy.a.x_f__mutmut_1"],
        "survived": ["archy.a.x_f__mutmut_2", "archy.a.x_g__mutmut_2"],
        "timeout": ["archy.a.x_g__mutmut_1"],
    }


def test_the_tally_leaves_out_modules_that_were_not_asked_for():
    """mutmut lists every mutant of the package; the others are "not checked", not unmeasured."""
    out = "    archy.a.x_f__mutmut_1: killed\n    archy.ab.x_f__mutmut_1: not checked\n"
    assert mutmut_run.tally(out, ["archy.a.*"]) == {"killed": ["archy.a.x_f__mutmut_1"]}
