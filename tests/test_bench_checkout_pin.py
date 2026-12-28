"""`bench/_common.checkout_pin` names the git step that failed (#882).

Each test drives one step to fail against local repositories, so nothing touches the
network: an upstream with two commits, published as a bare repository, stands in for
GitHub. The bare repository's `file://` URL lets a test take a shallow clone of it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_bench_mutate.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _common  # ty: ignore[unresolved-import]  (added to sys.path above)
import run  # ty: ignore[unresolved-import]
from _common import CloneFailure, checkout_pin, clone_or_update  # ty: ignore[unresolved-import]


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def upstream(tmp_path, monkeypatch):
    """A bare repository with two commits; returns (url, first_sha, second_sha)."""
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }.items():
        monkeypatch.setenv(key, value)
    work = tmp_path / "work"
    work.mkdir()
    git("init", "--quiet", "-b", "main", cwd=work)
    (work / "a.py").write_text("x = 1\n")
    git("add", "a.py", cwd=work)
    git("commit", "--quiet", "-m", "first", cwd=work)
    first = git("rev-parse", "HEAD", cwd=work)
    (work / "a.py").write_text("x = 2\n")
    git("commit", "--quiet", "-am", "second", cwd=work)
    second = git("rev-parse", "HEAD", cwd=work)
    bare = tmp_path / "upstream.git"
    git("clone", "--quiet", "--bare", str(work), str(bare))

    url = bare.as_uri()
    monkeypatch.setattr(_common, "WORKDIR", tmp_path / "bench")
    monkeypatch.setattr(_common, "_clone_url", lambda proj: proj.get("url", url))
    return url, first, second


def cached_clone(url: str, *extra: str) -> Path:
    """Put a clone where checkout_pin looks for a cached one."""
    target = _common.WORKDIR / "proj"
    _common.WORKDIR.mkdir(parents=True, exist_ok=True)
    git("clone", "--quiet", *extra, url, str(target))
    return target


def test_a_reachable_pin_is_checked_out(upstream):
    _url, first, _second = upstream
    target = checkout_pin({"name": "proj", "sha": first})
    assert isinstance(target, Path)
    assert git("rev-parse", "HEAD", cwd=target) == first


@pytest.mark.parametrize("damage", ["directories", "objects"])
def test_a_damaged_clone_is_replaced_at_the_pin(upstream, damage):
    url, first, _second = upstream
    target = cached_clone(url)
    if damage == "directories":
        for path in target.rglob("*"):
            if path.is_file():
                path.unlink()
    else:
        objects = target / ".git" / "objects"
        shutil.rmtree(objects)
        objects.mkdir()
        # A fetch could repair this clone if its cached origin still existed.
        git("remote", "remove", "origin", cwd=target)
    # Inside bench/repo_cache, Git could otherwise find archy's own checkout.
    git("init", "--quiet", cwd=target.parent)
    assert checkout_pin({"name": "proj", "sha": first}) == target
    assert git("rev-parse", "HEAD", cwd=target) == first
    assert (target / "a.py").read_text() == "x = 1\n"


def test_new_clone_requests_blobs_only_for_the_pin(upstream, tmp_path):
    _url, first, _second = upstream
    git("config", "uploadpack.allowFilter", "true", cwd=tmp_path / "upstream.git")
    target = checkout_pin({"name": "proj", "sha": first[:8]})
    assert isinstance(target, Path)
    assert git("config", "--get", "remote.origin.partialclonefilter", cwd=target) == "blob:none"
    assert (target / "a.py").read_text() == "x = 1\n"


def test_report_and_sweep_share_a_clone_without_using_the_parent_repo(upstream, monkeypatch):
    url, first, second = upstream
    cache = _common.WORKDIR
    git("clone", "--quiet", url, str(cache))
    target = cache / "proj"
    target.mkdir()
    monkeypatch.setattr(run, "WORKDIR", cache)
    clone = run.clone
    monkeypatch.setattr(run, "clone", lambda _url, dest: clone(url, dest))
    assert run.clone_or_update({"repo": "example/proj", "name": "proj", "sha": first}) == target
    assert (target / "a.py").read_text() == "x = 1\n"
    assert git("rev-parse", "HEAD", cwd=cache) == second
    assert checkout_pin({"name": "proj", "sha": second}) == target
    assert (target / "a.py").read_text() == "x = 2\n"


@pytest.mark.parametrize("step", ["clone", "checkout"])
def test_a_timeout_is_reported_and_can_be_retried(upstream, monkeypatch, step):
    _url, first, _second = upstream
    real_run = subprocess.run

    def timeout(cmd, **kwargs):
        if cmd[0] == "git" and step in cmd:
            if step == "clone":
                Path(cmd[-1]).mkdir(exist_ok=True)
            assert kwargs.get("timeout", 0) > 0
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return real_run(cmd, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", timeout)
        result = checkout_pin({"name": "proj", "sha": first})
    assert isinstance(result, CloneFailure)
    assert result.step == step
    assert "timed out" in result.reason
    if step == "clone":
        assert not (_common.WORKDIR / "proj").exists()
    assert checkout_pin({"name": "proj", "sha": first}) == _common.WORKDIR / "proj"


def test_a_shallow_cached_clone_is_deepened_to_reach_an_older_pin(upstream):
    url, first, _second = upstream
    cached_clone(url, "--depth", "1")
    target = checkout_pin({"name": "proj", "sha": first})
    assert isinstance(target, Path)
    assert git("rev-parse", "HEAD", cwd=target) == first


def test_clone_failure_is_named(upstream, tmp_path):
    missing = (tmp_path / "no-such-repo.git").as_uri()
    result = checkout_pin({"name": "proj", "sha": "abc1234", "url": missing})
    assert isinstance(result, CloneFailure)
    assert result.step == "clone"
    assert result.reason.startswith("clone failed: ")
    assert "no-such-repo" in result.stderr


def test_fetch_failure_is_named_when_the_pin_is_missing(upstream, tmp_path):
    url, _first, _second = upstream
    target = cached_clone(url)
    git("remote", "set-url", "origin", (tmp_path / "gone.git").as_uri(), cwd=target)
    result = checkout_pin({"name": "proj", "sha": "1" * 40})
    assert isinstance(result, CloneFailure)
    assert result.step == "fetch"
    assert result.reason.startswith("fetch failed: ")


def test_unshallow_failure_is_named_for_a_shallow_clone(upstream, tmp_path):
    url, first, _second = upstream
    target = cached_clone(url, "--depth", "1")
    git("remote", "set-url", "origin", (tmp_path / "gone.git").as_uri(), cwd=target)
    result = checkout_pin({"name": "proj", "sha": first})
    assert isinstance(result, CloneFailure)
    assert result.step == "unshallow"
    assert result.reason.startswith("unshallow failed: ")


def test_checkout_failure_is_named_when_fetching_worked_but_the_pin_does_not_exist(upstream):
    result = checkout_pin({"name": "proj", "sha": "deadbeef"})
    assert isinstance(result, CloneFailure)
    assert result.step == "checkout"
    assert "deadbeef" in result.reason


def test_a_failed_fetch_does_not_fail_a_pin_that_is_already_present(upstream, tmp_path):
    url, first, _second = upstream
    target = cached_clone(url)
    git("remote", "set-url", "origin", (tmp_path / "gone.git").as_uri(), cwd=target)
    # The pin is in the cached clone, so no fetch is needed and none is reported.
    assert checkout_pin({"name": "proj", "sha": first}) == target


def test_clone_or_update_keeps_returning_none_on_failure(upstream, tmp_path):
    _url, first, _second = upstream
    assert clone_or_update({"name": "proj", "sha": first}) == _common.WORKDIR / "proj"
    missing = (tmp_path / "no-such-repo.git").as_uri()
    assert clone_or_update({"name": "other", "sha": first, "url": missing}) is None


def test_reason_is_the_step_and_gits_last_line():
    failure = CloneFailure(step="fetch", stderr="fatal: one\n\nfatal: could not read from remote\n")
    assert failure.reason == "fetch failed: fatal: could not read from remote"
    assert CloneFailure(step="checkout", stderr="").reason == "checkout failed"
