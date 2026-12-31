"""A sentence that begins with a field's name is prose, not the derived block (#1864).

The block has no delimiter. A line was taken for it when it began with a field name
and a space, so `--write` deleted `archy:owns is the field that ...` from a docstring
that explains the header format, and `--check` called the file stale.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from pydantic import ValidationError

from archy.cli import main
from archy.headers import ModuleHeader, render_header, split_block

SENTENCES = (
    "archy:owns is the field that lists public names.",
    "archy:gates tells you whether a finding fails.",
    "archy:mirrored-by names the modules that move with this one.",
    "archy:mirrored-by -> is how the arrow is written.",
    # The marker is there, but not after one name at the start of the value.
    "archy:mirrored-by lists what is also in other modules.",
    "archy:mirrored-by names a family, e.g. walk -> pkg.a",
)
DOC = '"""Explain.\n\n' + "\n".join(SENTENCES) + '\n\nEnd.\n"""\n'
CODE = "\n\ndef f():\n    pass\n"


def _headers(root: Path, action: str) -> Result:
    return CliRunner().invoke(main, ["conventions", str(root), "--emit-headers", action])


def _project(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    module = tmp_path / "pkg" / "prose_marker.py"
    module.write_text(DOC + CODE)
    return module


def test_write_adds_the_block_and_keeps_every_sentence(tmp_path: Path):
    module = _project(tmp_path)

    assert _headers(tmp_path, "--write").exit_code == 0

    written = module.read_text()
    assert written == DOC.replace('End.\n"""', 'End.\n\narchy:owns        f\n"""') + CODE
    assert _headers(tmp_path, "--check").exit_code == 0
    # A second write finds nothing to change.
    assert _headers(tmp_path, "--write").exit_code == 0
    assert module.read_text() == written


def test_the_block_below_the_sentences_is_still_replaced(tmp_path: Path):
    """The control: a real field line in the same docstring is the block, so the
    sentences are kept by their shape and not because nothing is recognised."""
    module = _project(tmp_path)
    stale = DOC.replace('End.\n"""', 'End.\n\narchy:owns        gone\n"""')
    module.write_text(stale + CODE)

    assert _headers(tmp_path, "--check").exit_code == 1
    assert _headers(tmp_path, "--write").exit_code == 0

    written = module.read_text()
    assert "archy:owns        gone" not in written
    assert written == DOC.replace('End.\n"""', 'End.\n\narchy:owns        f\n"""') + CODE


# Not what the renderer writes either: a value starts in the label's column.
MISALIGNED = (
    "archy:owns         one space too many",
    "archy:gates        exit 1 (hardcoded)",
    "archy:owns        \tf",
    "archy:owns        ",
    "archy:mirrored-byzq -> pkg.a",
    "archy:mirrored-by  -> pkg.a",
    "archy:mirrored-by walk ->pkg.a",
    "archy:mirrored-by walk  -> pkg.a",
    "archy:mirrored-by walk\t-> pkg.a",
    "archy:mirrored-by Walk ALSO IN pkg.a",
)


@pytest.mark.parametrize("sentence", SENTENCES + MISALIGNED)
def test_a_sentence_is_prose(sentence: str):
    assert split_block(sentence) == ([], [sentence])


FIELDS = {
    "owns": {"owns": ("f", "g")},
    "gates": {"gates": ("exit 1 (hardcoded)",)},
    "a consumer family": {"mirrored_by": ("walk -> pkg.a, pkg.b",)},
    "a mirrored class": {"mirrored_by": ("Thing also in pkg.b",)},
    "all three, wrapped": {
        "owns": tuple(f"name_{n}" for n in range(30)),
        "mirrored_by": tuple(f"walk_{n} -> pkg.a, pkg.b" for n in range(8)),
        "gates": ("exit 1 (flag:--strict)", "non-zero exit (hardcoded)"),
    },
}


@pytest.mark.parametrize("fields", FIELDS.values(), ids=FIELDS.keys())
def test_every_line_the_renderer_writes_is_read_back_as_the_block(fields: dict):
    block = render_header(ModuleHeader(module="m", path="m.py", **fields))

    assert block
    assert split_block(f"Prose.\n\n{block}\n") == (block.split("\n"), ["Prose.", ""])


@pytest.mark.parametrize(
    "value", ["pkg.a", "walk pkg.a", "-> pkg.a", "", "two words -> pkg.a", " walk -> pkg.a"]
)
def test_a_mirror_value_the_reader_would_not_know_is_refused(value: str):
    """Written, it would read as prose on the next run and never be replaced."""
    with pytest.raises(ValidationError, match="also in"):
        ModuleHeader(module="m", path="m.py", mirrored_by=(value,))
