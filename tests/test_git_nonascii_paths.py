"""Churn and co-change must count modules whose filename is not ASCII (#761).

git prints a non-ASCII path quoted and octal-escaped by default
(`"caf\\303\\251.py"`), which never equals the real file name, so the module was
silently dropped from `git_churn` and `git_cochange`. Both now pass
`-c core.quotePath=false`. The fixture forces `core.quotePath=true` in the repo
config so the test fails on the old code whatever the machine's git config says.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import networkx as nx

from archy.coupling import compute_coupling, git_cochange
from archy.hotspots import git_churn

ASCII = "cafe.py"
NON_ASCII = "café.py"
COMMITS = 4


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _make_repo(repo: Path) -> None:
    """Two modules, one ASCII and one not, changed together in every one of 4 commits."""
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "config", "core.quotePath", "true")
    for i in range(COMMITS):
        (repo / ASCII).write_text(f"x = {i}\n")
        (repo / NON_ASCII).write_text(f"y = {i}\n")
        _git(repo, "add", ASCII, NON_ASCII)
        _git(repo, "commit", "-q", "-m", f"both {i}")


def _key(repo: Path, name: str) -> str:
    return str((repo / name).resolve())


def test_fixture_makes_plain_git_quote_the_non_ascii_path(tmp_path: Path):
    """Guard: without this the tests below would pass on code that never had the bug."""
    _make_repo(tmp_path)

    plain = _git(tmp_path, "log", "--name-only", "--format=")

    assert '"caf\\303\\251.py"' in plain
    assert NON_ASCII not in plain


def test_git_churn_counts_a_non_ascii_module_like_its_ascii_twin(tmp_path: Path):
    _make_repo(tmp_path)

    churn = git_churn(tmp_path)

    assert churn is not None
    assert churn[_key(tmp_path, ASCII)] == COMMITS
    assert churn[_key(tmp_path, NON_ASCII)] == COMMITS


def test_git_cochange_pairs_a_non_ascii_module_with_its_ascii_twin(tmp_path: Path):
    _make_repo(tmp_path)

    data = git_cochange(tmp_path)

    assert data is not None
    a, b = _key(tmp_path, ASCII), _key(tmp_path, NON_ASCII)
    assert data.counts[a] == COMMITS and data.counts[b] == COMMITS
    assert data.pair_support[(min(a, b), max(a, b))] == COMMITS

    graph = nx.DiGraph()
    graph.add_node("cafe", path=a)
    graph.add_node("café", path=b)
    # The default min_support (5) is above this fixture's 4 commits.
    pairs = compute_coupling(graph, data, min_support=COMMITS)
    assert [(p.module_a, p.module_b, p.support) for p in pairs] == [("cafe", "café", COMMITS)]
