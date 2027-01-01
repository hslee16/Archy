"""A call on a function's own name is not a call into the module of that name (#1578)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from tree_sitter import Node

from archy import parse_shadowing
from archy.graph import build_graph
from archy.parser import parse_source


def _heads(body: str) -> list[str]:
    result = parse_source(f"import app\n{body}".encode())
    return [call.head for call in result.calls if call.head == "app"]


@pytest.mark.parametrize(
    "body",
    [
        "def f(app):\n    app.config.update()\n",
        "def f(app=None):\n    app.config.update()\n",
        "def f(app: App):\n    app.config.update()\n",
        "def f(app: App = None):\n    app.config.update()\n",
        "def f(*app):\n    app.count()\n",
        "def f(**app):\n    app.get()\n",
        "g = lambda app: app.run()\n",
        "def f():\n    app = make()\n    app.config.update()\n",
        "def f():\n    app.run()\n    app = make()\n",
        "def f():\n    app: App\n    app.run()\n",
        "def f():\n    app += more\n    app.run()\n",
        "def f():\n    a, (app, b) = make()\n    app.run()\n",
        "def f():\n    for app in apps:\n        app.run()\n",
        "def f():\n    with open(p) as app:\n        app.read()\n",
        "def f():\n    try:\n        pass\n    except E as app:\n        app.add_note('x')\n",
        "def f():\n    if (app := make()):\n        app.run()\n",
        "def f():\n    [x for x in y if (app := x)]\n    app.run()\n",
        "def f():\n    def app():\n        pass\n    app()\n",
        "def f():\n    class app:\n        pass\n    app.run()\n",
        "def f(app):\n    def g():\n        app.run()\n",
        "def f():\n    app.run()\n    del app\n",
        "def f():\n    del x, app\n    app.run()\n",
        "def f(v):\n    match v:\n        case app:\n            app.run()\n",
        "def f(v):\n    match v:\n        case _ as app:\n            app.run()\n",
        "def f(v):\n    match v:\n        case [*app]:\n            app.run()\n",
        "def f(v):\n    match v:\n        case {**app}:\n            app.run()\n",
        "def f(v):\n    match v:\n        case C(real=app):\n            app.run()\n",
        "def f(v):\n    match v:\n        case (app, b):\n            app.run()\n",
        "def f():\n    def g(a=(app := 1)):\n        pass\n    app.run()\n",
        "def f():\n    class C((app := object)):\n        pass\n    app.mro()\n",
        "def f(app):\n    class C:\n        def g(self):\n            app.run()\n",
        "def f(app):\n    class C:\n        import app\n        def g(self):\n"
        "            app.run()\n",
        "def f():\n    app = None\n    def g():\n        import app\n    app.run()\n",
        "def f(app):\n    class C:\n        import app\n        [app.a() for y in z]\n",
        "def f(app):\n    class C:\n        app = 1\n        [app.a() for y in z]\n",
        "def f(app):\n    def g():\n        nonlocal app\n        app.run()\n",
        "[app.run() for app in apps]\n",
        "{app.run(): 1 for app in apps}\n",
        "(x for app in apps for x in app.items())\n",
        "[x for app in apps if app.ready()]\n",
    ],
)
def test_a_name_the_scope_binds_is_not_the_import(body: str) -> None:
    assert _heads(body) == []


@pytest.mark.parametrize(
    "body",
    [
        "def f():\n    app.run()\n",
        "def f(x=app.default()):\n    app = 1\n",
        "def f(x: app.Type() = 1):\n    app = 1\n",
        "@app.route()\ndef f(app):\n    pass\n",
        "def f(other):\n    other.app = 1\n    app.run()\n",
        "def f():\n    app[0] = 1\n    app.run()\n",
        "def f():\n    global app\n    app = make()\n    app.run()\n",
        "def f():\n    import app\n    app.run()\n",
        "def f():\n    try:\n        from x import app\n"
        "    except ImportError:\n        app = None\n    app.run()\n",
        "def f():\n    import app.sub\n    app.run()\n",
        "def f():\n    from x import y as app\n    app.run()\n",
        "def f():\n    try:\n        import app.sub\n"
        "    except ImportError:\n        app = None\n    app.run()\n",
        "def f():\n    def g(app):\n        pass\n    app.run()\n",
        "def f():\n    class C:\n        app = 1\n    app.run()\n",
        "def f():\n    [app for app in apps]\n    app.run()\n",
        "[x for app in app.all() for x in app]\n",
        "app = make()\napp.run()\n",
        "def f(app):\n    class C:\n        import app\n        app.run()\n",
        "def f(app):\n    class C:\n        global app\n        app.run()\n",
        "def f(app):\n    class C:\n        app = z\n        app.run()\n",
        "def f(app):\n    class C:\n        import app\n"
        "        def g(self, x=app.a()):\n            pass\n",
        "def f(app):\n    class C:\n        import app\n        g = lambda x=app.a(): x\n",
        "def f(app):\n    class C:\n        import app\n"
        "        def g(self) -> app.T():\n            pass\n",
        "def f():\n    app = None\n    def g():\n        nonlocal app\n        import app\n"
        "    app.run()\n",
        "def f(v):\n    match v:\n        case app.X:\n            app.run()\n",
        "def f(v):\n    match v:\n        case app():\n            app.run()\n",
        "def f(v):\n    with x as y:\n        app.run()\n",
        "def f():\n    app = None\n    def g():\n        def h():\n"
        "            nonlocal app\n            import app\n    app.run()\n",
        "def f():\n    app = None\n    class C:\n        def g(self):\n"
        "            nonlocal app\n            import app\n    app.run()\n",
        "def f():\n    app = None\n    class C:\n        nonlocal app\n"
        "        import app\n    app.run()\n",
        "def f(app):\n    class C:\n        import app\n        [x for x in app.all()]\n",
    ],
)
def test_a_name_that_is_still_the_import_keeps_its_call(body: str) -> None:
    assert _heads(body) == ["app"]


def test_a_parameter_hides_a_name_imported_only_for_type_checking() -> None:
    source = b"if TYPE_CHECKING:\n    import app\ndef f(app):\n    app.run()\n"

    assert [call.head for call in parse_source(source).calls] == []


def test_a_long_class_body_reads_its_bindings_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading the body once per call took 36 s for 2000 calls."""
    built: list[str] = []
    original = parse_shadowing._Bindings.__init__

    def counting(self: parse_shadowing._Bindings, scope: Node) -> None:
        built.append(scope.type)
        original(self, scope)

    monkeypatch.setattr(parse_shadowing._Bindings, "__init__", counting)

    calls = parse_source(b"import app\nclass C:\n" + b"    f = app.F()\n" * 50).calls

    assert (len(calls), built) == (50, ["class_definition"])


def test_deeply_nested_functions_do_not_recurse() -> None:
    lines = [f"{'    ' * i}def f{i}():" for i in range(400)]
    source = "\n".join(["import app", *lines, f"{'    ' * 400}app.run()"])

    assert [call.head for call in parse_source(source.encode()).calls] == ["app"]


@pytest.mark.parametrize(
    "source",
    [
        "x = " + " + ".join(["app.a()"] * 3000),
        "x = " + "app.a(" * 1500 + ")" * 1500,
    ],
)
def test_a_deep_expression_is_read_without_climbing_to_the_root(
    source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking each call for its parents took 40 s here; the walk asks no node for one."""
    walked: list[int] = []
    original = parse_shadowing._enters

    def counting(node: Node, child: Node) -> bool:
        walked.append(node.id)
        return original(node, child)

    monkeypatch.setattr(parse_shadowing, "_enters", counting)
    started = time.perf_counter()

    calls = parse_source(f"import app\n{source}\n".encode()).calls

    assert len(calls) >= 1500
    assert len(walked) < 8 * len(calls)
    assert time.perf_counter() - started < 10


def test_a_call_on_a_local_that_names_no_import_is_still_listed() -> None:
    assert [call.head for call in parse_source(b"def f(x):\n    x.run()\n").calls] == ["x"]


def test_functions_without_a_call_to_judge_are_not_walked(monkeypatch: pytest.MonkeyPatch) -> None:
    walked: list[str] = []
    original = parse_shadowing._enters

    def counting(node: Node, child: Node) -> bool:
        walked.append(node.type)
        return original(node, child)

    monkeypatch.setattr(parse_shadowing, "_enters", counting)

    parse_source(b"import app\napp.run()\n" + b"def f():\n    x = 1\n" * 50)

    assert walked.count("function_definition") == 0


def test_a_deeply_wrapped_target_does_not_recurse() -> None:
    target = "(" * 2000 + "app" + ")" * 2000
    source = f"import app\ndef f():\n    {target} = 1\n    app.run()\n"

    assert parse_source(source.encode()).calls == ()


def test_the_reported_project_has_no_edge_from_a_shadowed_call(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "other/__init__.py": "",
        "app/config.py": "from other import setup\n",
        "other/user.py": "from app import config\n",
        "other/setup.py": (
            "import app\n\n"
            "def init(app):\n    app.config.update(x=1)\n\n"
            "def init2():\n    app = make()\n    app.config.update(x=1)\n"
        ),
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)

    graph = build_graph(tmp_path)

    assert graph.has_edge("other.setup", "app")
    assert not graph.has_edge("other.setup", "app.config")
