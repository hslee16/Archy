"""Tests for the IndexManager + debounced filesystem watcher (`archy.watcher`).

The manager's build must match a cold build (it delegates to the same cache and
assembly). The watcher is exercised two ways: its filter/debounce logic in
isolation (fast, deterministic) and one real-observer integration test behind a
shortened debounce. The watcher is best-effort, so failure to start must never
break building.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from archy import watcher as watcher_mod
from archy.graph import build_graph, graph_to_dict
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.watcher import IndexManager


def _write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    _write(pkg, "__init__.py", "")
    _write(pkg, "a.py", "from pkg import b\n")
    _write(pkg, "b.py", "VALUE = 1\n")
    return tmp_path


def _cached_rows(manager: IndexManager) -> int:
    return manager._conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]


def _manager(project: Path, tmp_path: Path) -> IndexManager:
    return IndexManager(project, db_path=tmp_path / "index.db")


def test_build_matches_cold(project: Path, tmp_path: Path):
    """A cold build through the manager. Deliberately NOT the cache's claim.

    On an empty database no cached row is read, so both sides are the same
    `parse_file` + `assemble_graph` computation and this cannot fail on anything
    the cache does; a write-only cache leaves it green (#439). The warm claim is
    `test_second_build_reads_the_cache` below.
    """
    m = _manager(project, tmp_path)
    try:
        assert graph_to_dict(m.build_graph()) == graph_to_dict(build_graph(project))
    finally:
        m.stop()


def test_second_build_reads_the_cache(project: Path, tmp_path: Path):
    """The claim the cold test cannot make: the second build reuses stored rows.

    Equality alone would be satisfied by a manager that silently re-parses
    everything, so the reuse is asserted directly and the graph is checked
    against a cold build as well.
    """
    m = _manager(project, tmp_path)
    try:
        m.build_graph()
        stats = m.sync_now()

        assert stats.reparsed == 0, "a warm build must not re-parse an unchanged file"
        assert stats.unchanged > 0, "and it must actually read rows back"
        assert graph_to_dict(m.build_graph()) == graph_to_dict(build_graph(project))
    finally:
        m.stop()


def test_sync_now_returns_stats_and_count(project: Path, tmp_path: Path):
    m = _manager(project, tmp_path)
    try:
        stats = m.sync_now()
        assert stats.reparsed == 3  # __init__, a, b
        assert _cached_rows(m) == 3
        assert m.sync_now().reparsed == 0  # warm
    finally:
        m.stop()


def test_is_watched_py_filters(project: Path, tmp_path: Path):
    m = _manager(project, tmp_path)
    try:
        assert m._is_watched_py(Path("/x/foo.py")) is True
        assert m._is_watched_py(Path("/x/index.db")) is False
        assert m._is_watched_py(Path("/x/notes.txt")) is False
        assert m._is_watched_py(Path("/x/.venv/foo.py")) is False  # ignored dir
        assert m._is_watched_py(Path("/x/__pycache__/foo.py")) is False
    finally:
        m.stop()


def test_is_watched_py_skips_a_worktree_but_not_when_rooted_in_it(tmp_path: Path):
    """#743: the watcher and the scan agree about hidden directories."""
    worktree = tmp_path / ".claude" / "worktrees" / "feat"
    target = worktree / "pkg" / "a.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1\n")
    for root, watched in ((tmp_path, False), (worktree, True)):
        m = IndexManager(root.resolve(), db_path=tmp_path / f"index-{watched}.db")
        try:
            assert m._is_watched_py(target.resolve()) is watched
        finally:
            m.stop()


def test_is_watched_py_keeps_files_under_an_ignored_ancestor(tmp_path: Path):
    """#517: a project living under build/ must still watch its own .py files."""
    proj = tmp_path / "build" / "proj"
    pkg = proj / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    target = pkg / "a.py"
    target.write_text("x = 1\n")
    m = IndexManager(proj.resolve(), db_path=tmp_path / "index-ancestor.db")
    try:
        assert m._is_watched_py(target.resolve()) is True
        # Ignoring ancestors must not weaken the in-root filter.
        ignored = proj / ".venv" / "lib" / "foo.py"
        ignored.parent.mkdir(parents=True)
        ignored.write_text("")
        assert m._is_watched_py(ignored.resolve()) is False
    finally:
        m.stop()


def test_is_watched_py_keeps_a_declared_root_under_a_hidden_directory(tmp_path: Path):
    """#743: opting in to actions/ must warm its index after edits too."""
    _write(tmp_path, ".github/actions/t.py", "import os\n")
    _write(tmp_path, ".github/other/t.py", "")
    _write(tmp_path, ".github/actions/.nested/t.py", "")
    m = IndexManager(tmp_path, extra_roots=(".github/actions",))
    try:
        assert m._is_watched_py(tmp_path / ".github/actions/t.py") is True
        assert m._is_watched_py(tmp_path / ".github/other/t.py") is False
        assert m._is_watched_py(tmp_path / ".github/actions/.nested/t.py") is False
        g = m.build_graph()
        assert set(g.nodes) == {"actions.t", "os"}
        assert set(g.edges) == {("actions.t", "os")}
    finally:
        m.stop()


def test_is_watched_py_agrees_with_the_scan_about_a_package_named_build(tmp_path: Path):
    """#518: a first-party `build` package is watched, real build output is not."""
    proj = tmp_path / "proj"
    _write(proj, "myapp/__init__.py", "")
    _write(proj, "myapp/operations/__init__.py", "")
    _write(proj, "myapp/operations/build/__init__.py", "")
    internal = proj / "myapp" / "operations" / "build" / "wheel.py"
    internal.write_text("from myapp import core\n", encoding="utf-8")

    artifact = proj / "build" / "lib" / "pkg" / "generated.py"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("x = 1\n", encoding="utf-8")

    # The fixture must reach both branches: one build/ is a package, one is not.
    assert (proj / "myapp" / "operations" / "build" / "__init__.py").is_file()
    assert not (proj / "build" / "__init__.py").exists()

    m = IndexManager(proj.resolve(), db_path=tmp_path / "index-build-pkg.db")
    try:
        assert m._is_watched_py(internal.resolve()) is True
        assert m._is_watched_py(artifact.resolve()) is False
    finally:
        m.stop()


def test_debounced_fire_runs_sync(project: Path, tmp_path: Path):
    m = _manager(project, tmp_path)
    try:
        m._debounced_fire()
        assert _cached_rows(m) == 3
    finally:
        m.stop()


class _RecordedTimer:
    """A `threading.Timer` that never runs by itself: the test decides which one fires."""

    made: list[_RecordedTimer]

    def __init__(self, interval: float, function) -> None:
        self.interval = interval
        self.function = function
        self.cancelled = False
        self.daemon = False
        type(self).made.append(self)

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.cancelled = True


def _recorded(project: Path, tmp_path: Path, monkeypatch):
    """A manager on recorded timers and a clock the test moves, with its syncs counted."""
    _RecordedTimer.made = []
    now = [100.0]
    monkeypatch.setattr(watcher_mod.threading, "Timer", _RecordedTimer)
    monkeypatch.setattr(watcher_mod.time, "monotonic", lambda: now[0])
    m = _manager(project, tmp_path)
    syncs: list[int] = []
    monkeypatch.setattr(m, "sync_now", lambda: syncs.append(1))
    return m, now, syncs


def test_a_burst_of_events_starts_one_timer(project: Path, tmp_path: Path, monkeypatch):
    m, now, syncs = _recorded(project, tmp_path, monkeypatch)
    try:
        for _ in range(100):
            m._note_event()
        assert len(_RecordedTimer.made) == 1
        now[0] += watcher_mod.DEBOUNCE_SECONDS
        _RecordedTimer.made[0].function()
        assert syncs == [1]
        # The burst is over, so the next event starts a timer of its own.
        m._note_event()
        assert len(_RecordedTimer.made) == 2
    finally:
        m.stop()


def test_a_later_event_pushes_the_sync_back(project: Path, tmp_path: Path, monkeypatch):
    """An event 1.5 s in leaves 1.5 s of the 2 s debounce still to run when the timer fires."""
    monkeypatch.setattr(watcher_mod, "DEBOUNCE_SECONDS", 2.0)
    m, now, syncs = _recorded(project, tmp_path, monkeypatch)
    try:
        m._note_event()
        now[0] += 1.5
        m._note_event()
        now[0] += 0.5
        _RecordedTimer.made[0].function()
        assert syncs == []
        assert [t.interval for t in _RecordedTimer.made] == [2.0, 1.5]
        now[0] += 1.5
        _RecordedTimer.made[1].function()
        assert syncs == [1]
    finally:
        m.stop()


def test_stop_cancels_the_timer_and_arms_no_other(project: Path, tmp_path: Path, monkeypatch):
    m, _, syncs = _recorded(project, tmp_path, monkeypatch)
    m._note_event()
    m.stop()
    assert _RecordedTimer.made[0].cancelled
    m._note_event()
    _RecordedTimer.made[0].function()
    assert len(_RecordedTimer.made) == 1
    assert syncs == []


@pytest.mark.parametrize("skipped", [".venv", "node_modules", "generated"])
def test_a_skipped_name_is_refused_without_reading_the_disk(
    project: Path, tmp_path: Path, monkeypatch, skipped: str
):
    m = IndexManager(
        project,
        ignored_dirs=DEFAULT_IGNORED_DIRS | {"generated"},
        db_path=tmp_path / "index.db",
    )
    asked: list[Path] = []
    monkeypatch.setattr(watcher_mod, "is_ignored_path", lambda path, *a, **k: asked.append(path))
    try:
        assert m._is_watched_py(project / skipped / "x.py") is False
        assert asked == []
        # A file of that NAME is not under it, so the scan's own predicate decides.
        m._is_watched_py(project / "pkg" / "a.py")
        assert asked == [project / "pkg" / "a.py"]
    finally:
        m.stop()


def test_a_root_under_a_skipped_name_is_still_watched(tmp_path: Path):
    """Only the names below the root count, not the ones leading to it."""
    root = tmp_path / "node_modules" / "proj"
    _write(root / "pkg", "__init__.py", "")
    m = _manager(root, tmp_path)
    try:
        assert m._is_watched_py(root / "pkg" / "__init__.py") is True
    finally:
        m.stop()


def test_an_event_does_not_wait_for_a_running_sync(project: Path, tmp_path: Path, monkeypatch):
    m, _, _ = _recorded(project, tmp_path, monkeypatch)
    noted = threading.Thread(target=m._note_event, daemon=True)
    try:
        with m._lock:  # as a tool call holds it
            noted.start()
            noted.join(timeout=10)
            assert not noted.is_alive()
    finally:
        m.stop()


def test_start_watching_idempotent(project: Path, tmp_path: Path):
    m = _manager(project, tmp_path)
    try:
        first = m.start_watching()
        if not first:
            pytest.skip("watchdog observer unavailable in this environment")
        observer = m._observer
        assert m.start_watching() is True
        assert m._observer is observer  # not restarted
    finally:
        m.stop()


def test_a_dead_observer_is_not_reported_as_watching(project: Path, tmp_path: Path):
    """#1614: `watching` must reflect the observer thread, not a stale reference."""
    m = _manager(project, tmp_path)

    class DeadObserver:
        def is_alive(self) -> bool:
            return False

        def stop(self) -> None:
            pass

        def join(self, timeout: float | None = None) -> None:
            pass

    try:
        m._observer = DeadObserver()
        assert m.watching is False
        # A later call may replace the dead observer; it must never keep claiming
        # the dead one is watching.
        if m.start_watching():
            assert m.watching is True
    finally:
        m.stop()


def test_start_watching_falls_back_when_missing(project: Path, tmp_path: Path, monkeypatch):
    # Force the lazy `import watchdog...` to fail; the manager must stay usable.
    monkeypatch.setitem(sys.modules, "watchdog.observers", None)
    m = _manager(project, tmp_path)
    try:
        assert m.start_watching() is False
        assert m.watching is False
        m.build_graph()  # watcher unavailability must not block the build path
    finally:
        m.stop()


def _machine_delivers_events(folder: Path, within: float = 5.0) -> bool:
    """Whether a bare watchdog observer, with none of archy's code, hears a write.

    A loaded macOS has delivered events over a minute late or never (#1110), which
    says nothing about archy. When even this probe hears nothing the machine
    cannot answer; when it hears and archy's watcher does not, the test still fails.
    """
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    heard = threading.Event()

    class _Heard(FileSystemEventHandler):
        def on_any_event(self, event) -> None:
            heard.set()

    folder.mkdir(exist_ok=True)
    observer = Observer()
    observer.schedule(_Heard(), str(folder), recursive=False)
    observer.start()
    try:
        deadline = time.time() + within
        while time.time() < deadline and not heard.is_set():
            (folder / "probe.txt").write_text(str(time.time()), encoding="utf-8")
            heard.wait(1.0)
        return heard.is_set()
    finally:
        observer.stop()
        observer.join(timeout=5)


def test_real_watcher_syncs_on_change(project: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(watcher_mod, "DEBOUNCE_SECONDS", 0.2)
    m = _manager(project, tmp_path)
    try:
        if not m.start_watching():
            pytest.skip("watchdog observer unavailable in this environment")
        if not _machine_delivers_events(tmp_path / "probe"):
            pytest.skip("this machine delivers no file events within 5 s (#1110)")
        m.sync_now()
        before = _cached_rows(m)
        # The sync runs on the watcher's background thread, so poll for it. The
        # file is rewritten while waiting because a loaded macOS delivers some
        # events seconds late and never delivers others (#1071); only the
        # watcher can raise the count, so a deaf one still fails.
        deadline = time.time() + 60
        next_write = 0.0
        while time.time() < deadline and _cached_rows(m) <= before:
            if time.time() >= next_write:
                _write(project / "pkg", "c.py", "from pkg import b\n")
                next_write = time.time() + 3
            time.sleep(0.1)
        assert _cached_rows(m) == before + 1
    finally:
        m.stop()
