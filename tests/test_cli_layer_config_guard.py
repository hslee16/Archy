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


def _imports(nodes: list[ast.AST], module: str, *, package: bool) -> dict[str, str]:
    bindings = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bindings[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            source = node.module or ""
            if node.level:
                parent = module.split(".") if package else module.split(".")[:-1]
                source = ".".join(
                    parent[: len(parent) - node.level + 1] + ([source] if source else [])
                )
            for alias in node.names:
                bindings[alias.asname or alias.name] = f"{source}.{alias.name}"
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


def _layer_reading_commands() -> tuple[dict[str, ast.FunctionDef | ast.AsyncFunctionDef], set[str]]:
    """Resolve named calls to package-level functions, including import aliases/re-exports.

    Conditional calls count even if a branch is not taken. This does not infer
    instance methods, callbacks, assigned function aliases, dynamic dispatch,
    nested functions or lambda bodies. Commands must use @main.command;
    other groups, dynamic registration and star imports are not resolved.
    """
    functions = {}
    module_bindings = {}
    function_bindings = {}
    commands = {}
    for path in sorted(_PACKAGE.rglob("*.py")):
        parts = path.relative_to(_PACKAGE.parent).with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        global_nodes = list(_body_nodes(tree))
        bindings = _imports(global_nodes, module, package=path.name == "__init__.py")
        module_bindings[module] = bindings
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            key = f"{module}.{node.name}"
            functions[key] = node
            local_imports = _imports(
                [child for statement in node.body for child in _body_nodes(statement)],
                module,
                package=path.name == "__init__.py",
            )
            function_bindings[key] = bindings | local_imports
            if path.match("cli_*.py"):
                for decorator in node.decorator_list:
                    if _is_main_command(decorator):
                        name = node.name.replace("_", "-")
                        if isinstance(decorator, ast.Call):
                            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                                name = decorator.args[0].value
                            for keyword in decorator.keywords:
                                if keyword.arg == "name" and isinstance(
                                    keyword.value, ast.Constant
                                ):
                                    name = keyword.value.value
                        assert name not in commands, f"Duplicate CLI command: {name}"
                        commands[name] = key

    def resolve(name: str) -> str:
        seen = set()
        while name not in seen:
            seen.add(name)
            module, _, symbol = name.rpartition(".")
            target = module_bindings.get(module, {}).get(symbol)
            if target is None:
                break
            name = target
        return name

    edges: dict[str, set[str]] = {}
    for key, function in functions.items():
        module = key.rpartition(".")[0]
        edges[key] = set()
        # Start at statements so decorators/defaults/annotations cannot supply edges.
        for statement in function.body:
            for node in _body_nodes(statement):
                if not isinstance(node, ast.Call):
                    continue
                name = _dotted_name(node.func)
                if not name:
                    continue
                head, dot, tail = name.partition(".")
                binding = function_bindings[key].get(head, f"{module}.{head}")
                target = resolve(binding + (dot + tail if dot else ""))
                if target in functions:
                    edges[key].add(target)

    readers = {
        resolve("archy.diff.take_snapshot"),
        resolve("archy.layers.compute_coverage"),
        resolve("archy.layers.find_violations"),
        resolve("archy.layers.find_reach_violations"),
    }
    assert readers <= functions.keys(), (
        f"Layer-reading roots not resolved: {readers - functions.keys()}"
    )
    while True:
        callers = {key for key, calls in edges.items() if calls & readers}
        expanded = readers | callers
        if expanded == readers:
            break
        readers = expanded
    return (
        {name: functions[key] for name, key in commands.items()},
        {name for name, key in commands.items() if key in readers},
    )


def test_layer_reading_commands_have_error_guard() -> None:
    commands, readers = _layer_reading_commands()
    # Independent canaries: a broken discovery walk must not pass an empty loop.
    assert {"check", "snapshot", "simulate", "diff"} <= readers, readers
    assert _ALLOWLIST.keys() <= readers, "Remove stale layer-error exceptions"
    assert all(reason.strip() for reason in _ALLOWLIST.values())
    unguarded = {name for name in readers - _ALLOWLIST.keys() if not _guarded(commands[name])}
    assert not unguarded, (
        "Layer-reading CLI commands lack @_layer_config_errors below @main.command: "
        f"{sorted(unguarded)}"
    )
