"""A suppression carried across a move plus an edit (#1316).

A finding hidden by `# archy: disable=` before and after a change is not newly
suppressed when the function moved and was edited at once, and it is when the
same change also renamed it.
"""

from __future__ import annotations

from pathlib import Path

from tests.smell_diff_helpers import ARGS, compare, outcome, wide


def test_a_suppressed_function_moved_and_edited_is_not_newly_suppressed(tmp_path: Path):
    # #1316: a move plus an edit matched no pass, so a finding hidden before and
    # after was listed as newly suppressed although the change added no directive.
    hidden = f"# archy: disable={ARGS}\n"
    diff = compare(
        tmp_path,
        {"a.py": wide("f", above=hidden)},
        {"b.py": wide("f", "return b", above=hidden)},
    )
    assert diff.newly_suppressed == ()
    assert outcome(diff) == ([], [])


def test_a_suppressed_function_moved_and_edited_under_a_new_name_is_still_listed(tmp_path: Path):
    # The pair needs the name and parameter names: a rename plus an edit is the
    # same evidence a `(possibly moved)` hint needs, and it has none of it.
    hidden = f"# archy: disable={ARGS}\n"
    diff = compare(
        tmp_path,
        {"a.py": wide("f", above=hidden)},
        {"b.py": wide("g", "return b", above=hidden)},
    )
    assert [(f.path, f.function) for f in diff.newly_suppressed] == [("b.py", "g")]
    assert outcome(diff) == ([], [])


def test_removing_a_directive_lists_the_finding_as_no_longer_suppressed(tmp_path: Path):
    """#1613: the pairing already knew, but only the adding direction was reported."""
    hidden = f"# archy: disable={ARGS}\n"
    diff = compare(
        tmp_path,
        {"a.py": wide("f", above=hidden)},
        {"a.py": wide("f")},
    )

    assert [(f.path, f.function) for f in diff.newly_unsuppressed] == [("a.py", "f")]
    assert diff.newly_suppressed == ()
    assert outcome(diff) == ([], [])
