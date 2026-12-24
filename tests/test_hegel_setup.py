"""The Hegel setup itself: it is installed where it should be, and the generators work."""

from __future__ import annotations

import platform
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from archy.graph import build_graph

SUPPORTED = sys.version_info >= (3, 11) and (
    sys.platform != "darwin" or platform.machine() == "arm64"
)


@pytest.mark.skipif(not SUPPORTED, reason="Hegel has no wheel for this platform")
def test_hegel_is_installed_where_the_dependency_marker_says_it_is() -> None:
    """Without this, every property file skipping would still be a green run."""
    import hegel  # noqa: F401


def test_generated_projects_build_and_cover_every_import_form() -> None:
    pytest.importorskip("hegel")
    from tests.hegel_support import FORMS, Project, hegel_test, projects

    seen: Counter[str] = Counter()

    @hegel_test(test_cases=40)
    def run(tc) -> None:
        project: Project = tc.draw(projects())
        with tempfile.TemporaryDirectory() as tmp:
            graph = build_graph(project.write(Path(tmp)))
        internal = {n for n, external in graph.nodes(data="external") if not external}
        assert internal == {"app", *project.modules}
        seen.update(s.form for statements in project.statements.values() for s in statements)

    run()
    assert set(seen) == set(FORMS), seen
