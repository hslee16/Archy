"""`bench/equivalence.py` (#895): function calls, scenario state, `--new` and `--canary`.

The stand-in package `fakecli` has `show`-style commands and functions in
`fakecli.runs`, each with an output known in advance. The command and the function
both build their answer from `fakecli.value.VALUE` ("one" at the base commit).
"""

from __future__ import annotations

import importlib
import inspect
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import equivalence as eq  # ty: ignore[unresolved-import]  (added to sys.path above)

REPO = Path(__file__).resolve().parent.parent

MAIN = """import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from fakecli.value import VALUE

command, *rest = sys.argv[1:]
if command == "show":
    print(VALUE)
elif command == "pid":
    print(os.getpid())
elif command == "mark":
    Path(rest[0], "mark.txt").write_text("marked by " + VALUE)
    print("ok")
elif command == "read":
    print(Path(rest[0], rest[1]).read_text(), end="")
elif command == "cache":
    cache = Path(rest[0], ".archy")
    print("warm" if cache.exists() else "cold")
    cache.mkdir(exist_ok=True)
else:
    sys.exit(2)
"""

RUNS = """from pathlib import Path

from pydantic import BaseModel, computed_field

from fakecli.value import VALUE


class Payload(BaseModel):
    value: str
    root: Path
    count: int
    error: str | None = None

    @computed_field
    @property
    def shout(self) -> str:
        return self.value.upper()


class Unresolved(BaseModel):
    nothing_resolved: bool


def run_show(path: Path, *, count: int = 1) -> Payload:
    assert isinstance(path, Path)
    return Payload(value=VALUE, root=path, count=count)


def run_list(path: Path) -> list[Payload]:
    return [run_show(path)]


def run_raises(path: Path) -> Payload:
    raise ValueError(f"{VALUE}: nothing at {path}")


def run_error_payload(path: Path) -> Payload:
    return Payload(value=VALUE, root=path, count=0, error="no config")


def run_unresolved(path: Path) -> Unresolved:
    return Unresolved(nothing_resolved=True)
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    package = root / "src" / "fakecli"
    package.mkdir(parents=True)
    (root / "corpus").mkdir()
    (root / "corpus" / "a.txt").write_text("x\n")
    (root / "outside.txt").write_text("outside\n")
    (package / "__init__.py").write_text("")
    (package / "__main__.py").write_text(MAIN)
    (package / "runs.py").write_text(RUNS)
    (package / "value.py").write_text('VALUE = "one"\n# unread\n')
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _command(name: str, *args: str, **extra: object) -> dict:
    return {"name": name, "corpus": "corpus", "args": list(args), **extra}


def _call(name: str, function: str, **kwargs: object) -> dict:
    return {
        "name": name,
        "corpus": "corpus",
        "call": f"fakecli.runs:{function}",
        "kwargs": {"path": "{corpus}", **kwargs},
    }


SHOW = _command("show", "show", "{corpus}")
CALL = _call("call", "run_show", count=3)
CANARY = eq.Canary(file="src/fakecli/value.py", find='"one"', replace='"two"')


Harness = Callable[..., int]


@pytest.fixture
def harness(repo: Path, tmp_path: Path) -> Harness:
    """`eq.main` on `repo` with the given scenario rows and extra arguments."""

    def run(rows: Sequence[object], *extra: str, canary: eq.Canary = eq.CANARY) -> int:
        path = tmp_path / "scenarios.json"
        path.write_text(json.dumps(list(rows)))
        argv = ["--base", "HEAD", "--module", "fakecli", "--scenarios", str(path), *extra]
        return eq.main(argv, root=repo, canary=canary)

    return run


def _compare(repo: Path, *rows: dict) -> list[eq.Outcome]:
    target = eq.Target(root=repo, base="HEAD", module="fakecli")
    return eq.compare(target, [eq.Scenario(**r) for r in rows])


def _set_value(repo: Path, value: str) -> None:
    (repo / "src" / "fakecli" / "value.py").write_text(f'VALUE = "{value}"\n# unread\n')


def test_a_call_is_compared_as_its_payloads_json(repo: Path):
    """`shout` is a computed field, so only the serialised form has it."""
    (outcome,) = _compare(repo, CALL)

    expected = {"value": "one", "root": "<CORPUS>", "count": 3, "error": None, "shout": "ONE"}
    assert json.loads(outcome.base.stdout) == expected
    assert outcome.base.stdout == outcome.new.stdout
    assert (outcome.kind, outcome.base.code, outcome.exercised) == ("call", 0, True)


def test_a_changed_payload_is_a_difference(harness: Harness, repo: Path, capsys):
    _set_value(repo, "two")

    assert harness([CALL]) == 1

    out = capsys.readouterr().out
    assert out.startswith("DIFFERENT call")
    assert '-  "value": "one",' in out
    assert '+  "value": "two",' in out


def test_a_list_of_payloads_is_serialised_with_their_fields(repo: Path):
    (outcome,) = _compare(repo, _call("list", "run_list"))

    (row,) = json.loads(outcome.base.stdout)
    assert (row["value"], row["shout"]) == ("one", "ONE")
    assert outcome.exercised


def test_a_raise_keeps_the_type_and_message_and_no_traceback(repo: Path):
    (_, outcome) = _compare(repo, CALL, _call("raises", "run_raises"))

    assert outcome.base.stderr == "ValueError: one: nothing at <CORPUS>\n"
    assert (outcome.base.code, outcome.exercised) == (2, False)


@pytest.mark.parametrize("function", ["run_raises", "run_error_payload", "run_unresolved"])
def test_calls_that_reach_no_result_never_report_a_match(harness: Harness, capsys, function: str):
    """Both sides answer identically, which would be a match if it counted."""
    assert harness([_call("empty", function)]) == 2

    captured = capsys.readouterr()
    assert "a match would prove nothing: empty" in captured.err
    assert "same" not in captured.out


def test_a_call_outside_the_module_under_comparison_is_refused(harness: Harness, capsys):
    kwargs = {"obj": "{corpus}"}
    row = {"name": "stdlib", "corpus": "corpus", "call": "json:dumps", "kwargs": kwargs}

    assert harness([CALL, row]) == 2

    assert "calls 'json:dumps', which is not in 'fakecli'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"name": "n", "corpus": "corpus"}, "exactly one of `args` and `call`"),
        ({**SHOW, "call": "fakecli.runs:run_show"}, "exactly one of `args` and `call`"),
        ({**SHOW, "kwargs": {"count": 1}}, "`kwargs` but no `call`"),
        ({**CALL, "kwarg": {}}, "Extra inputs are not permitted"),
        ("show", "Input should be"),
    ],
)
def test_a_malformed_scenario_is_refused(harness: Harness, capsys, row: object, reason: str):
    assert harness([row]) == 2

    assert reason in capsys.readouterr().err


def test_neither_side_sees_the_cache_the_other_wrote(repo: Path):
    first, second = _compare(
        repo,
        _command("once", "cache", "{corpus}"),
        _command("again", "cache", "{corpus}"),
    )

    for outcome in (first, second):
        assert (outcome.base.stdout, outcome.new.stdout) == ("cold\n", "cold\n")


def test_an_edit_does_not_accumulate_from_one_side_to_the_next(repo: Path):
    row = _command("append", "read", "{corpus}", "a.txt", append={"a.txt": "more\n"})

    (outcome,) = _compare(repo, row)

    assert (outcome.base.stdout, outcome.new.stdout) == ("x\nmore\n", "x\nmore\n")


def test_setup_runs_on_the_same_side_before_the_command(repo: Path):
    _set_value(repo, "two")
    row = _command("setup", "read", "{corpus}", "mark.txt", setup=[["mark", "{corpus}"]])

    (outcome,) = _compare(repo, row)

    assert outcome.base.stdout == "marked by one"
    assert outcome.new.stdout == "marked by two"


def test_a_failing_setup_step_leaves_the_scenario_not_exercised(repo: Path):
    """The command itself would succeed, so only the setup can be what stopped it."""
    row = _command("broken", "show", "{corpus}", setup=[["no-such-command", "{corpus}"]])

    (_, outcome) = _compare(repo, SHOW, row)

    assert (outcome.base.code, outcome.exercised) == (2, False)
    assert "one" not in outcome.base.stdout


@pytest.mark.parametrize("target", ["missing.txt", "../outside.txt"])
def test_an_append_that_is_not_a_file_under_the_corpus_is_refused(
    harness: Harness, repo: Path, capsys, target: str
):
    row = _command("bad", "show", "{corpus}", append={target: "more\n"})

    assert harness([row]) == 2

    assert f"{target!r} is not a file under the corpus" in capsys.readouterr().err
    assert (repo / "outside.txt").read_text() == "outside\n"


def test_the_reset_ignores_an_inherited_git_dir(repo: Path, tmp_path: Path, monkeypatch):
    """With `GIT_DIR` honoured, the clean would delete the victim's untracked file."""
    victim = tmp_path / "victim"
    victim.mkdir()
    init_git_repo(victim)
    (victim / "keep.txt").write_text("keep\n")
    (repo / "stale.txt").write_text("stale\n")
    monkeypatch.setenv("GIT_DIR", str(victim / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(victim))

    eq._reset(repo)

    assert (victim / "keep.txt").exists()
    assert not (repo / "stale.txt").exists()


def test_a_reset_that_fails_is_an_error_not_a_dirty_run(tmp_path: Path):
    with pytest.raises(RuntimeError, match="cannot reset"):
        eq._reset(tmp_path)


def test_a_signal_death_is_not_a_result():
    assert eq.is_error(eq.Capture(stdout="partial\n", stderr="", code=-9))


def test_a_failing_worktree_add_is_refused_without_a_traceback(
    harness: Harness, repo: Path, capsys
):
    """`.git/worktrees` as a file: the ref resolves and `git worktree add` then fails."""
    (repo / ".git" / "worktrees").write_text("")

    assert harness([SHOW]) == 2

    err = capsys.readouterr().err
    assert err.startswith("# refusing to compare: `git worktree add` of 'HEAD' failed")
    assert "Traceback" not in err


def test_new_compares_two_refs_and_not_the_working_tree(harness: Harness, repo: Path, capsys):
    _set_value(repo, "two")
    git(repo, "commit", "-q", "-am", "two")
    _set_value(repo, "three")

    code = harness([SHOW], "--base", "HEAD~1", "--new", "HEAD", "--json")

    (row,) = json.loads(capsys.readouterr().out)
    assert code == 1
    assert (row["base"]["stdout"], row["new"]["stdout"]) == ("one\n", "two\n")


def test_a_new_ref_that_is_not_a_commit_is_refused(harness: Harness, capsys):
    assert harness([SHOW], "--new", "no-such-ref") == 2

    assert "'no-such-ref' is not a commit" in capsys.readouterr().err


def test_the_canary_is_reported_by_commands_and_calls(harness: Harness, repo: Path, capsys):
    before = (repo / "src" / "fakecli" / "value.py").read_text()

    code = harness([SHOW, CALL], "--canary", "--json", canary=CANARY)

    captured = capsys.readouterr()
    assert code == 0
    assert [(r["name"], r["equal"]) for r in json.loads(captured.out)] == [
        ("show", False),
        ("call", False),
    ]
    assert "# canary reported" in captured.err
    assert (repo / "src" / "fakecli" / "value.py").read_text() == before


def test_a_change_already_in_the_tree_does_not_count_as_the_canary(
    harness: Harness, repo: Path, capsys
):
    """The tree differs from the base, and the canary edits a comment nothing reads."""
    _set_value(repo, "two")
    inert = eq.Canary(file="src/fakecli/value.py", find="# unread", replace="# still unread")

    assert harness([SHOW, CALL], "--canary", canary=inert) == 1

    assert "NOT reported by any call, cli scenario" in capsys.readouterr().err


def test_a_canary_only_commands_see_fails(harness: Harness, capsys):
    commands_only = eq.Canary(
        file="src/fakecli/__main__.py", find="print(VALUE)", replace="print(VALUE * 2)"
    )

    assert harness([SHOW, CALL], "--canary", canary=commands_only) == 1

    assert "NOT reported by any call scenario" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("find", "replace"),
    [('"absent"', '"two"'), ('"one"', '"one"'), ("e", "E")],
)
def test_a_canary_that_does_not_apply_exactly_once_is_refused(
    harness: Harness, capsys, find: str, replace: str
):
    canary = eq.Canary(file="src/fakecli/value.py", find=find, replace=replace)

    assert harness([SHOW], "--canary", canary=canary) == 2

    assert "the canary does not apply" in capsys.readouterr().err


def test_a_canary_over_output_that_already_varies_is_refused(harness: Harness, capsys):
    """A process id differs every run, so a difference after the edit would mean nothing."""
    rows = [SHOW, _command("pid", "pid", "{corpus}")]

    assert harness(rows, "--canary", canary=CANARY) == 2

    assert "proves nothing: ['pid']" in capsys.readouterr().err


def test_a_canary_run_where_nothing_reaches_a_result_is_refused(harness: Harness, capsys):
    rows = [_call("raises", "run_raises")]

    assert harness(rows, "--canary", canary=CANARY) == 2

    assert "a match would prove nothing: raises" in capsys.readouterr().err


def test_applying_the_canary_drops_the_bytecode_beside_it(repo: Path):
    cache = repo / "src" / "fakecli" / "__pycache__"
    cache.mkdir()
    (cache / "value.pyc").write_bytes(b"stale")

    eq._apply(CANARY, repo)

    assert not cache.exists()


def test_a_kind_whose_only_difference_was_not_exercised_is_missed():
    ok = eq.Capture(stdout="result\n", stderr="", code=0)
    err = eq.Capture(stdout="", stderr="no\n", code=2)
    outcomes = [
        eq.Outcome(name="a", kind="cli", base=ok, new=err),
        eq.Outcome(name="b", kind="call", base=err, new=ok),
    ]

    assert eq.missed_kinds(outcomes) == ["call"]


def test_archys_canary_applies_to_the_tree_as_it_is():
    text = (REPO / eq.CANARY.file).read_text()

    assert text.count(eq.CANARY.find) == 1
    assert eq.CANARY.replace != eq.CANARY.find


def test_every_catalogue_call_names_a_function_that_accepts_its_keywords():
    rows = json.loads(eq.DEFAULT_SCENARIOS.read_text())
    calls = [s for s in map(eq.Scenario.model_validate, rows) if s.call]

    assert calls
    for scenario in calls:
        module, _, name = scenario.call.partition(":")
        function = getattr(importlib.import_module(module), name)
        inspect.signature(function).bind(**scenario.kwargs)


def test_the_worktrees_of_a_canary_run_are_removed(harness: Harness, repo: Path):
    harness([SHOW], "--canary", "--new", "HEAD", canary=CANARY)

    listing = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True
    ).stdout
    assert listing.count("\n") == 1


@pytest.mark.parametrize("corpus", ["{victim}", "../../..", "corpus/../..", "corpus/link"])
def test_a_corpus_outside_the_checkout_is_refused_and_left_alone(
    repo: Path, harness: Harness, capsys, corpus: str
):
    """Absolute, climbing out, and a tracked symlink that points outside."""
    victim = repo.parent / "victim"
    victim.mkdir()
    (victim / "mine.txt").write_text("mine\n")
    (repo / "corpus" / "link").symlink_to(victim)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link")
    corpus = corpus.replace("{victim}", str(victim))
    row = _command("out", "show", "{corpus}", append={"mine.txt": "more\n"})

    assert harness([{**row, "corpus": corpus}]) == 2

    assert f"corpus {corpus!r} is not inside the checkout" in capsys.readouterr().err
    assert (victim / "mine.txt").read_text() == "mine\n"


@pytest.mark.parametrize(
    "row",
    [
        _command("args", "show"),
        _command("setup", "show", "{corpus}", setup=[["mark", "{corpus}"], ["mark", "."]]),
        {"name": "kwargs", "corpus": "corpus", "call": "fakecli.runs:run_show"},
    ],
    ids=["args", "setup", "kwargs"],
)
def test_a_scenario_that_does_not_name_the_corpus_is_refused(harness: Harness, capsys, row: dict):
    """Refused on loading, before any earlier `setup` command could run."""
    with pytest.raises(ValueError, match="needs \\{corpus\\} in `args` or `kwargs`"):
        eq.Scenario.model_validate(row)

    assert harness([row]) == 2

    assert "needs {corpus} in `args` or `kwargs`" in capsys.readouterr().err


def _staged(root: Path) -> list[str]:
    done = subprocess.run(
        ["git", "-C", str(root), "diff", "--cached", "--name-only"],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


@pytest.mark.parametrize("variable", ["GIT_INDEX_FILE", "GIT_DIR"])
def test_inherited_git_variables_leave_the_staged_changes_alone(
    repo: Path, harness: Harness, monkeypatch, variable: str
):
    """As inside a git hook. Honoured, `worktree add` rewrites the index named here."""
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    target = repo / ".git" / "index" if variable == "GIT_INDEX_FILE" else repo / ".git"
    monkeypatch.setenv(variable, str(target))

    assert harness([SHOW]) == 0

    monkeypatch.delenv(variable)
    assert _staged(repo) == ["staged.txt"]


def test_git_variables_do_not_reach_the_commands_under_comparison(monkeypatch):
    monkeypatch.setenv("GIT_INDEX_FILE", "/nowhere")

    assert not [k for k in eq._env(REPO) if k.startswith("GIT_")]


def test_a_canary_run_refuses_a_call_outside_the_module(harness: Harness, capsys):
    row = {"name": "stdlib", "corpus": "corpus", "call": "json:dumps", "kwargs": {"o": "{corpus}"}}

    assert harness([SHOW, CALL, row], "--canary", canary=CANARY) == 2

    assert "calls 'json:dumps', which is not in 'fakecli'" in capsys.readouterr().err


@pytest.mark.parametrize(
    "case", [(("--new", "HEAD"), True), (("--new", "HEAD~1"), False), ((), False)]
)
def test_comparing_a_commit_with_itself_is_said(
    repo: Path, harness: Harness, capsys, case: tuple[tuple[str, ...], bool]
):
    extra, said = case
    git(repo, "commit", "-q", "--allow-empty", "-m", "again")

    assert harness([SHOW], *extra) == 0

    assert ("are the same commit" in capsys.readouterr().err) is said


def test_the_catalogue_has_a_scenario_whose_corpus_gets_a_cycle():
    rows = [eq.Scenario.model_validate(r) for r in json.loads(eq.DEFAULT_SCENARIOS.read_text())]

    assert {s.kind for s in rows if s.append and "cycles with a cycle" in s.name} == {"cli", "call"}


def test_an_inherited_git_dir_does_not_choose_where_the_ref_is_looked_up(
    repo: Path, tmp_path: Path, harness: Harness, monkeypatch
):
    """The other repository has no commit, so honouring `GIT_DIR` refuses `HEAD`."""
    other = tmp_path / "other"
    other.mkdir()
    init_git_repo(other)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))

    assert harness([SHOW]) == 0
