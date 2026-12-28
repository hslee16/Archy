"""`bench/_common.checkout_pin` names the git step that failed (#882).

Each test drives one step to fail against local repositories, so nothing touches the
network: an upstream with two commits, published as a bare repository, stands in for
GitHub. The bare repository's `file://` URL lets a test take a shallow clone of it.
"""

from __future__ import annotations

import runpy
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_bench_mutate.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _common  # ty: ignore[unresolved-import]  (added to sys.path above)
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


def test_a_cache_emptied_of_its_git_directory_is_cloned_again(upstream):
    """#2080: macOS removed the files and left the directories."""
    _, first, _ = upstream
    _common.prepare_cache(_common.WORKDIR)
    (_common.WORKDIR / "proj" / "src").mkdir(parents=True)

    target = checkout_pin({"name": "proj", "sha": first})

    assert target == _common.WORKDIR / "proj"
    assert (target / ".git" / "HEAD").is_file()


def test_a_cache_that_lost_its_objects_is_cloned_again(upstream):
    url, first, _ = upstream
    _common.prepare_cache(_common.WORKDIR)
    target = cached_clone(url)
    shutil.rmtree(target / ".git" / "objects")
    (target / ".git" / "objects").mkdir()

    assert checkout_pin({"name": "proj", "sha": first}) == target


def test_an_emptied_cache_inside_another_repository_is_not_taken_for_it(tmp_path):
    """The cache sits inside archy's checkout, which `git -C` would resolve to."""
    outer = tmp_path / "outer"
    git("init", "--quiet", str(outer))
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    git(*identity, "commit", "--quiet", "--allow-empty", "-m", "x", cwd=outer)
    (outer / "cache").mkdir()

    assert not _common.is_usable_clone(outer / "cache")


def test_a_git_command_past_the_time_limit_is_a_failure(monkeypatch, upstream):
    _, first, _ = upstream
    monkeypatch.setattr(_common, "GIT_TIMEOUT_SECONDS", 0.0)

    result = checkout_pin({"name": "proj", "sha": first})

    assert isinstance(result, CloneFailure)
    assert "did not finish" in result.stderr


def test_the_cache_is_inside_the_repository_not_under_tmp(monkeypatch):
    monkeypatch.delenv("ARCHY_BENCH_CACHE", raising=False)

    fresh = runpy.run_path(str(Path(_common.__file__)))

    assert fresh["WORKDIR"] == _common.REPO_ROOT / "bench" / "repo_cache"


def test_a_directory_in_an_unmarked_cache_is_left_alone(upstream):
    _, first, _ = upstream
    mine = _common.WORKDIR / "proj" / "notes.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("keep")

    result = checkout_pin({"name": "proj", "sha": first})

    assert isinstance(result, CloneFailure)
    assert "not marked" in result.stderr
    assert mine.read_text() == "keep"


@pytest.mark.parametrize("name", [".", "..", "linked"])
def test_a_target_that_is_not_an_entry_of_the_cache_is_refused(upstream, tmp_path, name):
    _, first, _ = upstream
    _common.prepare_cache(_common.WORKDIR)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text("keep")
    (_common.WORKDIR / "linked").symlink_to(outside)

    result = checkout_pin({"name": name, "sha": first})

    assert isinstance(result, CloneFailure)
    assert result.step == "cache"
    assert (outside / "notes.txt").read_text() == "keep"
    assert (_common.WORKDIR / _common.CACHE_MARKER).is_file()


def test_a_git_that_fails_for_its_own_reasons_does_not_condemn_a_clone(monkeypatch, tmp_path):
    broken = subprocess.CompletedProcess(["git"], 69, "", "no licence")
    monkeypatch.setattr(_common, "git", lambda *args: broken)

    assert _common.is_usable_clone(tmp_path)


def test_the_time_limit_ends_the_children_of_git_too(monkeypatch):
    monkeypatch.setattr(_common, "GIT_TIMEOUT_SECONDS", 1)
    began = time.monotonic()

    result = _common.git("-c", "alias.wait=!sleep 30", "wait")

    assert result.returncode == 124
    assert time.monotonic() - began < 10


def test_an_empty_cache_override_means_the_default(monkeypatch):
    monkeypatch.setenv("ARCHY_BENCH_CACHE", "")

    fresh = runpy.run_path(str(Path(_common.__file__)))

    assert fresh["WORKDIR"] == fresh["DEFAULT_WORKDIR"]


def test_a_manifest_exclude_is_written_where_the_scan_finds_it(upstream):
    """#2085: numpy cannot be scanned with its shadowed package in place."""
    _, first, _ = upstream

    target = checkout_pin({"name": "proj", "sha": first, "src_dir": ".", "exclude": ["tempita"]})

    assert isinstance(target, Path)
    assert (target / "archy.yaml").read_text() == "exclude:\n- tempita\n"


def test_an_exclude_does_not_overwrite_a_config_the_project_ships(upstream):
    _, first, _ = upstream

    result = checkout_pin({"name": "proj", "sha": first, "src_dir": ".", "exclude": ["x"]})
    assert isinstance(result, Path)
    with pytest.raises(OSError, match="already exists"):
        _common.write_excludes({"src_dir": ".", "exclude": ["x"]}, result)


def test_a_fresh_cache_stops_config_discovery_at_itself(upstream):
    _, first, _ = upstream

    checkout_pin({"name": "proj", "sha": first})

    assert (_common.WORKDIR / "archy.yaml").read_text() == "exclude: []\n"
