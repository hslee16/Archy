"""Projects that reach the optional branches of each payload, for the CLI/MCP key test.

One project breaks every rule `check` knows at once, so that no list of rows is
empty on either surface (`test_surface_key_parity.py` fails when one is).
"""

from __future__ import annotations

from pathlib import Path

from tests.git_helpers import git, init_git_repo

_CONFIG = """\
layers:
  ui:
    modules: ['pkg.ui.**']
  core:
    modules: ['pkg.core.**']
  data:
    modules: ['pkg.data.**']
  util:
    modules: ['pkg.util']
  ghost:
    modules: ['registry']
forbid:
  - {from: core, to: ui, reason: core stays headless}
required:
  - {source: 'pkg.commands.*', must_reach: pkg.registry, reason: commands register}
sdp:
  enabled: true
min_layers_present: 5
"""


def _body(name: str, op: str = "+") -> str:
    return (
        f"def {name}(values, limit):\n"
        "    total = 0\n"
        "    for value in values:\n"
        "        if value > limit:\n"
        f"            total = total {op} value * 2\n"
        "        elif value < 0:\n"
        "            total = total - value\n"
        "        else:\n"
        "            total = total + 1\n"
        "    return total\n"
    )


def _family(*names: str) -> str:
    """An exception base and its subclasses, which share one constant."""
    head = f"class {names[0]}(Exception):\n    code = 1\n"
    return head + "".join(f"class {n}({names[0]}):\n    code = 2\n" for n in names[1:])


# What `conventions` reads: two exception families with a partial `__all__` and
# a partial doc, a registry, per-surface helpers, an exit gate, model config,
# and `pkg.v1` restating its parent's module names.
_CLI = """\
import sys

from pkg import registry

__all__ = ["OneError", "run"]


class OneError(Exception):
    pass


class TwoError(Exception):
    pass


class ThreeError(Exception):
    pass


def _row_to_text():
    pass


def _row_to_json():
    pass


def run(strict):
    if strict:
        sys.exit(2)
"""

_CONVENTIONS = {
    "pkg/cli.py": _CLI,
    "pkg/http/__init__.py": (
        'from .errors import Error, NotFound\n__all__ = ["Error", "NotFound"]\n'
    ),
    "pkg/http/errors.py": _family("Error", "NotFound", "Timeout"),
    "pkg/db/__init__.py": "",
    "pkg/db/errors.py": _family("Error", "Deadlock", "Integrity"),
    "docs/errors.md": "`Error` and `NotFound`\n",
    "pkg/entries.py": "".join(f'{n} = Entry("{n.lower()}", level="low")\n' for n in "ABCD"),
    "pkg/models.py": "".join(
        f"class {n}(BaseModel):\n    model_config = ConfigDict(frozen=True)\n    x: int\n"
        for n in ("A", "B", "C")
    ),
    **{
        f"pkg/{prefix}{name}.py": "class Thing:\n    pass\n"
        for prefix in ("", "v1/")
        for name in ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")
    },
    "pkg/v1/__init__.py": "",
}


def _sources() -> dict[str, str]:
    return {
        **_CONVENTIONS,
        "archy.yaml": _CONFIG,
        "pkg/__init__.py": "",
        "pkg/ui/__init__.py": "",
        "pkg/ui/view.py": "import os\n" + _body("render_view"),
        "pkg/core/__init__.py": "",
        # Forbidden direction, and one half of a cycle.
        "pkg/core/engine.py": "from pkg.ui.view import render_view\nfrom pkg.core import state\n",
        "pkg/core/state.py": "from pkg.core.engine import render_view\nrender_view([], 1)\n"
        + _body("load_state"),
        "pkg/data/__init__.py": "",
        # `stable` has three importers and imports `volatile`, which has none
        # of its own and imports three things: a Stable Dependencies violation.
        "pkg/data/stable.py": "from pkg.data import volatile\n",
        "pkg/data/volatile.py": (
            "import pkg.data.x\nimport pkg.data.y\nimport pkg.data.z\n" + _body("load_rows")
        ),
        "pkg/data/x.py": "from pkg.data import stable\n" + _body("load_x", "-"),
        "pkg/data/near.py": _body("load_near") + "    limit += 1\n    return limit\n",
        "pkg/data/y.py": "from pkg.data import stable\n",
        "pkg/data/z.py": "from pkg.data import stable\nimport pkg.cli\n",
        "pkg/smells.py": _GONE + _DIRECTIVE + _LOUD + _MOVED,
        "pkg/util/__init__.py": "",
        "pkg/util/text.py": "class TextError(Exception):\n    pass\n",
        "pkg/util/num.py": "class NumError(Exception):\n    pass\n",
        "pkg/commands/__init__.py": "",
        "pkg/commands/run.py": (
            "import importlib\nfrom pkg.core import engine\n"
            'def load(name):\n    return importlib.import_module("pkg." + name)\n'
        ),
        "pkg/registry.py": (
            'import nsp.inner\nX = 1\ndef load(name):\n    return __import__("pkg.core." + name)\n'
        ),
        "nsp/inner/__init__.py": "",
        "pkg/broken.py": "def (:\n",
        # No `__init__.py`: a namespace gap.
        "pkg/gap/mod.py": "Y = 1\n",
        "tests/__init__.py": "",
        "tests/test_engine.py": "from pkg.core import engine\n",
    }


def write_tree(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def broken_project(root: Path) -> None:
    write_tree(root, _sources())


def parsed_project(root: Path) -> None:
    """`broken_project` without the syntax error, which import-linter refuses."""
    broken_project(root)
    (root / "pkg" / "broken.py").unlink()


# The one edited file `health --since` reads: a finding and a suppressed one.
_ENGINE = """\
from pkg.core import state


def wide(a, b, c, d, e):
    pass


# archy: disable=Excess Number of Function Arguments
def hushed(a, b, c, d, e):
    pass
"""


# Smells the baseline records, and what `restructure` turns each into: `gone` is
# cleared, `loud` loses its directive, `moved` changes file and body.
_DIRECTIVE = "# archy: disable=Excess Number of Function Arguments\n"
_GONE = "def gone(a, b, c, d, e):\n    pass\n"
_LOUD = "def loud(a, b, c, d, e):\n    pass\n"
_MOVED = "def moved(a, b, c, d, e):\n    pass\n"


def restructure(root: Path) -> None:
    """Resolve one finding of each kind, then add one of each."""
    (root / "pkg" / "data" / "y.py").unlink()
    broken = root / "pkg" / "broken.py"
    if broken.exists():
        broken.write_text("def (: # still\n")
    write_tree(
        root,
        {
            "pkg/core/engine.py": _ENGINE,
            "pkg/smells.py": _LOUD,
            "pkg/smells_moved.py": _MOVED.replace("pass", "return a"),
            "pkg/registry.py": "import nsp.inner\nimport pkg.data.volatile\nX = 1\n",
            "pkg/core/state.py": "X = 1\n",
            "pkg/data/stable.py": "",
            "pkg/commands/run.py": "import pkg.registry\n",
            "pkg/core/extra.py": "from pkg.ui import view\nfrom pkg.core import more\n",
            "pkg/core/more.py": "from pkg.core import extra\n",
            "pkg/commands/late.py": "import pkg.core.extra\n",
            "pkg/data/registry_user.py": "import pkg.data.volatile\n",
        },
    )


def history_project(root: Path) -> None:
    """`broken_project` with git history: two files that keep changing together,
    then one commit that restructures."""
    broken_project(root)
    init_git_repo(root)
    for turn in range(6):
        for name in ("pkg/core/engine.py", "pkg/ui/view.py"):
            path = root / name
            path.write_text(path.read_text() + f"# turn {turn}\n")
        git(root, "add", "-A")
        git(root, "commit", "-qm", f"turn {turn}")
    restructure(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "restructure")


BUILDERS = {"broken": broken_project, "history": history_project, "parsed": parsed_project}
