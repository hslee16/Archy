"""Code search for outside adopters keeps only files that really configure archy (#536).

The matchers are pure functions of a file's text; `pull_code_search` is driven by a fake
fetcher, so nothing here touches the network.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import distribution  # ty: ignore[unresolved-import]  (added to sys.path above)
import distribution_search as ds  # ty: ignore[unresolved-import]  (added to sys.path above)

LOCAL_HOOK = """
repos:
  - repo: local
    hooks:
      - id: archy-check
        entry: archy check .
        language: system
"""
REMOTE_HOOK = """
repos:
  - repo: https://github.com/hslee16/Archy
    rev: v0.64.0
    hooks:
      - id: archy-cycles
"""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("layers:\n  - name: a\n    patterns: [a.**]\nforbid:\n  - from: a\n    to: b\n", True),
        ("layers:\n  - name: a\n    patterns: [a.**]\n", False),  # no rules to enforce
        ("forbid:\n  - from: a\n    to: b\n", False),  # no layers
        ("layers: []\nforbid: []\n", False),
        ("layers: [unclosed\n", False),
        ("- just\n- a list\n", False),
    ],
)
def test_config_hit_needs_layers_and_forbid(text: str, expected: bool):
    assert ds.config_hit(text) is expected


def test_every_hook_id_archy_ships_counts():
    shipped = {
        line.split(":", 1)[1].strip()
        for line in (Path(__file__).resolve().parent.parent / ".pre-commit-hooks.yaml")
        .read_text()
        .splitlines()
        if line.startswith("- id:")
    }
    assert shipped and shipped == set(ds.HOOK_IDS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (LOCAL_HOOK, True),
        (REMOTE_HOOK, True),
        # right hook id, but from somebody else's repo: not archy's hook
        (REMOTE_HOOK.replace("hslee16/Archy", "someone/else"), False),
        # a repo hook pointing at archy with an id archy does not ship
        (REMOTE_HOOK.replace("archy-cycles", "other"), False),
        (LOCAL_HOOK.replace("archy-check", "omarchy-check"), False),
        ("repos: not-a-list\n", False),
        ("repos:\n  - hooks: nonsense\n", False),
    ],
)
def test_hook_hit_needs_an_archy_hook_id(text: str, expected: bool):
    assert ds.hook_hit(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("steps:\n  - uses: hslee16/Archy@v1\n", True),
        ("steps:\n  - uses: hslee16/archy/.github/actions/x@v1\n", True),
        ("steps:\n  - uses: 'hslee16/archy@main'\n", True),
        ("steps:\n  - uses: hslee16/archy-fork@v1\n", False),
        ("steps:\n  - run: echo hslee16/archy\n", False),  # mentioned, not used
        ("name: omarchy\n", False),
    ],
)
def test_workflow_hit_needs_a_uses_of_the_action(text: str, expected: bool):
    assert ds.workflow_hit(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"mcpServers": {"a": {"command": "uvx", "args": ["archy", "mcp"]}}}', True),
        ('{"mcpServers": {"a": {"command": "/usr/bin/archy", "args": ["mcp"]}}}', True),
        ('{"mcpServers": {"a": {"command": "uvx", "args": ["archy==0.64.0", "mcp"]}}}', True),
        ('{"mcpServers": {"a": {"command": "node", "args": ["server.js"]}}}', False),
        ('{"mcpServers": {"a": {"command": "uvx", "args": ["hierarchy-tool"]}}}', False),
        ('{"mcpServers": []}', False),
        ("not json", False),
        ("[1, 2]", False),
    ],
)
def test_mcp_hit_needs_a_server_that_runs_archy(text: str, expected: bool):
    assert ds.mcp_hit(text) is expected


def _item(repo: str, path: str, text: str) -> dict:
    owner = repo.split("/")[0]
    body = {"content": base64.b64encode(text.encode()).decode()}
    return {
        "path": path,
        "url": f"contents:{repo}:{path}",
        "repository": {"full_name": repo, "owner": {"login": owner}},
        "_body": body,
    }


def _fetcher(by_query: dict[str, list[dict]]):
    """Search URLs answer with their items; contents URLs answer with the file."""
    files = {i["url"]: i["_body"] for items in by_query.values() for i in items}
    calls: list[str] = []

    def fetch(url: str, headers: dict | None = None):
        calls.append(url)
        if url.startswith("contents:"):
            return files[url]
        for query, items in by_query.items():
            if query in url.replace("%20", " ").replace("%3A", ":").replace("%2F", "/"):
                return {"items": items}
        return {"items": []}

    return fetch, calls


CONFIG = "layers:\n  - name: a\n    patterns: [a.**]\nforbid:\n  - from: a\n    to: b\n"


def test_without_a_token_it_records_a_null_with_the_reason():
    got = distribution.pull_code_search(None, fetch=lambda *a, **k: pytest.fail("no call"))

    assert got == {
        "count": None,
        "repos": None,
        "error": "no token: code search rejects unauthenticated calls",
    }


def test_it_keeps_only_strict_matches_outside_the_maintainers_dedupes_and_names_surfaces():
    fetch, calls = _fetcher(
        {
            "filename:archy.yaml forbid": [
                _item("alice/app", "archy.yaml", CONFIG),
                _item("bob/noise", "hierarchy.yaml", CONFIG),  # wrong file name
                _item("carol/thin", "archy.yaml", "layers: []\n"),  # not a real config
                _item("hslee16/Archy", "archy.yaml", CONFIG),  # the maintainer's own
                _item("GovernINGdocs/x", "archy.yaml", CONFIG),  # owner matched case-blind
            ],
            "archy-check filename:.pre-commit-config.yaml": [
                _item("alice/app", ".pre-commit-config.yaml", LOCAL_HOOK),
                _item("dave/hook", ".pre-commit-config.yaml", LOCAL_HOOK),
            ],
            "path:.github/workflows": [
                _item("erin/ci", ".github/workflows/archy.yml", "- uses: hslee16/Archy@v1\n"),
                _item("frank/ci", "docs/workflow.yml", "- uses: hslee16/Archy@v1\n"),
            ],
        }
    )

    got = distribution.pull_code_search("token", fetch=fetch, pause=0)

    assert got["error"] is None
    assert got["count"] == 3
    assert got["repos"] == [
        {"repo": "alice/app", "surfaces": ["config", "hook"]},
        {"repo": "dave/hook", "surfaces": ["hook"]},
        {"repo": "erin/ci", "surfaces": ["workflow"]},
    ]
    # Files of excluded owners are never fetched.
    fetched = [c for c in calls if c.startswith("contents:")]
    assert fetched and not any(
        "hslee16" in c.lower() or "governingdocs" in c.lower() for c in fetched
    )


def test_a_failed_search_is_a_null_with_the_error_not_a_partial_count():
    def fetch(url: str, headers: dict | None = None):
        raise OSError("HTTP 403")

    got = distribution.pull_code_search("token", fetch=fetch, pause=0)

    assert got["count"] is None and got["repos"] is None
    assert "HTTP 403" in str(got["error"])


def test_the_row_and_the_summary_carry_it():
    row = {
        "timestamp": "t",
        "pypi": {"without_mirrors": None, "with_mirrors": None, "error": "x"},
        "traffic": {"views_uniques": None, "error": "x"},
        "github": {"stars": None, "error": "x"},
        "community": {"issues_total": None, "error": "x"},
        "adopters": {"count": 0},
        "code_search": {"count": 1, "repos": [{"repo": "alice/app", "surfaces": ["config"]}]},
    }

    assert "1 outside repos: alice/app" in distribution.summarize(row)
    row["code_search"] = {"count": None, "repos": None, "error": "no token"}
    assert "code search null -- no token" in distribution.summarize(row)


def test_searches_are_spaced_but_the_first_does_not_wait(monkeypatch):
    """Code search allows about 10 requests a minute: a pause between searches, none before."""
    slept: list[float] = []
    monkeypatch.setattr(distribution.time, "sleep", slept.append)

    distribution.pull_code_search("token", fetch=lambda url, headers=None: {"items": []}, pause=3)

    assert slept == [0, 3, 3, 3]  # four searches: nothing before the first
