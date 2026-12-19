"""Strict matchers for GitHub code search hits, for `bench/distribution.py` (#536).

Code search is the one source that can see a user who never files an issue, but raw hits
are mostly noise (`*-hierarchy.yaml`, "omarchy", "Oligarchy"). A hit counts only when the
file really configures archy, and each matcher below is a small pure function of the file's
text so it can be tested without the network.

archy:owns        config_hit, hook_hit, mcp_hit, workflow_hit
"""

from __future__ import annotations

import json
import re

import yaml

# The maintainer's own repos are not adopters.
OWN_OWNERS = frozenset({"hslee16", "governingdocs"})

# Hook ids archy ships in `.pre-commit-hooks.yaml`.
HOOK_IDS = frozenset(
    {
        "archy-check",
        "archy-score-strict",
        "archy-cycles",
        "archy-no-new-cycles",
        "archy-no-new-cycles-since-head",
    }
)

_ARCHY_REPO = re.compile(r"github\.com[/:]hslee16/archy(?:\.git)?\b", re.IGNORECASE)
_USES_ARCHY = re.compile(r"^\s*-?\s*uses:\s*['\"]?hslee16/archy[@/'\"\s]", re.IGNORECASE | re.M)


def _mapping(text: str) -> dict:
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def config_hit(text: str) -> bool:
    """An `archy.yaml` with a non-empty top-level `layers:` and `forbid:`."""
    raw = _mapping(text)
    return bool(raw.get("layers")) and bool(raw.get("forbid"))


def hook_hit(text: str) -> bool:
    """A `.pre-commit-config.yaml` with an archy hook, local or from the archy repo."""
    repos = _mapping(text).get("repos")
    if not isinstance(repos, list):
        return False
    return any(_repo_uses_archy_hook(repo) for repo in repos if isinstance(repo, dict))


def _repo_uses_archy_hook(repo: dict) -> bool:
    ids = {h.get("id") for h in repo.get("hooks") or [] if isinstance(h, dict)}
    if not ids & HOOK_IDS:
        return False
    # `repo: local` has no URL to check, so its hook id is the evidence.
    return repo.get("repo") == "local" or bool(_ARCHY_REPO.search(str(repo.get("repo", ""))))


def workflow_hit(text: str) -> bool:
    """A GitHub Actions workflow with a step `uses:` of the archy action."""
    return _USES_ARCHY.search(text) is not None


def mcp_hit(text: str) -> bool:
    """A `.mcp.json` server whose command or args run archy, not merely mention it."""
    try:
        servers = json.loads(text).get("mcpServers")
    except (ValueError, AttributeError):
        return False
    if not isinstance(servers, dict):
        return False
    return any(_server_runs_archy(s) for s in servers.values() if isinstance(s, dict))


def _server_runs_archy(server: dict) -> bool:
    argv = [str(server.get("command", "")), *map(str, server.get("args") or [])]
    names = {part.rsplit("/", 1)[-1] for part in argv}
    return "archy" in names or any(p.startswith("archy==") or p == "archy[mcp]" for p in argv)
