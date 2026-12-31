"""Publish the score chart and badge to the history branch, and mark main merged.

The branch holds only the history rows and these pictures. Each run commits them
with the branch head and the recorded `main` commit as parents, so GitHub shows
the branch as not behind `main` without copying any of its files: the Actions
token may not push workflow files. Nothing is ever written to `main`.

A failure is a warning, never a red `main`.

archy:owns        badge, main, publish
"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from archy_history import ATTEMPTS, HISTORY_DIR, Client, HistoryError, fetch_all

from bench import score_chart

BRANCH = "archy-history"
CHART_DIR = "chart"


def badge(rows: str) -> str:
    """The shields.io endpoint document for the newest recorded score."""
    newest = max(
        (json.loads(line) for line in rows.splitlines() if line.strip()),
        key=lambda row: row.get("committed_at") or row["timestamp"],
    )
    message = f"{newest['score']['overall']:.3f}"
    return json.dumps(
        {"schemaVersion": 1, "label": "archy score", "message": message, "color": "blue"}
    )


def _call(client: Client, method: str, path: str, body: dict[str, object] | None = None) -> dict:
    status, payload = client.request(method, path, body)
    if status not in (200, 201) or not isinstance(payload, dict):
        raise HistoryError(f"{method} {path} failed: HTTP {status}")
    return payload


def _blob(client: Client, content: bytes) -> str:
    body = {"content": base64.b64encode(content).decode(), "encoding": "base64"}
    return _call(client, "POST", "git/blobs", body)["sha"]


def _entry(path: str, sha: str) -> dict[str, str]:
    return {"path": path, "mode": "100644", "type": "blob", "sha": sha}


def _history_entries(client: Client, head: str) -> list[dict[str, str]]:
    """The history files at `head`, reused as they are. Nothing else is carried over."""
    tree = _call(client, "GET", f"git/commits/{head}")["tree"]["sha"]
    listed = _call(client, "GET", f"git/trees/{tree}?recursive=1")
    if listed.get("truncated"):
        raise HistoryError("the history branch is too large to list; not rewriting its tree")
    return [
        _entry(item["path"], item["sha"])
        for item in listed["tree"]
        if item["type"] == "blob" and item["path"].startswith(f"{HISTORY_DIR}/")
    ]


def publish(client: Client, main_sha: str, pictures: dict[str, bytes], head: str) -> bool:
    """Commit the history rows and `pictures` on top of `head`; False if the branch moved."""
    entries = _history_entries(client, head)
    entries += [
        _entry(f"{CHART_DIR}/{name}", _blob(client, content)) for name, content in pictures.items()
    ]
    new_tree = _call(client, "POST", "git/trees", {"tree": entries})["sha"]
    commit = _call(
        client,
        "POST",
        "git/commits",
        {
            "message": f"archy: publish score chart for {main_sha[:7]}",
            "tree": new_tree,
            "parents": [head, main_sha],
        },
    )["sha"]
    body: dict[str, object] = {"sha": commit, "force": False}
    status, payload = client.request("PATCH", f"git/refs/heads/{BRANCH}", body)
    if status == 200:
        return True
    # 422 "not a fast forward": another run wrote a row since we read the head.
    if status == 422 and "fast forward" in str(payload).lower():
        return False
    raise HistoryError(f"moving {BRANCH} failed: HTTP {status} {payload}")


def _pictures(rows: str) -> dict[str, bytes]:
    with tempfile.TemporaryDirectory() as scratch:
        svg = Path(scratch) / "score-history.svg"
        score_chart.write(score_chart.points(rows), svg)
        return {
            svg.name: svg.read_bytes(),
            svg.with_suffix(".png").name: svg.with_suffix(".png").read_bytes(),
            "score.json": badge(rows).encode(),
        }


def main() -> int:
    client = Client(
        os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        os.environ["GITHUB_REPOSITORY"],
        os.environ["GITHUB_TOKEN"],
    )
    main_sha = os.environ["GITHUB_SHA"]
    try:
        for _ in range(ATTEMPTS):
            head = _call(client, "GET", f"git/ref/heads/{BRANCH}")["object"]["sha"]
            # Read after the head: a row written since makes the update below fail.
            if publish(client, main_sha, _pictures(fetch_all(client, BRANCH)), head):
                return 0
        raise HistoryError(f"{BRANCH} kept moving; gave up after {ATTEMPTS} tries")
    except (HistoryError, OSError, ValueError, KeyError) as exc:
        print(f"::warning::score chart not published: {exc}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
