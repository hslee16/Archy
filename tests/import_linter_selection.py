"""Which test files reach import-linter, and so must run on its newest minor (#1887).

CI's `import-linter range top` legs run `pytest -m import_linter`;
`conftest.py` puts that marker on every test in a file this module picks. The
legs used to run the whole suite, twice, to prove one thing: that archy's
wrapper still works on the newest import-linter the declared range admits
(#765).
"""

from __future__ import annotations

import re
from pathlib import Path

# archy reaches import-linter only through `archy contracts` and
# `check --contracts`, so a file that never says "contracts" cannot reach it.
# Reading the source over-selects on a mention in a comment, which only costs
# seconds; missing a file costs an unnoticed break.
_REACHES_IMPORT_LINTER = re.compile(r"contracts|import[-_]?linter|\bgrimp\b", re.IGNORECASE)


def uses_import_linter(path: Path) -> bool:
    return bool(_REACHES_IMPORT_LINTER.search(path.read_text(encoding="utf-8")))
