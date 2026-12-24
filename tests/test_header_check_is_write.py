"""`--check` passes exactly when `--write` would change no byte (#1610)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.header_files import header_is_current, read_source, rewritten

BLOCK = "archy:owns        pub_a"
BODY = "\n\ndef pub_a():\n    pass\n"


@pytest.mark.parametrize(
    "docstring",
    [
        f'"""Doc.\n\n{BLOCK}\n"""',
        f'"""Doc.\n\n{BLOCK}   \n"""',
        f'"""Doc.\n\n{BLOCK}\n\nMore prose.\n"""',
        f'"""Doc.\n\n{BLOCK}\n\n\n"""',
        f'"""Doc.\n\n\n\n{BLOCK}\n"""',
        f'"""{BLOCK}"""',
        f'"""{BLOCK}\n"""',
        '"""Doc."""',
        '"""Doc.\n\narchy:owns        old_name\n"""',
    ],
)
def test_check_and_write_agree_and_write_converges(tmp_path: Path, docstring: str):
    path = tmp_path / "m.py"
    path.write_text(docstring + BODY)

    data = rewritten(read_source(path), BLOCK)

    assert header_is_current(read_source(path), BLOCK) is (data is None)
    if data is not None:
        path.write_bytes(data)
    assert header_is_current(read_source(path), BLOCK)


def test_a_block_spelled_with_escapes_is_refused_by_name(tmp_path: Path):
    path = tmp_path / "m.py"
    path.write_text('"Doc.\\n\\narchy:owns        old_name\\n"\n' + BODY)

    for call in (header_is_current, rewritten):
        with pytest.raises(ValueError, match="escapes"):
            call(read_source(path), BLOCK)
