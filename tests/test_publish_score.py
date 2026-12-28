"""The chart and badge published to the history branch."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from bench import score_chart

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name: str) -> ModuleType:
    """A workflow script, loaded once so its exception classes are shared."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        assert spec is not None and spec.loader is not None
        sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[name])
    return sys.modules[name]


HistoryError = _script("archy_history").HistoryError
publish_score = _script("publish_score")


def _row(timestamp: str, overall: float) -> str:
    return json.dumps({"timestamp": timestamp, "score": {"overall": overall}})


class _Client:
    """Records the calls, and answers as GitHub does for a two-file branch."""

    def __init__(self, patch: tuple[int, object] = (200, {})) -> None:
        self.patch = patch
        self.sent: list[tuple[str, str, dict | None]] = []

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        self.sent.append((method, path, body))
        if method == "PATCH":
            return self.patch
        if path.startswith("git/commits/"):
            return 200, {"tree": {"sha": "oldtree"}}
        if path.startswith("git/trees/"):
            listed = [
                {"path": "history/2026-12.jsonl", "sha": "rows", "type": "blob"},
                {"path": "src/archy/cli.py", "sha": "source", "type": "blob"},
                {"path": ".github/workflows/ci.yml", "sha": "flow", "type": "blob"},
            ]
            return 200, {"tree": listed}
        return 201, {"sha": f"new-{path.split('/')[-1]}"}

    def body(self, method: str, path: str) -> dict:
        return next(b for m, p, b in self.sent if (m, p) == (method, path) and b is not None)


def test_the_commit_holds_only_rows_and_pictures_and_merges_main() -> None:
    client = _Client()

    assert publish_score.publish(client, "mainsha", {"score.json": b"{}"}, "head")

    tree = client.body("POST", "git/trees")["tree"]
    assert [e["path"] for e in tree] == ["history/2026-12.jsonl", "chart/score.json"]
    assert client.body("POST", "git/commits")["parents"] == ["head", "mainsha"]
    assert client.body("PATCH", "git/refs/heads/archy-history")["force"] is False


def test_a_branch_that_moved_is_reported_for_another_try() -> None:
    client = _Client((422, {"message": "Update is not a fast forward"}))

    assert not publish_score.publish(client, "mainsha", {}, "head")


def test_any_other_refusal_is_an_error() -> None:
    client = _Client((422, {"message": "Reference update failed"}))

    with pytest.raises(HistoryError):
        publish_score.publish(client, "mainsha", {}, "head")


def test_the_badge_shows_the_newest_row_whatever_order_rows_were_appended() -> None:
    rows = _row("2026-12-27T10:00:00Z", 0.6412) + "\n" + _row("2026-12-26T10:00:00Z", 0.5) + "\n"

    assert json.loads(publish_score.badge(rows))["message"] == "0.641"


def test_the_day_keeps_its_newest_row_whatever_order_rows_were_appended() -> None:
    rows = _row("2026-12-27T12:00:00Z", 0.66) + "\n" + _row("2026-12-27T08:00:00Z", 0.6)

    assert [p.overall for p in score_chart.points(rows)] == [0.66]


@pytest.mark.parametrize(
    ("values", "axis"), [([0.56, 0.641], (0.55, 0.65)), ([0.64, 0.82], (0.60, 0.85))]
)
def test_the_axis_follows_the_scores(values: list[float], axis: tuple[float, float]) -> None:
    assert score_chart.bounds(values) == pytest.approx(axis)
