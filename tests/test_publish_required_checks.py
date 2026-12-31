"""A release is built only from a commit that passed the checks `main` requires (#1888)."""

from __future__ import annotations

import http.client
import importlib.util
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "required_checks", ROOT / "scripts/required_checks.py"
)
assert _spec is not None and _spec.loader is not None
rc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rc  # a dataclass looks its module up while it is defined
_spec.loader.exec_module(rc)

BASE = "https://api.example/repos/o/r"
RULES = [
    {"type": "deletion"},
    {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": "check"}, {"context": "smoke"}]},
    },
]


def _run(name: str, conclusion: str | None, run_id: int = 1) -> dict:
    status = "completed" if conclusion else "in_progress"
    return {"name": name, "status": status, "conclusion": conclusion, "id": run_id}


class Api:
    """Answers the two endpoints; each poll of the check runs takes the next answer."""

    def __init__(
        self, polls: list[list[dict]], rules: object = RULES, where: object = "behind"
    ) -> None:
        self.polls, self.rules, self.slept = polls, rules, []
        self.where = where
        self.asked: list[str] = []

    def get(self, url: str) -> object:
        self.asked.append(url)
        if url == f"{BASE}/compare/main...abc":
            return {"status": self.where}
        if url == f"{BASE}/rules/branches/main":
            return self.rules
        assert url == f"{BASE}/commits/abc/check-runs?per_page=100&page=1", url
        runs = self.polls[0] if len(self.polls) == 1 else self.polls.pop(0)
        return {"check_runs": runs}

    def gate(self, wait: float = 60) -> list[str]:
        return rc.gate(rc.Repo(self.get, BASE), "abc", "main", rc.Pace(wait, 30, self.slept.append))


GREEN = [_run("check", "success"), _run("smoke", "success"), _run("extra", "failure")]


@pytest.mark.parametrize("where", ["identical", "behind"])
def test_the_tip_of_main_or_an_ancestor_is_on_main(where):
    assert Api([GREEN], where=where).gate() == []


@pytest.mark.parametrize("where", ["ahead", "diverged"])
def test_a_green_commit_that_is_not_on_main_stops_the_release(where):
    """A merged pull request's head: green, and not the tree that was merged."""
    api = Api([GREEN], where=where)

    [reason] = api.gate()

    assert "is not on `main`" in reason
    assert api.asked == [f"{BASE}/compare/main...abc"]  # nothing else is worth asking


@pytest.mark.parametrize("where", [None, 3, ["behind"]])
def test_a_compare_answer_without_a_status_is_an_error_not_a_pass(where):
    """Everything else about the commit is green, so only this can stop it."""
    with pytest.raises(rc.ChecksError, match="compare"):
        Api([GREEN], where=where).gate()


def test_a_newer_cancelled_or_neutral_run_is_not_set_aside_like_a_skipped_one():
    """Only a skipped run says nothing: someone cancelled this one, so re-run it."""
    for conclusion in ("cancelled", "neutral", "timed_out"):
        runs = [_run("check", "success", 1), _run("check", conclusion, 2), _run("smoke", "success")]

        assert Api([runs]).gate(wait=0) == [f"check: {conclusion}"]


def test_every_required_check_green_passes_whatever_else_failed():
    api = Api([GREEN])

    assert api.gate() == []
    assert api.slept == []


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", "neutral", "timed_out"])
def test_a_required_check_that_did_not_succeed_stops_the_release_at_once(conclusion):
    api = Api([[_run("check", conclusion), _run("smoke", None)]])

    assert api.gate() == [f"check: {conclusion}", "smoke: pending"]
    assert api.slept == []  # no point waiting for the other one


def test_a_running_check_is_waited_for():
    api = Api([[_run("check", "success"), _run("smoke", None)], [_run("check", "success")], GREEN])

    assert api.gate(wait=120) == []
    assert api.slept == [30, 30]


def test_a_check_that_never_ran_fails_when_the_wait_is_over():
    """A tag on a commit CI never saw: there is no run to wait for."""
    api = Api([[_run("check", "success")]])

    assert api.gate(wait=60) == ["smoke: not run"]
    assert api.slept == [30, 30]


def test_no_wait_reads_the_checks_once():
    api = Api([[_run("check", None)]])

    assert api.gate(wait=0) == ["check: pending", "smoke: not run"]
    assert api.slept == []


def test_the_newest_run_of_a_name_decides():
    rerun_passed = [
        _run("check", "failure", 1),
        _run("check", "success", 2),
        _run("smoke", "success"),
    ]
    rerun_failed = [
        _run("check", "success", 1),
        _run("check", "failure", 2),
        _run("smoke", "success"),
    ]

    assert Api([rerun_passed]).gate() == []
    assert Api([list(reversed(rerun_passed))]).gate() == []
    assert Api([rerun_failed]).gate() == ["check: failure"]


@pytest.mark.parametrize(
    ("runs", "state"),
    [
        # The nightly schedule's run of the workflow skips the job, on the
        # commit the push's run already passed (seen on five commits on main).
        ([("success", 1), ("skipped", 2)], None),
        ([("skipped", 1), ("success", 2)], None),
        ([("failure", 1), ("skipped", 2)], "failure"),
        ([(None, 1), ("skipped", 2)], "pending"),
        ([("success", 1), ("skipped", 2), ("failure", 3), ("skipped", 4)], "failure"),
        # Skipped and nothing else: the check never ran on this commit.
        ([("skipped", 1)], "skipped"),
        ([("skipped", 1), ("skipped", 2)], "skipped"),
    ],
)
def test_a_skipped_run_counts_only_when_it_is_all_there_is(runs, state):
    found = [_run("check", conclusion, run_id) for conclusion, run_id in runs]
    api = Api([[*found, _run("smoke", "success")]])

    assert api.gate(wait=0) == ([] if state is None else [f"check: {state}"])


@pytest.mark.parametrize(
    "rules",
    [
        [{"type": "required_status_checks"}],
        [{"type": "required_status_checks", "parameters": {}}],
        [{"type": "required_status_checks", "parameters": {"required_status_checks": [{}]}}],
        [{"type": "required_status_checks", "parameters": {"required_status_checks": None}}],
    ],
)
def test_rules_in_another_shape_are_an_error_not_a_pass(rules):
    with pytest.raises(rc.ChecksError):
        Api([GREEN], rules=rules).gate()


def test_only_a_status_check_rule_names_required_checks():
    other = {"type": "pull_request", "parameters": {"required_status_checks": [{"context": "x"}]}}

    assert rc.required_contexts([other, *RULES]) == ["check", "smoke"]


@pytest.mark.parametrize("rules", [[], [{"type": "deletion"}], {"message": "Not Found"}, None])
def test_rules_that_require_nothing_are_a_refusal(rules):
    """Or a renamed branch or an emptied rule set would publish everything."""
    [reason] = Api([GREEN], rules=rules).gate()

    assert "require no status check" in reason


def test_an_answer_that_is_not_check_runs_is_an_error_not_a_pass():
    def get(url: str) -> object:
        if "compare" in url:
            return {"status": "behind"}
        return RULES if "rules" in url else {"message": "Not Found"}

    with pytest.raises(rc.ChecksError):
        rc.gate(rc.Repo(get, BASE), "abc", "main", rc.Pace(0, 1))


def test_more_than_one_page_of_runs_is_read():
    pages = {1: [_run(f"other{i}", "success", i) for i in range(100)], 2: GREEN}

    def get(url: str) -> object:
        if "compare" in url:
            return {"status": "identical"}
        if "rules" in url:
            return RULES
        return {"check_runs": pages[int(url.rsplit("=", 1)[1])]}

    assert rc.gate(rc.Repo(get, BASE), "abc", "main", rc.Pace(0, 1)) == []


def test_a_commit_with_more_runs_than_are_read_is_an_error_not_a_pass():
    """Or the required check could sit on a page that was never asked for."""
    asked: list[str] = []

    def get(url: str) -> object:
        asked.append(url)
        if "compare" in url:
            return {"status": "behind"}
        return RULES if "rules" in url else {"check_runs": [_run("other", "success")] * 100}

    with pytest.raises(rc.ChecksError, match="more than 1000"):
        rc.gate(rc.Repo(get, BASE), "abc", "main", rc.Pace(0, 1))
    assert len(asked) == 12  # the compare, the rules, then ten pages


@pytest.fixture(autouse=True)
def _api_url(monkeypatch):
    monkeypatch.setenv("GITHUB_API_URL", "https://api.example")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


def test_main_exits_1_and_names_the_check(monkeypatch, capsys):
    monkeypatch.setattr(rc, "_get", lambda url, token: Api([[_run("check", "failure")]]).get(url))

    code = rc.main(["--repo", "o/r", "--sha", "abc", "--wait", "0"])

    assert code == 1
    assert "check: failure" in capsys.readouterr().err


def test_main_exits_1_when_the_api_cannot_be_read(monkeypatch, capsys):
    def down(url: str, token: str | None) -> object:
        raise rc.ChecksError("no route")

    monkeypatch.setattr(rc, "_get", down)

    assert rc.main(["--repo", "o/r", "--sha", "abc", "--wait", "0"]) == 1
    assert "no route" in capsys.readouterr().err


def test_main_exits_0_when_everything_required_is_green(monkeypatch):
    monkeypatch.setattr(rc, "_get", lambda url, token: Api([GREEN]).get(url))

    assert rc.main(["--repo", "o/r", "--sha", "abc", "--wait", "0"]) == 0


BUILD = yaml.safe_load((ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))[
    "jobs"
]["build"]
NAMES = [step.get("name") for step in BUILD["steps"]]


def _step(name: str) -> dict:
    return BUILD["steps"][NAMES.index(name)]


def test_the_gates_come_before_the_build_and_the_smoke_before_the_upload():
    order = [
        "Refuse a run that is not on a tag",
        "Check the commit passed the checks main requires",
        "Build sdist and wheel",
        "Install the built wheel into a fresh environment and run it",
        "Upload built distributions",
    ]

    assert [NAMES.index(name) for name in order] == sorted(NAMES.index(name) for name in order)


def test_no_gate_step_is_conditional_or_allowed_to_fail():
    refuse = _step("Refuse a run that is not on a tag")
    assert refuse["if"] == "github.ref_type != 'tag'"
    assert refuse["run"].rstrip().endswith("exit 1")
    for name in (
        "Check the commit passed the checks main requires",
        "Install the built wheel into a fresh environment and run it",
    ):
        assert "if" not in _step(name)
    assert all("continue-on-error" not in step for step in BUILD["steps"])


def test_the_gate_step_runs_the_script_with_a_token_that_can_read_checks():
    step = _step("Check the commit passed the checks main requires")

    assert step["run"] == "python3 scripts/required_checks.py"
    assert step["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    assert BUILD["permissions"] == {"contents": "read", "checks": "read"}


def test_the_smoke_installs_the_wheel_that_is_uploaded():
    run = _step("Install the built wheel into a fresh environment and run it")["run"]

    assert "uv pip install dist/*.whl" in run
    assert "python tests/smoke_install.py" in run
    assert _step("Upload built distributions")["with"]["path"] == "dist/"


def test_the_workflow_calls_it_with_no_arguments_and_the_environment_decides(monkeypatch):
    asked: list[tuple[str, str | None]] = []

    def get(url: str, token: str | None) -> object:
        asked.append((url, token))
        return Api([GREEN]).get(url.replace("/repos/own/repo", "/repos/o/r").replace("f00", "abc"))

    monkeypatch.setattr(rc, "_get", get)
    monkeypatch.setenv("GITHUB_REPOSITORY", "own/repo")
    monkeypatch.setenv("GITHUB_SHA", "f00")
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")

    assert rc.main([]) == 0
    assert asked == [
        ("https://api.example/repos/own/repo/compare/main...f00", "t0ken"),
        ("https://api.example/repos/own/repo/rules/branches/main", "t0ken"),
        ("https://api.example/repos/own/repo/commits/f00/check-runs?per_page=100&page=1", "t0ken"),
    ]


def test_the_default_wait_fits_inside_the_jobs_time_limit(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(rc, "gate", lambda repo, sha, branch, pace: waits.append(pace.wait) or [])

    assert rc.main(["--repo", "o/r", "--sha", "abc"]) == 0
    [wait] = waits
    assert wait == rc.WAIT_SECONDS == 20 * 60  # long enough for the ten-minute suite
    # And the build and the smoke run still have five minutes after it.
    assert wait + 5 * 60 <= BUILD["timeout-minutes"] * 60


class _Answer:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def _http_error(code: int) -> Exception:
    return urllib.error.HTTPError("u", code, "no", Message(), None)


def _answers(monkeypatch, outcomes: list) -> tuple[list[urllib.request.Request], list[float]]:
    """Each call to the API takes the next outcome: bytes to answer, or an error to raise."""
    requests: list[urllib.request.Request] = []
    pauses: list[float] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _Answer:
        requests.append(request)
        outcome = outcomes[len(requests) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return _Answer(outcome)

    monkeypatch.setattr(rc.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(rc.time, "sleep", pauses.append)
    return requests, pauses


def test_the_token_is_sent_and_left_out_when_there_is_none(monkeypatch):
    requests, _ = _answers(monkeypatch, [b"[]", b"[]"])

    assert rc._get("https://api.example/x", "t0ken") == []
    assert rc._get("https://api.example/x", None) == []
    assert requests[0].get_header("Authorization") == "Bearer t0ken"
    assert requests[1].get_header("Authorization") is None


@pytest.mark.parametrize(
    "failure",
    [
        _http_error(500),
        _http_error(502),
        urllib.error.URLError("reset"),
        TimeoutError(),
        ConnectionResetError(),  # raised while the body is read
        http.client.IncompleteRead(b""),
        b"not json",
    ],
)
def test_a_passing_fault_is_tried_again(monkeypatch, failure):
    requests, pauses = _answers(monkeypatch, [failure, failure, b'{"ok": 1}'])

    assert rc._get("https://api.example/x", None) == {"ok": 1}
    assert len(requests) == 3
    assert pauses == list(rc.RETRY_PAUSES)


def test_a_fault_that_does_not_pass_is_an_error_after_three_tries(monkeypatch):
    requests, _ = _answers(monkeypatch, [_http_error(503)] * 5)

    with pytest.raises(rc.ChecksError, match="503"):
        rc._get("https://api.example/x", None)
    assert len(requests) == len(rc.RETRY_PAUSES) == 3


@pytest.mark.parametrize("code", [401, 403, 404, 422, 429, 499])
def test_a_refusal_is_not_tried_again(monkeypatch, code):
    requests, _ = _answers(monkeypatch, [_http_error(code), b"[]"])

    with pytest.raises(rc.ChecksError, match=str(code)):
        rc._get("https://api.example/x", None)
    assert len(requests) == 1
