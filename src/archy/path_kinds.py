"""What kind of file a path names, judged from the path (relative to the scan root, if given).

archy:owns        is_test_path, project_relative_path
archy:mirrored-by project_relative_path -> archy.cli_git, archy.duplicates,
                  archy.mcp_runs_graph, bench.depth_chain_oracle
"""

from __future__ import annotations

from pathlib import Path

# Test directory names (matched as path segments). Basenames are matched
# separately, in _is_test_filename.
_TEST_DIR_SEGMENTS = frozenset({"tests", "test"})


def project_relative_path(path: str, root: Path | None) -> str:
    """Make an absolute path relative to the scan root, keeping outside paths as given.

    Relative inputs and calls without a root keep their path-only semantics.
    """
    if root is None or not Path(path).is_absolute():
        return path
    # Lexical first, so a symlink is judged by its own path, not its target;
    # resolve only when the root and the path were spelled differently.
    if ".." not in Path(path).parts:
        for base in (root, root.resolve()):
            try:
                return str(Path(path).relative_to(base))
            except ValueError:
                pass
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except ValueError:
        return path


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
