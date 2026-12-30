"""Unit tests for instruction upsert, apply_plan, and the detect() ladder."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.install.base import (
    INSTRUCTIONS_BEGIN,
    INSTRUCTIONS_END,
    AgentAdapter,
    FileAction,
    Scope,
    apply_plan,
    apply_uninstall,
    delete_file,
    instructions_block,
    remove_instructions,
    upsert_instructions,
)
from archy.install.writer import DryRunWriteSystem, InstallError


def test_upsert_into_empty_file():
    out = upsert_instructions(None)
    assert out == instructions_block()
    assert out.count(INSTRUCTIONS_BEGIN) == 1
    assert out.count(INSTRUCTIONS_END) == 1


def test_upsert_appends_after_existing_content():
    out = upsert_instructions("# My rules\n\nKeep it tidy.\n")
    assert out.startswith("# My rules")
    assert INSTRUCTIONS_BEGIN in out


def test_upsert_is_idempotent():
    once = upsert_instructions("# rules\n")
    twice = upsert_instructions(once)
    assert once == twice


def test_upsert_replaces_existing_block_in_place():
    existing = f"top\n\n{INSTRUCTIONS_BEGIN}\nstale body\n{INSTRUCTIONS_END}\nbottom\n"
    out = upsert_instructions(existing)
    assert out.count(INSTRUCTIONS_BEGIN) == 1
    assert "stale body" not in out
    assert out.startswith("top")
    assert out.rstrip().endswith("bottom")


def test_upsert_refuses_a_begin_marker_with_no_end_marker():
    existing = f"top\n{INSTRUCTIONS_BEGIN}\nhalf written"  # no END marker
    with pytest.raises(InstallError, match=r"line 2 has no matching"):
        upsert_instructions(existing)


def test_upsert_refuses_an_end_marker_that_only_comes_before_the_begin_marker():
    existing = f"{INSTRUCTIONS_END}\n{INSTRUCTIONS_BEGIN}\nmine\n"
    with pytest.raises(InstallError, match=r"line 2 has no matching"):
        upsert_instructions(existing)


@pytest.mark.parametrize(
    ("existing", "line"),
    [
        pytest.param(
            f"# top\n{INSTRUCTIONS_BEGIN}\n## My notes\n\n{instructions_block()}",
            2,
            id="stray-begin-above-a-whole-block",
        ),
        pytest.param(
            f"{instructions_block()}\n{INSTRUCTIONS_BEGIN}\n## My notes\n",
            len(instructions_block().splitlines()) + 2,
            id="stray-begin-below-a-whole-block",
        ),
    ],
)
def test_every_begin_marker_needs_its_own_end_marker(existing, line):
    assert existing.count(INSTRUCTIONS_END) == 1
    with pytest.raises(InstallError, match=rf"line {line} has no matching"):
        upsert_instructions(existing)
    with pytest.raises(InstallError, match=rf"line {line} has no matching"):
        remove_instructions(existing)


def test_two_whole_blocks_are_not_refused():
    block = instructions_block()
    assert upsert_instructions(f"{block}\nmine\n\n{block}").count(INSTRUCTIONS_BEGIN) == 2


def test_the_refusal_says_where_the_end_marker_goes():
    with pytest.raises(InstallError, match="before anything of yours"):
        upsert_instructions(f"{INSTRUCTIONS_BEGIN}\nnotes\n")


def test_apply_plan_routes_renders_through_write_system():
    ws = DryRunWriteSystem()
    plan = [
        FileAction(
            path=Path("/a/x.json"), kind="mcp", render=lambda _e: "X", unrender=lambda _e: ""
        ),
        FileAction(
            path=Path("/a/y.md"), kind="instructions", render=lambda _e: "Y", unrender=delete_file
        ),
    ]
    written = apply_plan(plan, ws)
    assert written == [Path("/a/x.json"), Path("/a/y.md")]
    assert [(r.path, r.content) for r in ws.records] == [
        (Path("/a/x.json"), "X"),
        (Path("/a/y.md"), "Y"),
    ]


def test_remove_instructions_strips_block_and_keeps_user_content():
    existing = f"# mine\n\n{INSTRUCTIONS_BEGIN}\nbody\n{INSTRUCTIONS_END}\n"
    out = remove_instructions(existing)
    assert out is not None
    assert INSTRUCTIONS_BEGIN not in out
    assert out.startswith("# mine")


def test_remove_instructions_returns_none_when_only_block_remains():
    assert remove_instructions(upsert_instructions(None)) is None


def test_remove_instructions_idempotent_on_clean_file():
    assert remove_instructions("# just mine\n") == "# just mine\n"


def test_remove_refuses_a_begin_marker_with_no_end_marker():
    with pytest.raises(InstallError, match=r"line 1 has no matching"):
        remove_instructions(f"{INSTRUCTIONS_BEGIN}\nhalf written")

    with pytest.raises(InstallError, match=r"line 2 has no matching"):
        remove_instructions(f"# mine\n{INSTRUCTIONS_BEGIN}\nhalf written")


def test_apply_uninstall_strips_existing_and_deletes_owned(tmp_path):
    shared = tmp_path / "shared.txt"
    owned = tmp_path / "owned.txt"
    absent = tmp_path / "absent.txt"
    shared.write_text("keep+archy", encoding="utf-8")
    owned.write_text("archy only", encoding="utf-8")
    ws = DryRunWriteSystem()
    plan = [
        FileAction(path=shared, kind="mcp", render=lambda _e: "x", unrender=lambda _e: "keep"),
        FileAction(path=owned, kind="mcp", render=lambda _e: "x", unrender=delete_file),
        FileAction(path=absent, kind="mcp", render=lambda _e: "x", unrender=delete_file),
    ]
    touched = apply_uninstall(plan, ws)
    # apply_uninstall must tolerate files that were never written, so a partial
    # or re-run uninstall does not error on the missing ones (idempotency).
    assert touched == [shared, owned]
    assert [(r.path, r.content) for r in ws.records] == [(shared, "keep")]
    assert ws.removed == [owned]


class _Probe(AgentAdapter):
    id = "probe"
    name = "Probe"
    cli_name = "probe-cli"

    def __init__(self, root: Path):
        self._root = root

    def config_paths(self, scope: Scope, project_root: Path | None = None) -> list[Path]:
        return [self._root / "probe" / "config.json"]

    def plan(self, scope, *, project_root=None, seed_permissions=True, for_uninstall=False):
        return []


def test_detect_false_when_nothing_present(simulate_os):
    fake = simulate_os("linux")
    adapter = _Probe(fake.home)
    assert adapter.detect() is False


def test_detect_true_when_config_dir_exists(simulate_os):
    fake = simulate_os("linux")
    adapter = _Probe(fake.home)
    (fake.home / "probe").mkdir(parents=True)
    assert adapter.detect() is True


def test_detect_true_when_cli_on_path(simulate_os, monkeypatch):
    from archy.install import base

    fake = simulate_os("linux")
    adapter = _Probe(fake.home)
    monkeypatch.setattr(base.shutil, "which", lambda name: "/usr/bin/probe-cli")
    assert adapter.detect() is True


@pytest.mark.parametrize("scope", [Scope.GLOBAL, Scope.LOCAL])
def test_scope_enum_values(scope):
    assert scope.value in {"global", "local"}


def test_an_end_marker_quoted_in_the_users_prose_does_not_end_the_block():
    """#945: the lines before the quoted marker were removed with archy's text."""
    quoted = f"I wrote `{INSTRUCTIONS_END}` here."
    existing = f"{INSTRUCTIONS_BEGIN}\nprecious\n{quoted}\nmore\n"

    # No real end marker, so nothing says where archy's text stops.
    with pytest.raises(InstallError, match="on a line of its own"):
        remove_instructions(existing)
    with pytest.raises(InstallError):
        upsert_instructions(existing)


def test_a_quoted_end_marker_inside_the_block_goes_with_the_real_one():
    inside = f"I wrote `{INSTRUCTIONS_END}` here."
    existing = f"top\n\n{INSTRUCTIONS_BEGIN}\n{inside}\n{INSTRUCTIONS_END}\nbottom\n"

    assert remove_instructions(existing) == "top\nbottom\n"
    assert upsert_instructions(existing) == f"top\n\n{instructions_block()}bottom\n"


@pytest.mark.parametrize("marker", [INSTRUCTIONS_BEGIN, INSTRUCTIONS_END])
def test_a_marker_quoted_in_prose_with_no_block_is_just_text(marker: str):
    existing = f"Archy uses `{marker}` as a fence.\n"

    assert remove_instructions(existing) == existing
    assert upsert_instructions(existing) == f"{existing}\n{instructions_block()}"
    assert remove_instructions(upsert_instructions(existing)) == existing


@pytest.mark.parametrize("space", ["  ", "\t", "\u00a0", "\f"], ids=["spaces", "tab", "nbsp", "ff"])
def test_whitespace_round_a_marker_still_leaves_it_alone_on_its_line(space: str):
    existing = f"{space}{INSTRUCTIONS_BEGIN}{space}\nold\n{INSTRUCTIONS_END}{space}\nmine\n"

    out = upsert_instructions(existing)

    assert "old" not in out and "mine" in out
    assert out.count(INSTRUCTIONS_BEGIN) == 1


@pytest.mark.parametrize("marker", [INSTRUCTIONS_BEGIN, INSTRUCTIONS_END])
@pytest.mark.parametrize("line", ["{} (managed)", "managed {}", "- {}", "{}\u200b"])
def test_a_marker_that_would_fence_and_has_text_on_one_side_is_refused(marker: str, line: str):
    """It could be a damaged fence or a quotation; guessing either loses lines."""
    existing = f"{INSTRUCTIONS_BEGIN}\nold\n{line.format(marker)}\nUSER\n{INSTRUCTIONS_END}\n"

    with pytest.raises(InstallError, match="shares its line"):
        upsert_instructions(existing)
    with pytest.raises(InstallError, match="shares its line"):
        remove_instructions(existing)


@pytest.mark.parametrize(
    "note", [f"{INSTRUCTIONS_END} is the closing fence", f"- {INSTRUCTIONS_END}"]
)
def test_an_end_marker_outside_any_block_does_not_block_a_reinstall(note: str):
    """Install used to succeed on such a file and then refuse every later run."""
    existing = f"{note}\n"

    installed = upsert_instructions(existing)

    assert upsert_instructions(installed) == installed
    assert remove_instructions(installed) == existing
    assert upsert_instructions(f"{installed}{note}\n") == f"{installed}{note}\n"


def test_a_bom_before_the_begin_marker_is_not_text():
    existing = f"\ufeff{instructions_block()}mine\n"

    assert upsert_instructions(existing) == existing
    assert remove_instructions(existing) == "\ufeffmine\n"


def test_removal_takes_the_marker_and_not_the_users_indentation_before_it():
    existing = f"mine\n  {INSTRUCTIONS_BEGIN}\nold\n{INSTRUCTIONS_END}\n"

    assert remove_instructions(existing) == "mine\n  "


def test_remove_instructions_takes_every_block_and_keeps_the_text_around_them():
    """A hand edit or a bad merge can leave two (#1094)."""
    block = instructions_block()
    existing = f"above\n\n{block}between\n\n{block}below\n"

    assert remove_instructions(existing) == "above\nbetween\nbelow\n"


def test_remove_instructions_returns_none_when_only_blocks_remain():
    block = instructions_block()

    assert remove_instructions(f"{block}\n{block}\n{block}") is None


def test_remove_instructions_leaves_a_blank_file_with_no_block_alone():
    assert remove_instructions("\n\n") == "\n\n"


def test_remove_instructions_leaves_an_empty_file_alone():
    """Nothing of archy's is in it, so it is not archy's to delete (#1106)."""
    assert remove_instructions("") == ""
    assert remove_instructions(None) is None


def test_the_instruction_block_tells_no_one_to_call_archy_before_an_edit():
    """#1258: the block is the one archy text a model reads as an instruction. Its
    only directive is the check after edits; the lookups are listed by what they
    answer, with no "before", "always" or "if you ..., call ..." around them."""
    from archy.install.base import INSTRUCTIONS_BODY

    lowered = INSTRUCTIONS_BODY.lower()
    for phrase in ("before editing", "before you", "always", "to settle", "cheaper"):
        assert phrase not in lowered, phrase
    assert "Using it while you work is optional." in INSTRUCTIONS_BODY
    directives = [line for line in INSTRUCTIONS_BODY.splitlines() if ", call `" in line]
    assert directives == [
        "After edits, call `archy_diff` and read `summary.headline` first. It compares"
    ]
    for tool in ("archy_impact", "archy_check", "archy_module_view", "archy_conventions"):
        assert f"- `{tool}" in INSTRUCTIONS_BODY, tool
