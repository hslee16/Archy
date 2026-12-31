"""A release is built only from a commit that passed the checks `main` requires (#1888)."""

from __future__ import annotations

import importlib.util
import sys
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

    def __init__(self, polls: list[list[dict]], rules: object = RULES) -> None:
        self.polls, self.rules, self.slept = polls, rules, []
        self.asked: list[str] = []

    def get(self, url: str) -> object:
        self.asked.append(url)
        if url == f"{BASE}/rules/branches/main":
            return self.rules
        assert url == f"{BASE}/commits/abc/check-runs?per_page=100&page=1", url
        runs = self.polls[0] if len(self.polls) == 1 else self.polls.pop(0)
        return {"check_runs": runs}

    def gate(self, wait: float = 60) -> list[str]:
        return rc.gate(rc.Repo(self.get, BASE), "abc", "main", rc.Pace(wait, 30, self.slept.append))


GREEN = [_run("check", "success"), _run("smoke", "success"), _run("extra", "failure")]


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


@pytest.mark.parametrize("rules", [[], [{"type": "deletion"}], {"message": "Not Found"}, None])
def test_rules_that_require_nothing_are_a_refusal(rules):
    """Or a renamed branch or an emptied rule set would publish everything."""
    [reason] = Api([GREEN], rules=rules).gate()

    assert "require no status check" in reason


def test_an_answer_that_is_not_check_runs_is_an_error_not_a_pass():
    def get(url: str) -> object:
        return RULES if "rules" in url else {"message": "Not Found"}

    with pytest.raises(rc.ChecksError):
        rc.gate(rc.Repo(get, BASE), "abc", "main", rc.Pace(0, 1))


def test_more_than_one_page_of_runs_is_read():
    pages = {1: [_run(f"other{i}", "success", i) for i in range(100)], 2: GREEN}

    def get(url: str) -> object:
        if "rules" in url:
            return RULES
        return {"check_runs": pages[int(url.rsplit("=", 1)[1])]}

    assert rc.gate(rc.Repo(get, BASE), "abc", "main", rc.Pace(0, 1)) == []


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
