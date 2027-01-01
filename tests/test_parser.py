from __future__ import annotations

from pathlib import Path

import pytest

from archy.parser import parse_file, parse_source


def test_deeply_concatenated_all_keeps_every_name_in_source_order():
    names = tuple(f"n{i}" for i in range(2000))
    source = "__all__ = " + " + ".join(f"['{name}']" for name in names)

    assert parse_source(source.encode()).star_names == names


def test_extracts_simple_import():
    result = parse_source(b"import os\n")
    assert [(r.module, r.is_relative) for r in result.imports] == [("os", False)]
    assert not result.has_errors


def test_extracts_dotted_import():
    result = parse_source(b"import xml.etree.ElementTree\n")
    assert [r.module for r in result.imports] == ["xml.etree.ElementTree"]


def test_extracts_aliased_import():
    result = parse_source(b"import numpy as np\n")
    assert [r.module for r in result.imports] == ["numpy"]


def test_extracts_from_import():
    result = parse_source(b"from collections import OrderedDict\n")
    assert [(r.module, r.is_relative) for r in result.imports] == [("collections", False)]


def test_extracts_relative_imports():
    src = b"from . import sibling\nfrom ..pkg import thing\n"
    result = parse_source(src)
    assert [(r.module, r.is_relative) for r in result.imports] == [
        (".", True),
        ("..pkg", True),
    ]


@pytest.mark.parametrize(
    ("source", "module", "is_relative"),
    [
        pytest.param(b"from pkg . b import go\n", "pkg.b", False, id="from-absolute"),
        pytest.param(b"import pkg . c\n", "pkg.c", False, id="import-absolute"),
        pytest.param(b"from . d import go\n", ".d", True, id="from-relative"),
        pytest.param(b"from . \\\ne import go\n", ".e", True, id="from-continued"),
        pytest.param(b"import pkg . c as alias\n", "pkg.c", False, id="import-aliased"),
        pytest.param(b"from . . pkg . nested import go\n", "..pkg.nested", True, id="from-parent"),
    ],
)
def test_extracts_import_module_with_whitespace(source: bytes, module: str, is_relative: bool):
    compile(source, "<import fixture>", "exec")
    result = parse_source(source)
    assert not result.has_errors
    assert [(ref.module, ref.is_relative) for ref in result.imports] == [(module, is_relative)]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"])
def test_multiple_imports_preserve_order_by_line(newline: bytes):
    src = newline.join([b"import a", b"import b", b"from c import d", b""])
    result = parse_source(src)
    assert [r.line for r in result.imports] == [1, 2, 3]
    assert [r.module for r in result.imports] == ["a", "b", "c"]


def test_mixed_newlines_keep_imports_and_calls_on_their_physical_lines(tmp_path: Path):
    path = tmp_path / "mixed.py"
    path.write_bytes(b"# comment\rimport pkg.api\r\n\npkg.api.run()\r")
    result = parse_file(path)
    assert [(ref.module, ref.line) for ref in result.imports] == [("pkg.api", 2)]
    assert [(call.head, call.chain, call.line) for call in result.calls] == [
        ("pkg", ("api", "run"), 4)
    ]


def test_from_import_captures_alias():
    src = b"from x import a as b\n"
    result = parse_source(src)
    [ref] = result.imports
    assert ref.imported_names == ("a",)
    assert ref.imported_aliases == ("b",)


def test_from_import_mixed_aliases():
    src = b"from x import a, b as c, d\n"
    result = parse_source(src)
    [ref] = result.imports
    assert ref.imported_names == ("a", "b", "d")
    assert ref.imported_aliases == (None, "c", None)


def test_plain_import_has_no_aliases_tuple():
    src = b"from x import a\n"
    result = parse_source(src)
    [ref] = result.imports
    assert ref.imported_names == ("a",)
    assert ref.imported_aliases == (None,)


def test_partial_recovery_on_syntax_error():
    src = b"import a\nimport b\ndef !!!broken(:\n"
    result = parse_source(src)
    modules = [r.module for r in result.imports]
    assert "a" in modules
    assert "b" in modules
    assert result.has_errors


def test_ignores_string_literals_that_look_like_imports():
    src = b'x = "import os"\n'
    result = parse_source(src)
    assert result.imports == ()


def test_wildcard_import_records_module_with_no_names():
    result = parse_source(b"from os import *\n")
    assert len(result.imports) == 1
    ref = result.imports[0]
    assert ref.module == "os"
    assert ref.imported_names == ()


def test_conditional_imports_are_extracted():
    src = b"if True:\n    import sys\nelse:\n    from os import path\n"
    result = parse_source(src)
    modules = {r.module for r in result.imports}
    assert modules == {"sys", "os"}


def test_function_local_imports_are_extracted():
    src = b"def f():\n    import json\n    from collections import OrderedDict\n"
    result = parse_source(src)
    modules = {r.module for r in result.imports}
    assert modules == {"json", "collections"}


def test_multiple_names_from_same_module():
    result = parse_source(b"from os.path import join, sep, dirname\n")
    assert len(result.imports) == 1
    ref = result.imports[0]
    assert ref.module == "os.path"
    assert set(ref.imported_names) == {"join", "sep", "dirname"}


def test_aliased_from_import():
    result = parse_source(b"from numpy import ndarray as ND\n")
    ref = result.imports[0]
    assert ref.module == "numpy"
    assert ref.imported_names == ("ndarray",)


# --- call extraction --------------------------------------------------------


def test_extracts_bare_call():
    result = parse_source(b"foo()\n")
    assert [(c.head, c.chain, c.line) for c in result.calls] == [("foo", (), 1)]


def test_extracts_attribute_call_chain():
    result = parse_source(b"mod.sub.foo(1, 2)\n")
    assert [(c.head, c.chain) for c in result.calls] == [("mod", ("sub", "foo"))]


def test_skips_self_and_cls_and_super():
    result = parse_source(b"class A:\n  def m(self):\n    self.x()\n    cls.y()\n    super().z()\n")
    assert result.calls == ()


def test_skips_common_builtins():
    result = parse_source(b"print('x')\nlen([])\nisinstance(x, int)\n")
    assert result.calls == ()


def test_an_imported_name_that_shadows_a_builtin_is_a_call():
    # `from . import filter` binds `filter` to a module, so `filter.apply()` is a call into it,
    # not the builtin. The same holds for `map` and `type` (#1209).
    src = (
        b"from . import filter\n"
        b"from .utils import map\n"
        b"from .kinds import type\n"
        b"filter.apply()\n"
        b"map.run()\n"
        b"type.check()\n"
    )
    result = parse_source(src)
    assert [(c.head, c.chain) for c in result.calls] == [
        ("filter", ("apply",)),
        ("map", ("run",)),
        ("type", ("check",)),
    ]


def test_a_plain_import_binds_its_name_for_a_builtin_head():
    result = parse_source(b"import filter\nfilter.apply()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("filter", ("apply",))]


def test_a_dotted_import_with_alias_binds_the_alias():
    result = parse_source(b"import x.y as filter\nfilter.apply()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("filter", ("apply",))]


def test_a_dotted_import_binds_its_first_segment():
    result = parse_source(b"import filter.sub\nfilter.apply()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("filter", ("apply",))]


def test_a_type_checking_import_does_not_bind_a_builtin_name():
    # The import under `if TYPE_CHECKING:` never runs, so `list()` is still the builtin.
    src = (
        b"from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg.b import list\nlist()\n"
    )
    assert parse_source(src).calls == ()


def test_an_aliased_import_does_not_bind_the_builtin_name():
    # `as flt` binds `flt`, not `filter`: `filter(...)` is still the builtin and is skipped.
    result = parse_source(b"from . import filter as flt\nfilter(x)\nflt.apply()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("flt", ("apply",))]


def test_a_builtin_is_still_skipped_when_the_file_does_not_import_it():
    result = parse_source(b"from . import other\nfilter(x)\nmap(f, xs)\nother.run()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("other", ("run",))]


def test_skips_subscript_and_nested_call_function_expressions():
    # The outer call in `arr[0]()`, `f()()`, and `(lambda: 1)()` all have
    # non-identifier function heads and drop. The inner `f()` in `f()()`
    # *is* a valid bare-identifier call and survives - that's correct.
    result = parse_source(b"arr[0]()\nf()()\n(lambda: 1)()\n")
    assert [(c.head, c.chain) for c in result.calls] == [("f", ())]


def test_nested_call_inner_arg_is_extracted():
    # f(g()) - outer head is f, inner is g; both captured separately.
    result = parse_source(b"f(g(1))\n")
    heads = sorted((c.head, c.chain) for c in result.calls)
    assert heads == [("f", ()), ("g", ())]


def test_method_chain_only_resolves_leftmost_identifier():
    # a.b().c() - outer call's function is attribute(call.c), not an
    # identifier chain, so it drops. Inner call (a.b) is captured.
    result = parse_source(b"a.b().c()\n")
    heads = [(c.head, c.chain) for c in result.calls]
    assert heads == [("a", ("b",))]


def test_keyword_args_do_not_confuse_extraction():
    result = parse_source(b"foo(key=value, other=bar())\n")
    heads = sorted((c.head, c.chain) for c in result.calls)
    assert heads == [("bar", ()), ("foo", ())]


def test_calls_inside_function_body_are_extracted():
    src = b"def go():\n    helper.run(42)\n    return helper.done()\n"
    result = parse_source(src)
    heads = sorted({(c.head, c.chain) for c in result.calls})
    assert heads == [("helper", ("done",)), ("helper", ("run",))]


def test_parse_file_honours_a_latin1_cookie(tmp_path: Path):
    """PEP 263: the cookie names the codec, so the file parses instead of
    reaching tree-sitter as bytes a UTF-8 grammar cannot read (#649)."""
    src = '# -*- coding: latin-1 -*-\nGREETING = "Ol\xe1, caf\xe9"\nimport os\n'
    path = tmp_path / "legacy.py"
    path.write_bytes(src.encode("latin-1"))
    with pytest.raises(UnicodeDecodeError):
        path.read_bytes().decode("utf-8")  # the fixture must exercise the bug
    result = parse_file(path)
    assert not result.has_errors
    assert [(r.module, r.is_relative) for r in result.imports] == [("os", False)]


def test_parse_file_honours_a_shift_jis_cookie_whose_text_holds_0x5c(tmp_path: Path):
    """The last byte of 能 is 0x5C in Shift-JIS; to a UTF-8 grammar that byte is
    a backslash escaping the closing quote, so the string never ends (#649)."""
    src = "# -*- coding: shift_jis -*-\nLABEL = '機能'\nfrom pkg import b\n"
    path = tmp_path / "a.py"
    path.write_bytes(src.encode("shift_jis"))
    assert b"\x5c'" in path.read_bytes()  # the raw damage the fix exists for
    result = parse_file(path)
    assert not result.has_errors
    assert [(r.module, r.imported_names) for r in result.imports] == [("pkg", ("b",))]


def test_parse_file_survives_a_cookie_naming_an_unknown_codec(tmp_path: Path):
    """A broken cookie is one unparseable file among the whole tree a scan
    walks, so parse_file degrades to the raw bytes instead of raising (#649)."""
    path = tmp_path / "bad.py"
    path.write_bytes(b"# -*- coding: no-such-codec -*-\nimport os\n")
    result = parse_file(path)
    assert [(r.module, r.is_relative) for r in result.imports] == [("os", False)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # The two spellings of the guard, and only the `if` body counts.
        ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import x\n", True),
        ("import typing\nif typing.TYPE_CHECKING:\n    import x\n", True),
        ("if TYPE_CHECKING:\n    from x import y\n", True),
        # `else:` runs when the guard is false, so it is a plain import.
        ("if TYPE_CHECKING:\n    pass\nelse:\n    import x\n", False),
        ("if TYPE_CHECKING:\n    pass\nelif other:\n    import x\n", False),
        # Nested guards and try blocks still sit under the guard.
        (
            "if TYPE_CHECKING:\n    try:\n        import x\n    except OSError:\n        pass\n",
            True,
        ),
        # A `def` under the guard is never made, so its body never runs (#1827).
        ("if TYPE_CHECKING:\n    def f():\n        import x\n", True),
        ("def f():\n    if TYPE_CHECKING:\n        import x\n", True),
        ("def f():\n    import x\n", False),
        ("if TYPE_CHECKING:\n    pass\nelse:\n    def f():\n        import x\n", False),
        # A test that is not always false: fail safe toward a plain import.
        ("if not TYPE_CHECKING:\n    import x\n", False),
        ("if TYPE_CHECKING or other:\n    import x\n", False),
        ("if other.TYPE_CHECKING:\n    import x\n", False),
        ("import x\n", False),
    ],
)
def test_import_type_checking_flag(source: str, expected: bool):
    """`ImportRef.type_checking` is True only where the import never runs."""
    [ref] = [r for r in parse_source(source.encode()).imports if r.module == "x"]
    assert ref.type_checking is expected


GUARD = "    import x\n"
# Each import of `x` here never runs (#1827).
NEVER_RUNS = {
    "typing_extensions": "import typing_extensions\nif typing_extensions.TYPE_CHECKING:\n" + GUARD,
    "a renamed module": "import typing as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "a renamed flag": "from typing import TYPE_CHECKING as TC\nif TC:\n" + GUARD,
    "a renamed flag among others": "from typing import (Any, TYPE_CHECKING as TC)\nif TC:\n"
    + GUARD,
    "parentheses": "if (TYPE_CHECKING):\n" + GUARD,
    "renamed the same way twice": "import typing as t\nimport typing as t\nif t.TYPE_CHECKING:\n"
    + GUARD,
    "renamed the same way in a function": "import typing as t\ndef f():\n    import typing as t\n"
    "if t.TYPE_CHECKING:\n" + GUARD,
    "63 parentheses": "if " + "(" * 63 + "TYPE_CHECKING" + ")" * 63 + ":\n" + GUARD,
    "either home under a try": "try:\n    import typing as t\nexcept ImportError:\n"
    "    import typing_extensions as t\nif t.TYPE_CHECKING:\n" + GUARD,
    # Only the operators of the test count toward the depth, not what they join.
    "a deep call beside the flag": "if TYPE_CHECKING and "
    + "f(" * 70
    + "1"
    + ")" * 70
    + ":\n"
    + GUARD,
    "as deep as is read": "if " + "not " * 62 + "TYPE_CHECKING:\n" + GUARD,
    "renamed under a try": "try:\n    import typing as t\nexcept ImportError:\n    pass\n"
    "if t.TYPE_CHECKING:\n" + GUARD,
    "and, flag first": "if TYPE_CHECKING and sys:\n" + GUARD,
    "and, flag second": "if sys and TYPE_CHECKING:\n" + GUARD,
    "or of two flags": "if TYPE_CHECKING or typing.TYPE_CHECKING:\n" + GUARD,
    "not not": "if not (not TYPE_CHECKING):\n" + GUARD,
    "elif": "if other:\n    pass\nelif TYPE_CHECKING:\n" + GUARD,
    "else of not": "if not TYPE_CHECKING:\n    pass\nelse:\n" + GUARD,
    "elif after not": "if not TYPE_CHECKING:\n    pass\nelif other:\n" + GUARD,
    "else after an elif not": "if other:\n    pass\nelif not TYPE_CHECKING:\n    pass\nelse:\n"
    + GUARD,
    "else of not, or": "if not TYPE_CHECKING or other:\n    pass\nelse:\n" + GUARD,
    "else after not and an elif": "if not TYPE_CHECKING:\n    pass\nelif other:\n    pass\nelse:\n"
    + GUARD,
    "after a guard inside a guard": "if TYPE_CHECKING:\n    if TYPE_CHECKING:\n        pass\n"
    + GUARD,
    "a guard inside a branch above a guarded one": "if other:\n    if TYPE_CHECKING:\n    "
    + GUARD
    + "elif TYPE_CHECKING:\n    pass\n",
    "else of not and": "if not (TYPE_CHECKING and other):\n    pass\nelse:\n" + GUARD,
}


@pytest.mark.parametrize("source", NEVER_RUNS.values(), ids=NEVER_RUNS.keys())
def test_an_import_under_another_spelling_of_the_guard_never_runs(source: str):
    [ref] = [r for r in parse_source(source.encode()).imports if r.module == "x"]
    assert ref.type_checking is True


# Each import of `x` here can run: the test is not always false, or a branch above can be skipped.
CAN_RUN = {
    "another module renamed": "import other as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "another name renamed": "from typing import Any as TC\nif TC:\n" + GUARD,
    "a flag from elsewhere renamed": "from other import TYPE_CHECKING as TC\nif TC:\n" + GUARD,
    "and of two nots": "if not TYPE_CHECKING and other:\n    pass\nelse:\n" + GUARD,
    "else of not or": "if not (TYPE_CHECKING or other):\n    pass\nelse:\n" + GUARD,
    "and inside or": "if other and (other or TYPE_CHECKING):\n" + GUARD,
    "the if of a not": "if not TYPE_CHECKING:\n" + GUARD,
    "elif not": "if other:\n    pass\nelif not TYPE_CHECKING:\n" + GUARD,
    "if before a later not": "if other:\n" + GUARD + "elif not TYPE_CHECKING:\n    pass\n",
    "elif before a later not": "if other:\n    pass\nelif other:\n"
    + GUARD
    + "elif not TYPE_CHECKING:\n    pass\n",
    # Never reached either, but only an `if` is read: unsure answers "it runs".
    "else of while not": "while not TYPE_CHECKING:\n    pass\nelse:\n" + GUARD,
    "else of a loop": "for a in b:\n    if not TYPE_CHECKING:\n        break\nelse:\n" + GUARD,
    "else of a try": "try:\n    pass\nexcept OSError:\n    pass\nelse:\n" + GUARD,
    "after the guard": "if TYPE_CHECKING:\n    pass\nimport x\n",
    # A renamed flag is believed only when the module itself binds it, once (#2165 review).
    "typing from elsewhere": "from six.moves import typing as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "a relative typing": "from . import typing as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "renamed in a function": "def g():\n    from typing import TYPE_CHECKING as TC\nif TC:\n"
    + GUARD,
    "renamed in a class": "class C:\n    import typing as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "the name renamed twice": "import typing as t\nimport os as t\nif t.TYPE_CHECKING:\n" + GUARD,
    "the name imported too": "import typing as t\nimport t.sub\nif t.TYPE_CHECKING:\n" + GUARD,
    "the flag imported too": "from typing import TYPE_CHECKING as T\nfrom other import T\nif T:\n"
    + GUARD,
    # Too deep to read answers "it runs" and does not end the scan.
    "one level deeper than is read": "if " + "not " * 64 + "TYPE_CHECKING:\n" + GUARD,
    # A function or class that rebinds the name tests its own (#2165 review, round 3).
    "rebound and tested in a function": "from typing import TYPE_CHECKING as TC\ndef f():\n"
    "    from os import path as TC\n    if TC:\n    " + GUARD,
    "rebound and tested in a class": "import typing as t\nclass C:\n    import os as t\n"
    "    if t.TYPE_CHECKING:\n    " + GUARD,
    "rebound in a function": "import typing as t\ndef f():\n    import os as t\n"
    "if t.TYPE_CHECKING:\n" + GUARD,
    "renamed and used in a function": "def f():\n    import typing as t\n"
    "    if t.TYPE_CHECKING:\n    " + GUARD,
    "a test of 3,000 operands": "if " + " or ".join(["other"] * 3000) + ":\n" + GUARD,
    "a test of 1,500 nots": "if " + "not " * 1500 + "TYPE_CHECKING:\n" + GUARD,
}


@pytest.mark.parametrize("source", CAN_RUN.values(), ids=CAN_RUN.keys())
def test_an_import_that_can_run_is_a_plain_import(source: str):
    [ref] = [r for r in parse_source(source.encode()).imports if r.module == "x"]
    assert ref.type_checking is False


def test_an_import_call_under_a_renamed_guard_never_runs():
    source = (
        b"import importlib\nimport typing as t\n"
        b"if t.TYPE_CHECKING:\n    importlib.import_module('x')\n"
    )
    [ref] = parse_source(source).dynamic_imports
    assert (ref.module, ref.type_checking, ref.deferred) == ("x", True, False)


def test_a_local_import_under_the_guard_is_both_deferred_and_never_run():
    source = b"if TYPE_CHECKING:\n    def f():\n        import x\n"
    [ref] = parse_source(source).imports
    assert (ref.type_checking, ref.deferred) == (True, True)


def test_a_call_is_flagged_when_its_branch_never_runs():
    source = b"import m\nif TYPE_CHECKING:\n    m.a()\nelse:\n    m.b()\nm.c()\n"
    flags = {call.chain: call.type_checking for call in parse_source(source).calls}
    assert flags == {("a",): True, ("b",): False, ("c",): False}


def test_a_name_bound_under_a_renamed_guard_is_not_a_module_binding():
    """`bindings` leaves out what only a type checker sees, whatever the guard's spelling."""
    source = b"import typing as t\nif t.TYPE_CHECKING:\n    a = 1\nelse:\n    b = 2\n"
    assert [name for name, _ in parse_source(source).bindings] == ["b"]


def test_type_checking_flag_marks_every_name_of_a_guarded_from_import():
    refs = parse_source(b"if TYPE_CHECKING:\n    import a, b\n").imports
    assert [(r.module, r.type_checking) for r in refs] == [("a", True), ("b", True)]


# PEP 810 `lazy import` and PEP 696 type-parameter defaults (#526). The pinned
# tree-sitter-python leaves an ERROR node for each and recovers the rest, so the edges are
# right and only `has_errors` is wrong.


def _error_nodes(source: bytes) -> list[bytes]:
    from tree_sitter import Parser

    from archy.parse_strings import PY_LANGUAGE

    found: list[bytes] = []
    stack = [Parser(PY_LANGUAGE).parse(source).root_node]
    while stack:
        node = stack.pop()
        if node.type == "ERROR":
            found.append(node.text or b"")
        stack.extend(node.children)
    return found


@pytest.mark.parametrize(
    ("source", "modules"),
    [
        (b"lazy import os\n", ["os"]),
        (b"lazy from a.b import c\n", ["a.b"]),
        (b"lazy import a.b as x, c\n", ["a.b", "c"]),
        (b"lazy from . import z\n", ["."]),
        (b"lazy from x import (\n    y,\n    z,\n)\n", ["x"]),
        (b"if flag:\n    lazy import os\n", ["os"]),
        (b"class D[T = str]: ...\n", []),
        (b"def f[T = int](x): ...\n", []),
        (b"class E[*Ts = *tuple[int]]: ...\n", []),
        (b"def f[T: int = int](): ...\n", []),
        (b"def f[T: (int, str) = int](): ...\n", []),
        (b"def f[**P = [int]](): ...\n", []),
        (b"def f[*Ts = int](): ...\n", []),
        (b"class C[**P = [int, str]]: ...\n", []),
        (b"type X[T: int = int] = list[T]\n", []),
        (b"def f[T: int = (int, str)](): ...\n", []),
        (b"def f[T: int = list[int]](): ...\n", []),
    ],
)
def test_a_known_grammar_gap_is_not_a_parse_error(source: bytes, modules: list[str]):
    # The fixture must really trip the pinned grammar, or this test stops testing when a
    # grammar bump fixes it: delete the shim in parser.py then.
    assert _error_nodes(source)

    result = parse_source(source)

    assert not result.has_errors
    assert [r.module for r in result.imports] == modules


@pytest.mark.parametrize(
    "source",
    [
        b"lazy import os\ndef f(:\n",  # the exemption is the one node, not the file
        b"def f(:\n",
        b"lazy import 1\n",  # an ERROR on the import itself
        b"class G[T = ]: ...\n",  # a default with no value
        b"def f[T: int = 1 +](): ...\n",  # an incomplete default
        b"def f[T: = int](): ...\n",  # a bound with no type
        b"lazy def f(): pass\n",  # `lazy` before something that is not an import
        b"class G[T U]: ...\n",  # a name with no `=`
        b"foo import os\n",  # an ERROR before an import that is not the word `lazy`
        b"class G[T \\ int]: ...\n",  # a name beside something that is not `=`
    ],
)
def test_a_real_syntax_error_beside_a_grammar_gap_still_counts(source: bytes):
    assert parse_source(source).has_errors


@pytest.mark.parametrize("source", [b"lazy = 1\n", b"lazy\n", b"x = lazy\nimport os\n"])
def test_the_word_lazy_elsewhere_is_ordinary_code(source: bytes):
    assert not parse_source(source).has_errors
    assert not _error_nodes(source)  # no exemption was needed, so none was taken
