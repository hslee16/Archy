"""What kind of file a path names, judged from the path alone.

archy:owns        is_test_path
"""

from __future__ import annotations

from pathlib import Path

# Test directory names (matched as path segments). Basenames are matched
# separately, in _is_test_filename.
_TEST_DIR_SEGMENTS = frozenset({"tests", "test"})


def _is_test_filename(name: str) -> bool:
    return name == "conftest.py" or name.endswith("_test.py") or name.startswith("test_")


def is_test_path(path: str) -> bool:
    """True when the file is test code, by basename convention or a test dir.

    Used by `archy duplicates` to demote clusters wholly inside test code:
    parallel/legacy test suites produce byte-identical bodies by design (numpy's
    frozen `test_random.py` vs `test_randomstate.py`, per-module compliance
    scaffolding), so such a cluster is scaffolding, not a refactor target
    (issue #247, class 3). Change-coupling (#131) reuses it to default
    `archy coupling` to source-only (test co-change is mostly a test tracking the
    module it covers, which buries the source-to-source hidden coupling that
    matters), and `archy health` to leave test files out of a whole-project scan.
    """
    p = Path(path)
    return _is_test_filename(p.name) or any(seg in _TEST_DIR_SEGMENTS for seg in p.parts)
