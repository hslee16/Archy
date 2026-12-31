"""`action.yml` must treat its inputs as data, never as shell source (#607).

GitHub expands `${{ inputs.* }}` before bash parses a `run:` script, so an input
interpolated there is command execution for whoever controls the value. The
steps are exercised for real: the script is lifted out of the YAML and run under
bash with a fake `archy` on PATH that records its argv.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.git_helpers import git, init_git_repo

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="runs the action's bash scripts under a POSIX shell"
)

ROOT = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((ROOT / "action.yml").read_text())
STEPS = {step["name"]: step for step in ACTION["runs"]["steps"]}
RUN_STEP = next(s for n, s in STEPS.items() if n.startswith("Run archy"))
PYTHON_STEP = STEPS["Set up Python"]
COMMENT_STEP = STEPS["Post the score comment"]

# Every input the run step reads, with the defaults the action declares.
DEFAULTS = {
    "INPUT_COMMAND": "score",
    "INPUT_PATH": ".",
    "INPUT_STRICT": "true",
    "INPUT_STRICT_SMELLS": "false",
    "INPUT_STRICT_TOLERANCE": "0.02",
    "INPUT_RECORD": "false",
    "INPUT_COMPARE_TO": "",
    "INPUT_CONFIG": "",
    "INPUT_BASELINE": "archy-baseline.json",
    "INPUT_SINCE": "",
    "PR_BASE_SHA": "",
    "INPUT_HISTORY_BRANCH": "archy-history",
    "INPUT_HISTORY_LAST": "10",
    "INPUT_PYTHON_VERSION": "3.12",
    "ACTION_PATH": "/action",
    "RUNNER_TEMP_DIR": "/tmp/runner",
}


def _fake_bin(tmp_path: Path) -> Path:
    """A `bin/` with an `archy` and a `uv` that record their argv, one arg per line."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("archy", "uv"):
        script = bin_dir / tool
        script.write_text(f'#!/bin/bash\nprintf \'%s\\n\' "$@" >> "{tmp_path}/{tool}.argv"\n')
        script.chmod(0o755)
    # `gh` logs one call per line and fails when FAKE_GH_FAIL is set. `api user`
    # answers FAKE_GH_LOGIN, and is refused when that is unset, as an installation
    # token is. The comment listing answers the id in FAKE_GH_EXISTING_ID (nothing
    # when unset), or, with FAKE_GH_COMMENTS naming a JSON file, what the real jq
    # in FAKE_JQ selects from it with the filter the step passed.
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{tmp_path}/gh.calls"\n'
        '[[ -n "${FAKE_GH_FAIL:-}" ]] && exit 1\n'
        'if [[ "$*" == "api user"* ]]; then\n'
        '  [[ -n "${FAKE_GH_LOGIN:-}" ]] || exit 1\n'
        '  echo "$FAKE_GH_LOGIN"; exit 0\n'
        "fi\n"
        'if [[ "$*" == *--paginate* && -n "${FAKE_GH_COMMENTS:-}" ]]; then\n'
        '  while (( $# )); do [[ "$1" == --jq ]] && filter="$2"; shift; done\n'
        '  "$FAKE_JQ" -r "$filter" "$FAKE_GH_COMMENTS"; exit\n'
        "fi\n"
        '[[ "$*" == *--paginate* ]] && { echo "${FAKE_GH_EXISTING_ID:-}"; exit 0; }\n'
        '[[ -n "${FAKE_GH_FAIL_WRITE:-}" ]] && exit 1\n'
        "exit 0\n"
    )
    gh.chmod(0o755)
    return bin_dir


def _run(step: dict, tmp_path: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    full_env = {"PATH": f"{_fake_bin(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), **env}
    return subprocess.run(
        ["bash", "-c", step["run"]],
        env=full_env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )


def _argv(tmp_path: Path, tool: str) -> list[str]:
    path = tmp_path / f"{tool}.argv"
    return path.read_text().splitlines() if path.exists() else []


def test_no_input_expression_reaches_a_shell_script():
    # The structural invariant. Behaviour below proves the current script is
    # safe; this stops the next edit reintroducing `${{ inputs.x }}` in a `run:`.
    offenders = [
        name
        for name, step in STEPS.items()
        if "run" in step and re.search(r"\$\{\{\s*inputs\.", step["run"])
    ]
    assert offenders == []


def test_the_run_step_actually_reads_inputs_from_the_environment():
    # Guard the guard: the previous test passes trivially if the run step stops
    # taking inputs at all.
    assert set(DEFAULTS) <= set(RUN_STEP["env"])
    assert 'archy score "${args[@]}"' in RUN_STEP["run"]


@pytest.mark.parametrize(
    "field", ["INPUT_PATH", "INPUT_CONFIG", "INPUT_BASELINE", "INPUT_COMPARE_TO"]
)
def test_a_hostile_value_is_passed_as_one_argument_and_never_executed(tmp_path: Path, field: str):
    marker = tmp_path / "pwned"
    payload = f'x"; touch {marker}; echo "$(touch {marker})`touch {marker}`'
    env = {**DEFAULTS, field: payload}
    # Each field reaches argv only through its own command; `config` also needs `check`.
    env["INPUT_COMMAND"] = {
        "INPUT_PATH": "score",
        "INPUT_COMPARE_TO": "score",
        "INPUT_CONFIG": "check",
    }.get(field, "diff")
    if field == "INPUT_CONFIG":
        env["INPUT_PATH"] = "."
    result = _run(RUN_STEP, tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert not marker.exists(), "the payload was executed by the shell"
    # The whole payload, metacharacters and all, is a single argv entry.
    assert payload in _argv(tmp_path, "archy")


@pytest.mark.parametrize(
    "field", ["INPUT_PATH", "INPUT_CONFIG", "INPUT_BASELINE", "INPUT_COMPARE_TO"]
)
def test_a_value_starting_with_a_dash_is_refused_as_option_injection(tmp_path: Path, field: str):
    result = _run(RUN_STEP, tmp_path, {**DEFAULTS, field: "--out=/etc/passwd"})
    assert result.returncode == 2
    assert _argv(tmp_path, "archy") == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("INPUT_COMMAND", "score; id"),
        ("INPUT_STRICT", "yes"),
        ("INPUT_RECORD", "1"),
        ("INPUT_STRICT_TOLERANCE", "0.02; id"),
        ("INPUT_STRICT_TOLERANCE", "-1"),
        ("INPUT_HISTORY_BRANCH", "-delete"),
        ("INPUT_HISTORY_BRANCH", "main; id"),
        ("INPUT_HISTORY_LAST", "0"),
        ("INPUT_HISTORY_LAST", "5; id"),
    ],
)
def test_an_invalid_enumerated_input_is_refused_before_archy_runs(
    tmp_path: Path, field: str, value: str
):
    result = _run(RUN_STEP, tmp_path, {**DEFAULTS, field: value})
    assert result.returncode == 2
    assert _argv(tmp_path, "archy") == []


def test_compare_to_reports_to_the_job_summary_and_replaces_strict(tmp_path: Path):
    summary = tmp_path / "summary.md"
    env = {**DEFAULTS, "INPUT_COMPARE_TO": "origin/main", "GITHUB_STEP_SUMMARY": str(summary)}
    result = _run(RUN_STEP, tmp_path, env)
    assert result.returncode == 0, result.stderr
    # INPUT_STRICT is "true" here, and the report must not carry --strict.
    assert _argv(tmp_path, "archy") == [
        "score",
        ".",
        "--compare-to",
        "origin/main",
        "--format",
        "markdown",
    ]
    assert summary.exists()


def test_compare_to_with_record_is_refused_before_archy_runs(tmp_path: Path):
    env = {**DEFAULTS, "INPUT_COMPARE_TO": "origin/main", "INPUT_RECORD": "true"}
    result = _run(RUN_STEP, tmp_path, env)
    assert result.returncode == 2
    assert _argv(tmp_path, "archy") == []


COMMENT_ENV = {
    "GH_TOKEN": "t",
    "DEFAULT_TOKEN": "false",  # a token the caller passed; "true" is the workflow's own
    "PR_NUMBER": "7",
    "REPO": "owner/repo",
    "RUNNER_TEMP_DIR": "",  # set per test to a real directory
}


def _comment(
    tmp_path: Path, **overrides: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    runner = tmp_path / "runner"
    runner.mkdir(exist_ok=True)
    (runner / "archy-score-compare.md").write_text("the report\n")
    env = {**COMMENT_ENV, "RUNNER_TEMP_DIR": str(runner), **overrides}
    result = _run(COMMENT_STEP, tmp_path, env)
    calls = tmp_path / "gh.calls"
    return result, calls.read_text().splitlines() if calls.exists() else []


def test_the_comment_is_posted_once_when_none_exists(tmp_path: Path):
    result, calls = _comment(tmp_path)
    assert result.returncode == 0, result.stderr
    assert len(calls) == 3, calls
    assert calls[0] == "api user --jq .login"
    assert "--paginate repos/owner/repo/issues/7/comments" in calls[1]
    assert calls[2].startswith("api -X POST repos/owner/repo/issues/7/comments")
    body = (tmp_path / "runner" / "archy-score-comment.md").read_text()
    assert body.splitlines()[0] == "<!-- archy-score-compare -->"
    assert "the report" in body


def test_the_existing_comment_is_updated_in_place(tmp_path: Path):
    result, calls = _comment(tmp_path, FAKE_GH_EXISTING_ID="4242")
    assert result.returncode == 0, result.stderr
    assert len(calls) == 3, calls
    assert calls[2].startswith("api -X PATCH repos/owner/repo/issues/comments/4242")


MARKER = "<!-- archy-score-compare -->"
# The comments on the pull request. Three start with the marker and were written
# by an account a token could be (3 by a person, 4 by an App's bot, 5 by the
# Actions bot). The others must never be edited: a bot's comment with no body,
# a person who pasted the marker, and a bot that only quotes it.
COMMENTS = [
    {"id": 9, "user": {"login": "empty[bot]", "type": "Bot"}, "body": None},
    {"id": 1, "user": {"login": "alice", "type": "User"}, "body": f"{MARKER}\nmine"},
    {"id": 2, "user": {"login": "github-actions[bot]", "type": "Bot"}, "body": f"see {MARKER}"},
    {"id": 3, "user": {"login": "octo-dev", "type": "User"}, "body": f"{MARKER}\nreport"},
    {"id": 4, "user": {"login": "my-app[bot]", "type": "Bot"}, "body": f"{MARKER}\nreport"},
    {"id": 5, "user": {"login": "github-actions[bot]", "type": "Bot"}, "body": f"{MARKER}\nreport"},
    {"id": 6, "user": {"login": "octo_corp", "type": "User"}, "body": f"{MARKER}\nreport"},
]
requires_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")


def _comment_among(tmp_path: Path, comments: list[dict], login: str, default: bool = False) -> str:
    """Run the step against real comments, filtered by real jq; the write it made."""
    listing = tmp_path / "comments.json"
    listing.write_text(json.dumps(comments))
    env = {"FAKE_GH_COMMENTS": str(listing), "FAKE_JQ": str(shutil.which("jq"))}
    env["DEFAULT_TOKEN"] = "true" if default else "false"
    result, calls = _comment(tmp_path, FAKE_GH_LOGIN=login, **env)
    assert result.returncode == 0, result.stderr
    assert "::warning::" not in result.stdout, result.stdout
    # The default token is never asked who it is: it would only be refused.
    assert ("api user --jq .login" in calls) is not default, calls
    return calls[-1]


@requires_jq
def test_the_default_token_finds_only_the_actions_bot_s_comment(tmp_path: Path):
    # Comment 4, another bot's, comes first and is passed over. The login the
    # fake would answer is never asked for, so comment 3 is not taken either.
    write = _comment_among(tmp_path, COMMENTS, "octo-dev", default=True)
    assert write.startswith("api -X PATCH repos/owner/repo/issues/comments/5 ")


def test_the_step_is_told_whether_the_token_is_the_workflow_s_own():
    assert COMMENT_STEP["env"]["DEFAULT_TOKEN"] == "${{ inputs.token == github.token }}"


@requires_jq
def test_a_managed_user_s_login_with_an_underscore_finds_its_comment(tmp_path: Path):
    write = _comment_among(tmp_path, COMMENTS, "octo_corp")
    assert write.startswith("api -X PATCH repos/owner/repo/issues/comments/6 ")


@requires_jq
def test_a_personal_token_finds_the_comment_its_own_account_wrote(tmp_path: Path):
    # #1892: the author was pinned to github-actions[bot], so with a personal
    # token the earlier comment was never found and every push posted another.
    write = _comment_among(tmp_path, COMMENTS, "octo-dev")
    assert write.startswith("api -X PATCH repos/owner/repo/issues/comments/3 ")


@requires_jq
def test_an_installation_token_finds_the_comment_a_bot_wrote(tmp_path: Path):
    # No login: the token cannot name itself. Comment 4 is an App's, not the
    # Actions bot's, and comment 2 (a bot quoting the marker) is passed over.
    write = _comment_among(tmp_path, COMMENTS, "")
    assert write.startswith("api -X PATCH repos/owner/repo/issues/comments/4 ")


@requires_jq
def test_a_personal_token_never_edits_another_account_s_comment(tmp_path: Path):
    write = _comment_among(tmp_path, COMMENTS, "someone-else")
    assert write.startswith("api -X POST repos/owner/repo/issues/7/comments")


@requires_jq
def test_a_person_s_or_a_quoting_comment_is_never_edited(tmp_path: Path):
    write = _comment_among(tmp_path, COMMENTS[:3], "")
    assert write.startswith("api -X POST repos/owner/repo/issues/7/comments")


@requires_jq
def test_a_login_that_is_not_a_login_cannot_rewrite_the_filter(tmp_path: Path):
    # Were it pasted into the filter, this one would select every comment (id 1).
    write = _comment_among(tmp_path, COMMENTS, 'x" or true or "')
    assert write.startswith("api -X PATCH repos/owner/repo/issues/comments/4 ")


@pytest.mark.parametrize("pr", ["", "7; id", "abc"])
def test_no_comment_is_attempted_off_a_pull_request_event(tmp_path: Path, pr: str):
    result, calls = _comment(tmp_path, PR_NUMBER=pr)
    assert result.returncode == 0, result.stderr
    assert calls == []


def test_a_hostile_repository_is_refused_before_gh_runs(tmp_path: Path):
    result, calls = _comment(tmp_path, REPO="a/b; id")
    assert result.returncode == 2
    assert calls == []


def test_a_comment_that_cannot_be_written_warns_and_does_not_fail_the_job(tmp_path: Path):
    result, calls = _comment(tmp_path, FAKE_GH_FAIL="1")
    assert result.returncode == 0, result.stderr
    assert "::warning::" in result.stdout
    assert calls, "gh must have been tried, or the warning path was never reached"


@pytest.mark.parametrize("existing", ["", "4242"])
def test_a_write_that_fails_warns_and_does_not_fail_the_job(tmp_path: Path, existing: str):
    # The listing succeeds and only the POST or PATCH is refused (a fork PR's token).
    result, calls = _comment(tmp_path, FAKE_GH_FAIL_WRITE="1", FAKE_GH_EXISTING_ID=existing)
    assert result.returncode == 0, result.stderr
    assert "::warning::" in result.stdout
    assert len(calls) == 3, "the write must have been attempted"


def test_the_comment_step_runs_only_for_score_with_compare_to_and_comment_true():
    condition = COMMENT_STEP["if"]
    for needle in ("'score'", "compare-to", "comment == 'true'"):
        assert needle in condition


def test_valid_inputs_still_build_the_same_command(tmp_path: Path):
    # The fix must not change what a normal caller gets.
    env = {
        **DEFAULTS,
        "INPUT_PATH": "src",
        "INPUT_STRICT_TOLERANCE": "0.05",
        "INPUT_RECORD": "true",
    }
    assert _run(RUN_STEP, tmp_path, env).returncode == 0
    assert _argv(tmp_path, "archy") == [
        "score",
        "src",
        "--strict",
        "--strict-tolerance",
        "0.05",
        "--record",
    ]


@pytest.mark.parametrize("value", ["3.12; touch pwned", "--help", "3.12 && id", "$(id)"])
def test_a_hostile_python_version_is_refused_before_uv_runs(tmp_path: Path, value: str):
    result = _run(PYTHON_STEP, tmp_path, {"INPUT_PYTHON_VERSION": value})
    assert result.returncode == 2
    assert _argv(tmp_path, "uv") == []
    assert not (tmp_path / "pwned").exists()


def test_a_normal_python_version_reaches_uv(tmp_path: Path):
    assert _run(PYTHON_STEP, tmp_path, {"INPUT_PYTHON_VERSION": "3.12"}).returncode == 0
    assert _argv(tmp_path, "uv") == ["python", "install", "3.12"]


INSTALL_STEP = STEPS["Install archy"]


@pytest.mark.parametrize(
    ("ref", "package"),
    [("v1.2.3", "archy==1.2.3"), ("v1.2.3rc1", "archy==1.2.3rc1"), ("main", "/the/action")],
)
def test_archy_is_installed_on_the_python_that_was_asked_for(
    tmp_path: Path, ref: str, package: str
):
    """Without `--python`, uv picks its own interpreter, and the input decided nothing (#1890)."""
    env = {
        "INPUT_PYTHON_VERSION": "3.13",
        "ACTION_REF": ref,
        "ACTION_PATH": "/the/action",
        "GITHUB_PATH": str(tmp_path / "github_path"),
    }

    assert _run(INSTALL_STEP, tmp_path, env).returncode == 0
    assert _argv(tmp_path, "uv") == ["tool", "install", "--python", "3.13", package]


def test_the_install_step_reads_the_same_input_the_python_step_validated():
    assert INSTALL_STEP["env"]["INPUT_PYTHON_VERSION"] == "${{ inputs.python-version }}"
    assert PYTHON_STEP["env"]["INPUT_PYTHON_VERSION"] == "${{ inputs.python-version }}"
    names = list(STEPS)
    assert names.index("Set up Python") < names.index("Install archy")


def test_the_default_python_is_one_ci_runs_the_suite_on():
    """3.10 is past its end of life; `ci.yml` passes 3.12 to this action."""
    assert ACTION["inputs"]["python-version"]["default"] == "3.12"
    assert "| `python-version` | `3.12` | " in (ROOT / "docs" / "CI.md").read_text(encoding="utf-8")


def test_setup_uv_is_pinned_to_a_full_commit_sha():
    # A mutable tag runs whatever its owner moves it to, in every consumer's job.
    uses = STEPS["Install uv"]["uses"]
    assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", uses), uses


def test_the_env_names_cover_every_input_the_script_reads():
    # A name the script reads but the step never sets would be empty at run time.
    read = set(re.findall(r"\bINPUT_[A-Z_]+\b", RUN_STEP["run"]))
    assert read <= set(RUN_STEP["env"])


def test_the_history_command_runs_the_script_with_validated_arguments(tmp_path: Path):
    env = {**DEFAULTS, "INPUT_COMMAND": "history", "INPUT_RECORD": "true", "INPUT_PATH": "src"}
    assert _run(RUN_STEP, tmp_path, env).returncode == 0
    assert _argv(tmp_path, "uv") == [
        "run",
        "--no-project",
        "--python",
        "3.12",
        "python",
        "/action/scripts/archy_history.py",
        "--project",
        "src",
        "--branch",
        "archy-history",
        "--last",
        "10",
        "--html-out",
        "/tmp/runner/archy-trend.html",
        "--record",
    ]


def test_the_history_command_does_not_record_unless_asked(tmp_path: Path):
    env = {**DEFAULTS, "INPUT_COMMAND": "history", "INPUT_RECORD": "false"}
    assert _run(RUN_STEP, tmp_path, env).returncode == 0
    assert "--record" not in _argv(tmp_path, "uv")


def test_the_token_reaches_only_the_history_command():
    # An expression, not a literal: any other command gets an empty token.
    token = RUN_STEP["env"]["ARCHY_HISTORY_TOKEN"]
    assert "inputs.command == 'history'" in token
    assert "inputs.token" in token


def test_the_trend_artifact_step_is_pinned_and_history_only():
    step = STEPS["Upload the score trend"]
    assert step["if"] == "inputs.command == 'history'"
    assert re.fullmatch(r"actions/upload-artifact@[0-9a-f]{40}", step["uses"]), step["uses"]


@pytest.mark.parametrize(
    ("command", "annotates"),
    [("check", True), ("diff", True), ("score", False), ("cycles", False)],
)
def test_check_and_diff_ask_for_pr_annotations_and_the_others_do_not(
    tmp_path: Path, command: str, annotates: bool
):
    result = _run(RUN_STEP, tmp_path, {**DEFAULTS, "INPUT_COMMAND": command})

    assert result.returncode == 0, result.stderr
    argv = _argv(tmp_path, "archy")
    assert argv[0] == command
    # `--format github` goes last, after every user-controlled value, as one flag and one value.
    assert (argv[-2:] == ["--format", "github"]) is annotates
    assert ("github" in argv) is annotates


@pytest.mark.parametrize(
    ("strict", "smells", "passes_flag"),
    [("true", "true", True), ("true", "false", False), ("false", "true", False)],
)
def test_diff_passes_strict_smells_only_with_strict_and_the_input(
    tmp_path: Path, strict: str, smells: str, passes_flag: bool
):
    env = {
        **DEFAULTS,
        "INPUT_COMMAND": "diff",
        "INPUT_STRICT": strict,
        "INPUT_STRICT_SMELLS": smells,
    }
    result = _run(RUN_STEP, tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert ("--strict-smells" in _argv(tmp_path, "archy")) is passes_flag


def test_a_strict_smells_value_other_than_a_boolean_is_refused(tmp_path: Path):
    result = _run(RUN_STEP, tmp_path, {**DEFAULTS, "INPUT_STRICT_SMELLS": "yes; id"})
    assert result.returncode == 2
    assert _argv(tmp_path, "archy") == []


def _head(repo: Path) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def _commit_file(repo: Path, name: str, message: str) -> str:
    """Write an empty `name`, commit it, and return the new HEAD."""
    (repo / name).write_text("")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return _head(repo)


def _clone(repo: Path, dest: Path, *extra: str) -> Path:
    subprocess.run(
        ["git", "clone", "-q", *extra, "--branch", "feature", f"file://{repo}", str(dest)],
        check=True,
        capture_output=True,
    )
    return dest


def _pull_request(tmp_path: Path) -> tuple[Path, str, str]:
    """A repo with a base commit and a branch commit; returns (repo, base sha, branch sha)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    init_git_repo(repo)
    base = _commit_file(repo, "a.py", "base")
    git(repo, "checkout", "-q", "-b", "feature")
    return repo, base, _commit_file(repo, "b.py", "feature")


def _diff_env(repo: Path, **extra: str) -> dict[str, str]:
    return {**DEFAULTS, "INPUT_COMMAND": "diff", "INPUT_PATH": str(repo), **extra}


requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@requires_git
def test_a_pull_request_with_no_baseline_file_compares_against_the_merge_base(tmp_path: Path):
    repo, base, _ = _pull_request(tmp_path)
    git(repo, "checkout", "-q", "-b", "moved", base)
    tip = _commit_file(repo, "c.py", "the base branch moved on")
    git(repo, "checkout", "-q", "feature")
    assert tip != base, "the fixture needs a base branch that moved past the merge base"

    result = _run(RUN_STEP, tmp_path, _diff_env(repo, PR_BASE_SHA=tip))

    assert result.returncode == 0, result.stderr
    argv = _argv(tmp_path, "archy")
    assert argv[argv.index("--since") + 1] == base
    assert "--baseline" not in argv


@requires_git
def test_a_baseline_file_that_exists_still_wins_on_a_pull_request(tmp_path: Path):
    repo, base, _ = _pull_request(tmp_path)
    (tmp_path / "archy-baseline.json").write_text("{}")

    result = _run(RUN_STEP, tmp_path, _diff_env(repo, PR_BASE_SHA=base))

    assert result.returncode == 0, result.stderr
    argv = _argv(tmp_path, "archy")
    assert "--baseline" in argv
    assert "--since" not in argv


@requires_git
def test_an_explicit_since_replaces_the_baseline(tmp_path: Path):
    repo, _, _ = _pull_request(tmp_path)
    (tmp_path / "archy-baseline.json").write_text("{}")

    result = _run(RUN_STEP, tmp_path, _diff_env(repo, INPUT_SINCE="origin/main"))

    assert result.returncode == 0, result.stderr
    argv = _argv(tmp_path, "archy")
    assert argv[argv.index("--since") + 1] == "origin/main"
    assert "--baseline" not in argv


@requires_git
def test_a_shallow_checkout_is_refused_with_the_fetch_depth_line(tmp_path: Path):
    repo, base, _ = _pull_request(tmp_path)
    clone = _clone(repo, tmp_path / "clone", "--depth", "1")

    result = _run(RUN_STEP, tmp_path, _diff_env(clone, PR_BASE_SHA=base))

    assert result.returncode == 2
    assert "fetch-depth: 0" in result.stderr
    assert _argv(tmp_path, "archy") == []


@requires_git
def test_a_full_clone_resolves_the_merge_base(tmp_path: Path):
    """The control for the shallow refusal: the same call on a full clone succeeds."""
    repo, base, _ = _pull_request(tmp_path)
    clone = _clone(repo, tmp_path / "clone")

    result = _run(RUN_STEP, tmp_path, _diff_env(clone, PR_BASE_SHA=base))

    assert result.returncode == 0, result.stderr
    argv = _argv(tmp_path, "archy")
    assert argv[argv.index("--since") + 1] == base


def test_since_base_outside_a_pull_request_is_refused(tmp_path: Path):
    result = _run(RUN_STEP, tmp_path, _diff_env(tmp_path, INPUT_SINCE="base"))

    assert result.returncode == 2
    assert "pull_request" in result.stderr
    assert _argv(tmp_path, "archy") == []


def test_since_is_refused_for_a_command_that_cannot_use_it(tmp_path: Path):
    result = _run(RUN_STEP, tmp_path, {**DEFAULTS, "INPUT_SINCE": "HEAD"})

    assert result.returncode == 2
    assert "diff command" in result.stderr
    assert _argv(tmp_path, "archy") == []


def test_a_since_starting_with_a_dash_is_refused(tmp_path: Path):
    result = _run(RUN_STEP, tmp_path, _diff_env(tmp_path, INPUT_SINCE="--help"))

    assert result.returncode == 2
    assert _argv(tmp_path, "archy") == []


def test_the_pre_commit_ratchet_without_a_baseline_file_is_declared():
    hooks = {h["id"]: h for h in yaml.safe_load((ROOT / ".pre-commit-hooks.yaml").read_text())}

    assert hooks["archy-no-new-cycles-since-head"]["entry"] == "archy diff . --strict --since HEAD"
