"""`bench/equivalence.py` (#895): old versus new output, and the refusals that keep a
match from being empty.

A stand-in package (`fakecli`) in a throwaway git repository is the tool under
comparison, so every output is known in advance: `fakecli show DIR` prints its VALUE,
the DIR it was given and its own file path, and `fakecli boom` exits 2 with a usage
line. The base commit has VALUE "one"; the working tree can be edited to "two".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import equivalence as eq  # ty: ignore[unresolved-import]  (added to sys.path above)

MAIN = """import sys

VALUE = "one"
args = sys.argv[1:]
if args[:1] == ["boom"]:
    sys.stderr.write("usage: fakecli show DIR\\n")
    sys.exit(2)
if args[:1] == ["hash"]:
    print(hash("archy"))
    sys.exit(0)
if args[:1] == ["path"]:
    from pathlib import Path
    print(Path(args[1]) / args[2])
    sys.exit(0)
if args[:1] == ["warn"]:
    sys.stderr.write(f"{__file__}: warning {VALUE}\\n")
    print(f"result {args[1]}")
    sys.exit(0)
if args[:1] == ["cat"]:
    print(open(args[1] + "/a.txt").read(), end="")
    sys.exit(0)
print(f"{VALUE} {args[1]} {__file__}")
"""
SHOW = {"name": "show", "corpus": "corpus", "args": ["show", "{corpus}"]}
CAT = {"name": "cat", "corpus": "corpus", "args": ["cat", "{corpus}"]}
HASH = {"name": "hash", "corpus": "corpus", "args": ["hash", "{corpus}"]}
BOOM = {"name": "boom", "corpus": "corpus", "args": ["boom", "{corpus}"]}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "fakecli").mkdir(parents=True)
    (root / "corpus").mkdir()
    (root / "src" / "fakecli" / "__init__.py").write_text("")
    (root / "src" / "fakecli" / "__main__.py").write_text(MAIN)
    (root / "corpus" / "a.txt").write_text("x\n")
    (root / "src-other").mkdir()
    (root / "src-other" / "a.txt").write_text("x\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _scenarios(tmp_path: Path, *rows: dict) -> Path:
    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps(list(rows)))
    return path


def _edit(root: Path) -> None:
    main = root / "src" / "fakecli" / "__main__.py"
    main.write_text(main.read_text().replace('VALUE = "one"', 'VALUE = "two"'))


def _target(repo: Path) -> eq.Target:
    return eq.Target(root=repo, base="HEAD", module="fakecli")


def _run(repo: Path, scenarios: Path, *extra: str) -> int:
    return eq.main(
        ["--base", "HEAD", "--module", "fakecli", "--scenarios", str(scenarios), *extra], root=repo
    )


def test_an_unchanged_tree_matches_and_both_checkouts_are_normalised(repo: Path, tmp_path: Path):
    """The two sides print different file paths, so equal output means they were rewritten."""
    outcomes = eq.compare(_target(repo), [eq.Scenario(**SHOW)])

    (outcome,) = outcomes
    expected = "one <CORPUS> <SRC>/src/fakecli/__main__.py\n"
    assert outcome.base.stdout == expected
    assert outcome.new.stdout == expected
    # two replacements per side (checkout and corpus): a normaliser that did nothing
    # could not have made the two different checkout paths print the same
    assert outcome.base.replaced == 2
    assert outcome.new.replaced == 2
    assert outcome.equal
    assert outcome.exercised


@pytest.mark.parametrize("corpus", [".", "src", "src/fakecli", "corpus", "src-other"])
def test_source_warning_is_normalised_even_when_the_corpus_overlaps_source(repo: Path, corpus: str):
    scenario = eq.Scenario(name="warn", corpus=corpus, args=("warn", "{corpus}"))

    (outcome,) = eq.compare(_target(repo), [scenario])

    expected = f"<SRC>{os.sep}src{os.sep}fakecli{os.sep}__main__.py: warning one\n"
    assert outcome.base.stdout == outcome.new.stdout == "result <CORPUS>\n"
    assert outcome.base.stderr == expected
    assert outcome.new.stderr == expected
    assert outcome.equal
    assert outcome.exercised


@pytest.mark.parametrize(
    ("corpus", "relative"),
    [
        (".", "src/fakecli/__main__.py"),
        ("src", "fakecli/__main__.py"),
        ("src/fakecli", "__main__.py"),
    ],
)
def test_a_switch_from_input_path_to_source_path_is_a_difference(
    repo: Path, corpus: str, relative: str
):
    main = repo / "src" / "fakecli" / "__main__.py"
    main.write_text(main.read_text().replace("print(Path(args[1]) / args[2])", "print(__file__)"))
    scenario = eq.Scenario(name="path", corpus=corpus, args=("path", "{corpus}", relative))

    (outcome,) = eq.compare(_target(repo), [scenario])

    assert outcome.base.stdout == f"<CORPUS>{os.sep}{Path(relative)}\n"
    assert outcome.new.stdout == f"<SRC>{os.sep}src{os.sep}fakecli{os.sep}__main__.py\n"
    assert not outcome.equal


def test_a_changed_warning_is_still_reported_with_the_checkout_as_corpus(repo: Path):
    _edit(repo)
    scenario = eq.Scenario(name="warn", corpus=".", args=("warn", "{corpus}"))

    (outcome,) = eq.compare(_target(repo), [scenario])

    assert outcome.base.stdout == outcome.new.stdout == "result <CORPUS>\n"
    assert outcome.base.stderr.endswith(": warning one\n")
    assert outcome.new.stderr.endswith(": warning two\n")
    assert not outcome.equal


def test_the_canary_edit_is_reported_as_a_difference(repo: Path, tmp_path: Path, capsys):
    _edit(repo)

    code = _run(repo, _scenarios(tmp_path, SHOW))

    out = capsys.readouterr().out
    assert code == 1
    assert out.startswith("DIFFERENT")
    assert "-one <CORPUS>" in out
    assert "+two <CORPUS>" in out


def test_an_unchanged_tree_exits_zero_and_says_what_it_proves(repo: Path, tmp_path: Path, capsys):
    code = _run(repo, _scenarios(tmp_path, SHOW))

    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("same")
    assert "# 1 of 1 scenarios exercised the commands" in out
    assert "nothing about branches no scenario reaches" in out


def test_a_list_where_every_command_errors_is_refused(repo: Path, tmp_path: Path, capsys):
    """Both sides print the same usage line, which would match: the harness must not say so."""
    outcomes = eq.run_scenario(
        repo, eq.Scenario(**BOOM), "fakecli", {str(repo / "corpus"): eq.CORPUS_TOKEN}
    )
    assert outcomes.code == 2  # the fixture does reach the error branch

    code = _run(repo, _scenarios(tmp_path, BOOM))

    err = capsys.readouterr().err
    assert code == 2
    assert "refusing to compare" in err
    assert "a match would prove nothing: boom" in err


def test_one_error_among_working_scenarios_is_listed_not_exercised(
    repo: Path, tmp_path: Path, capsys
):
    code = _run(repo, _scenarios(tmp_path, SHOW, BOOM))

    out = capsys.readouterr().out
    assert code == 0
    assert "# 1 of 2 scenarios exercised the commands" in out
    assert "# not exercised (errors on the base side): boom" in out


def test_an_empty_scenario_list_is_refused(repo: Path, tmp_path: Path, capsys):
    assert _run(repo, _scenarios(tmp_path)) == 2
    assert "(none given)" in capsys.readouterr().err


def test_a_ref_that_is_not_a_commit_is_refused(repo: Path, tmp_path: Path, capsys):
    code = eq.main(
        [
            "--base",
            "no-such-ref",
            "--module",
            "fakecli",
            "--scenarios",
            str(_scenarios(tmp_path, SHOW)),
        ],
        root=repo,
    )

    assert code == 2
    assert "'no-such-ref' is not a commit" in capsys.readouterr().err


def test_a_module_that_does_not_come_from_the_given_tree_is_refused(
    repo: Path, tmp_path: Path, capsys
):
    """`json` is the standard library, so both sides would be the same code."""
    code = eq.main(
        ["--base", "HEAD", "--module", "json", "--scenarios", str(_scenarios(tmp_path, SHOW))],
        root=repo,
    )

    assert code == 2
    assert "does not resolve under" in capsys.readouterr().err


def test_the_base_checkout_is_removed_afterwards(repo: Path, tmp_path: Path):
    eq.compare(_target(repo), [eq.Scenario(**SHOW)])

    listing = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True
    ).stdout
    assert listing.count("\n") == 1


def test_json_output_carries_the_verdicts(repo: Path, tmp_path: Path, capsys):
    _edit(repo)

    code = _run(repo, _scenarios(tmp_path, SHOW), "--json")

    (row,) = json.loads(capsys.readouterr().out)
    assert code == 1
    assert (row["name"], row["equal"], row["exercised"]) == ("show", False, True)
    assert row["base"]["code"] == 0


def test_both_sides_read_the_corpus_from_the_base_checkout(repo: Path):
    """The working tree's corpus is edited, yet both sides print the committed bytes."""
    (repo / "corpus" / "a.txt").write_text("edited\n")

    (outcome,) = eq.compare(_target(repo), [eq.Scenario(**CAT)])

    assert outcome.base.stdout == "x\n"
    assert outcome.new.stdout == "x\n"


def test_an_exit_code_difference_alone_is_reported(repo: Path):
    base = eq.Capture(stdout="same\n", stderr="", code=0)
    new = eq.Capture(stdout="same\n", stderr="", code=1)

    outcome = eq.Outcome(name="n", base=base, new=new)

    assert not outcome.equal
    assert "exit code: base 0, new 1" in eq.render_report([outcome])


def test_a_stderr_difference_alone_is_reported():
    base = eq.Capture(stdout="same\n", stderr="old\n", code=0)
    new = eq.Capture(stdout="same\n", stderr="new\n", code=0)

    report = eq.render_report([eq.Outcome(name="n", base=base, new=new)])

    assert "-old" in report
    assert "+new" in report


@pytest.mark.parametrize(
    ("stdout", "code", "expected"),
    [
        ("result\n", 0, False),
        ("violations\n", 1, False),  # exit 1 is a finding, not a failure to run
        ("usage text\n", 2, True),
        ("", 0, True),  # nothing printed is not a result
        ("  \n", 0, True),
    ],
)
def test_what_counts_as_an_error(stdout: str, code: int, expected: bool):
    assert eq.is_error(eq.Capture(stdout=stdout, stderr="", code=code)) is expected


def test_a_longer_path_is_replaced_before_the_path_it_contains():
    """`/a` inside `/a/b` must not leave `A/b` behind: 3 replacements, `B/c A B`."""
    text, count = eq.normalise("/a/b/c /a /a/b", {"/a": "A", "/a/b": "B"})

    assert (text, count) == ("B/c A B", 3)


def test_the_pinned_seed_reaches_the_command(repo: Path):
    expected = subprocess.run(
        [sys.executable, "-c", 'print(hash("archy"))'],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONHASHSEED": "0"},
    ).stdout

    (outcome,) = eq.compare(_target(repo), [eq.Scenario(**HASH)])

    assert outcome.base.stdout == expected
    assert outcome.new.stdout == expected


def test_a_scenario_is_exercised_by_the_base_side_not_the_new_side():
    ok = eq.Capture(stdout="result\n", stderr="", code=0)
    err = eq.Capture(stdout="", stderr="usage\n", code=2)

    assert eq.Outcome(name="n", base=ok, new=err).exercised
    assert not eq.Outcome(name="n", base=err, new=ok).exercised


def test_a_module_found_through_the_ambient_path_outside_src_is_refused(
    repo: Path, tmp_path: Path, monkeypatch, capsys
):
    """`shadow` imports fine, from the repository root, which is not the tree's `src/`."""
    (repo / "shadow").mkdir()
    (repo / "shadow" / "__init__.py").write_text("")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "shadow")
    monkeypatch.setenv("PYTHONPATH", str(repo))

    code = eq.main(
        ["--base", "HEAD", "--module", "shadow", "--scenarios", str(_scenarios(tmp_path, SHOW))],
        root=repo,
    )

    assert code == 2
    assert "does not resolve under" in capsys.readouterr().err


def test_a_module_inside_the_tree_but_outside_its_src_dir_does_not_count(repo: Path, monkeypatch):
    """Checked on one tree directly: `shadow` is in `repo/` yet not in `repo/src/`."""
    (repo / "shadow").mkdir()
    (repo / "shadow" / "__init__.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", str(repo))

    assert eq._imported_from(repo, "shadow") is False
    assert eq._imported_from(repo, "fakecli") is True
