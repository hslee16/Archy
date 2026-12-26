"""Keep match-time layer errors behind an explicit CLI error boundary (#822)."""

from __future__ import annotations

import ast
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "archy"
_ALLOWLIST = {
    "brief": "Catches LayerConfigError itself and leaves coverage/config absent with a reason.",
}


def _body_nodes(node: ast.AST):
    """Visit executable bodies, excluding nested scopes and deferred lambda bodies."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _body_nodes(child)


def _relative_source(node: ast.ImportFrom, module: str, *, package: bool) -> str:
    source = node.module or ""
    if not node.level:
        return source
    parent = module.split(".") if package else module.split(".")[:-1]
    return ".".join(parent[: len(parent) - node.level + 1] + ([source] if source else []))


def _import_bindings(node: ast.Import) -> dict[str, str]:
    bindings = {}
    for alias in node.names:
        top = alias.name.split(".")[0]
        bindings[alias.asname or top] = alias.name if alias.asname else top
    return bindings


def _imports(nodes: list[ast.AST], module: str, *, package: bool) -> dict[str, str]:
    bindings = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            bindings.update(_import_bindings(node))
        elif isinstance(node, ast.ImportFrom):
            source = _relative_source(node, module, package=package)
            bindings.update(
                {alias.asname or alias.name: f"{source}.{alias.name}" for alias in node.names}
            )
    return bindings


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        if parent:
            return f"{parent}.{node.attr}"
    return ""


def _is_main_command(decorator: ast.expr) -> bool:
    """Match both `@main.command(...)` and the bare `@main.command` click accepts."""
    func = decorator.func if isinstance(decorator, ast.Call) else decorator
    return _dotted_name(func) == "main.command"


def _guarded(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """The guard must sit below `@main.command` so click registers the wrapper.

    Above it, the guard wraps the click Command object and the CLI runs unguarded.
    """
    names = [_dotted_name(decorator) for decorator in function.decorator_list]
    registered = [i for i, d in enumerate(function.decorator_list) if _is_main_command(d)]
    return any(name == "_layer_config_errors" and i > registered[0] for i, name in enumerate(names))


def _str_constant(node: ast.expr) -> str | None:
    """The value of a string literal, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _command_name(node: ast.FunctionDef | ast.AsyncFunctionDef, decorator: ast.expr) -> str:
    """The name click registers: the first positional constant, then name=, else the function."""
    name = node.name.replace("_", "-")
    if not isinstance(decorator, ast.Call):
        return name
    candidates = [decorator.args[0]] if decorator.args else []
    candidates += [keyword.value for keyword in decorator.keywords if keyword.arg == "name"]
    for value in map(_str_constant, candidates):
        if value is not None:
            name = value
    return name


class _Index:
    """Package-level functions, the names each module and function binds, and CLI commands."""

    def __init__(self) -> None:
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.module_bindings: dict[str, dict[str, str]] = {}
        self.function_bindings: dict[str, dict[str, str]] = {}
        self.commands: dict[str, str] = {}
        for path in sorted(_PACKAGE.rglob("*.py")):
            self._add_module(path)

    def _add_module(self, path: Path) -> None:
        parts = path.relative_to(_PACKAGE.parent).with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        package = path.name == "__init__.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bindings = _imports(list(_body_nodes(tree)), module, package=package)
        self.module_bindings[module] = bindings
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = self._add_function(node, module, bindings, package=package)
                if path.match("cli_*.py"):
                    self._add_commands(node, key)

    def _add_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        module: str,
        bindings: dict[str, str],
        *,
        package: bool,
    ) -> str:
        key = f"{module}.{node.name}"
        self.functions[key] = node
        body = [child for statement in node.body for child in _body_nodes(statement)]
        self.function_bindings[key] = bindings | _imports(body, module, package=package)
        return key

    def _add_commands(self, node: ast.FunctionDef | ast.AsyncFunctionDef, key: str) -> None:
        for decorator in filter(_is_main_command, node.decorator_list):
            name = _command_name(node, decorator)
            assert name not in self.commands, f"Duplicate CLI command: {name}"
            self.commands[name] = key

    def resolve(self, name: str) -> str:
        seen = set()
        while name not in seen:
            seen.add(name)
            module, _, symbol = name.rpartition(".")
            target = self.module_bindings.get(module, {}).get(symbol)
            if target is None:
                break
            name = target
        return name

    def _call_target(self, key: str, call: ast.Call) -> str | None:
        name = _dotted_name(call.func)
        if not name:
            return None
        head, dot, tail = name.partition(".")
        binding = self.function_bindings[key].get(head, f"{key.rpartition('.')[0]}.{head}")
        target = self.resolve(binding + (dot + tail if dot else ""))
        return target if target in self.functions else None

    def calls(self, key: str) -> set[str]:
        # Start at statements so decorators/defaults/annotations cannot supply edges.
        nodes = (node for statement in self.functions[key].body for node in _body_nodes(statement))
        targets = (self._call_target(key, node) for node in nodes if isinstance(node, ast.Call))
        return {target for target in targets if target}


def _callers_of(readers: set[str], edges: dict[str, set[str]]) -> set[str]:
    """Close the reader set over callers until nothing new is added."""
    while True:
        expanded = readers | {key for key, calls in edges.items() if calls & readers}
        if expanded == readers:
            return readers
        readers = expanded


def _layer_reading_commands() -> tuple[dict[str, ast.FunctionDef | ast.AsyncFunctionDef], set[str]]:
    """Resolve named calls to package-level functions, including import aliases/re-exports.

    Conditional calls count even if a branch is not taken. This does not infer
    instance methods, callbacks, assigned function aliases, dynamic dispatch,
    nested functions or lambda bodies. Commands must use @main.command;
    other groups, dynamic registration and star imports are not resolved.
    """
    index = _Index()
    edges = {key: index.calls(key) for key in index.functions}
    readers = {
        index.resolve("archy.diff.take_snapshot"),
        index.resolve("archy.scan_config.resolve_run_all"),
        index.resolve("archy.layers.compute_coverage"),
        index.resolve("archy.layers.find_violations"),
        index.resolve("archy.layers.find_reach_violations"),
    }
    assert readers <= index.functions.keys(), (
        f"Layer-reading roots not resolved: {readers - index.functions.keys()}"
    )
    readers = _callers_of(readers, edges)
    return (
        {name: index.functions[key] for name, key in index.commands.items()},
        {name for name, key in index.commands.items() if key in readers},
    )


def test_layer_reading_commands_have_error_guard() -> None:
    commands, readers = _layer_reading_commands()
    # Independent canaries: a broken discovery walk must not pass an empty loop.
    assert {"affected", "check", "snapshot", "simulate", "diff"} <= readers, readers
    assert _ALLOWLIST.keys() <= readers, "Remove stale layer-error exceptions"
    assert all(reason.strip() for reason in _ALLOWLIST.values())
    unguarded = {name for name in readers - _ALLOWLIST.keys() if not _guarded(commands[name])}
    assert not unguarded, (
        "Layer-reading CLI commands lack @_layer_config_errors below @main.command: "
        f"{sorted(unguarded)}"
    )
