"""Per-function cyclomatic complexity over Python source.

Tree-sitter walk over (function_definition) nodes. CC = 1 + branch count,
counting each: `if`, `elif`, `for`, `while`, `except`, refutable or guarded
`case` (unguarded `case _:` and bare capture `case x:` add nothing, like
`else:`), conditional expressions (`a if b else c`), boolean operators
(`and`/`or`), and comprehension `for`/`if` clauses (and `case` guards, which
parse as `if_clause`). `assert`, `try`, `finally`, and `else` (on `if`, `for`,
`while`, or `try`) add nothing. Compared with radon's default, archy does not
count `assert`, `for`/`while` `else`, `try` `else`, or unguarded irrefutable
`case` clauses. Descendants of nested `function_definition` / `class_definition`
are skipped so each function carries only its own branches; nested defs get
their own FunctionComplexity row with a dotted qualified_name (Class.method,
outer.inner).

Module-level branches (top-level `if`/`for` outside any function) are
not counted anywhere - they don't belong to any function, and Python's
module scope doesn't have a CC analogue.

archy:owns        FunctionFeatures, compute_function_complexity,
                  extract_function_features, extract_token_bags, walk_functions
archy:mirrored-by FunctionFeatures -> archy.duplicates, archy.smell_diff,
                  extract_function_features -> archy.duplicates, archy.smell_diff,
                  extract_token_bags -> archy.duplicates,
                  bench.duplicates_recall_experiment, bench.embedding_oracle_a_target
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterator
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict
from tree_sitter import Node, Parser, Query, QueryCursor, TreeCursor

from archy.parse_gaps import readable
from archy.parse_models import FunctionComplexity
from archy.parse_strings import PY_LANGUAGE, _node_text

# Definitions that open a new naming scope.
_SCOPE_NODE_TYPES = frozenset({"function_definition", "class_definition"})
_LEFT_OUT = _SCOPE_NODE_TYPES | {"comment"}
_DEFINITIONS = Query(PY_LANGUAGE, "[(function_definition) (class_definition)] @d")

_BRANCH_NODE_TYPES = frozenset(
    {
        "if_statement",
        "elif_clause",
        "for_statement",
        "while_statement",
        "except_clause",
        "case_clause",
        "conditional_expression",
        "boolean_operator",
        # Comprehension clauses: `[x for y in z if w]` counts the `for` and
        # `if` separately. Multiple `for`s in a nested comprehension each
        # count, matching radon.
        "for_in_clause",
        "if_clause",
    }
)


def _parse(source: bytes):
    # Only the tree is kept: its offsets index `source` too (#1937).
    return readable(source, Parser(PY_LANGUAGE).parse)[1]


def compute_function_complexity(source: bytes) -> tuple[FunctionComplexity, ...]:
    """Extract per-function CC from the given Python source bytes.

    Returns functions in (line, qualified_name) order so callers can rely
    on stable iteration without re-sorting.
    """
    return walk_functions(_parse(source).root_node, source)


def walk_functions(root_node, source: bytes) -> tuple[FunctionComplexity, ...]:
    """Walk a pre-parsed tree-sitter root node and return per-function CC.

    Exists so the caller (parser.parse_source) can share its already-parsed
    tree with import extraction rather than running tree-sitter twice per file.
    """
    out: list[FunctionComplexity] = []

    def visit(node, scope: tuple[str, ...]) -> None:
        name = _name_of(node, source)
        qualified = ".".join((*scope, name)) if scope else name
        cyclomatic, size, shape_hash = _analyze_body(node)
        out.append(
            FunctionComplexity(
                name=name,
                qualified_name=qualified,
                line=node.start_point[0] + 1,
                cyclomatic=cyclomatic,
                shape_hash=shape_hash,
                size=size,
            )
        )

    _walk_function_defs(root_node, source, visit)
    out.sort(key=lambda f: (f.line, f.qualified_name))
    return tuple(out)


def _walk_function_defs(root, source: bytes, visit) -> None:
    """Call `visit(function_definition_node, scope)` per function, in source order.

    `scope` is the tuple of enclosing class/function names. A query finds the
    definitions, so no other node reaches Python, and a deep expression tree
    cannot blow the recursion limit (#650).
    """
    found = QueryCursor(_DEFINITIONS).captures(root).get("d", [])
    # The definitions around the current one.
    open_: list[_Definition] = []
    for node in sorted(found, key=lambda n: (n.start_byte, -n.end_byte)):
        while open_ and node.start_byte >= open_[-1].end:
            open_.pop()
        if open_ and not open_[-1].holds(node):
            continue
        scope = open_[-1].scope if open_ else ()
        if node.type == "function_definition":
            visit(node, scope)
        body = node.child_by_field_name("body")
        open_.append(_Definition(node.end_byte, body, (*scope, _name_of(node, source))))


class _Definition(NamedTuple):
    end: int
    body: Node | None
    scope: tuple[str, ...]  # of what the body defines

    def holds(self, node: Node) -> bool:
        """True when `node` is in the body. Broken source can put one outside it."""
        body = self.body
        return body is not None and body.start_byte <= node.start_byte < body.end_byte


# Leaf/literal node types folded to a single placeholder token so that two
# functions differing only by names or literal values share a shape. Strings
# are collapsed whole (their internal string_start/content/end structure is not
# emitted); identifiers map to one token, numbers and the literal keywords to another.
_STR_TYPES = frozenset({"string", "concatenated_string"})
_TOKEN = {
    "identifier": "ID",
    "integer": "LIT",
    "float": "LIT",
    "true": "LIT",
    "false": "LIT",
    "none": "LIT",
}
# Punctuation a formatter adds or removes without changing what the code does.
_SEPARATORS = frozenset({",", ";"})
_PARENS = frozenset({"(", ")"})
# Nodes whose own parentheses are optional grouping.
_GROUPED_TYPES = frozenset({"parenthesized_expression", "with_clause"})


def _analyze_body(func_node) -> tuple[int, int, str]:
    """One pre-order body walk yielding (cyclomatic, size, shape_hash).

    Folds the McCabe CC count, the normalized-token count (`size`), and the
    structural fingerprint (`shape_hash`) into a single traversal so no extra
    parse or walk is added. The token stream is the pre-order sequence of
    `node.type` over every child (anonymous children included, so `a + b` and
    `a - b` differ), with identifiers/literals folded to placeholders, comments
    dropped, and strings collapsed to one token. Layout is left out: commas,
    semicolons, optional parentheses and the docstring. Nested `function_definition` /
    `class_definition` subtrees are skipped (they get their own row/hash),
    exactly as the CC count excludes them.

    CC parity with the previous `named_children`-only walk holds because every
    branch node in `_BRANCH_NODE_TYPES` is a named node, so widening the walk to
    all children reaches the same branch set.
    """
    count, tokens = _walk_body_tokens(func_node)
    if not tokens:
        return count, 0, ""
    return count, len(tokens), _hash_tokens(tokens)


def _walk_body_tokens(func_node) -> tuple[int, list[str]]:
    """The shared body walk: (cyclomatic, normalized-token stream).

    The single source of the normalization used by `shape_hash` (sequence hash),
    `size` (`len(tokens)`), and the Type-3 token *multiset* (`extract_token_bags`,
    #246), so all three fold identifiers/literals identically. Returns `1, []`
    for a bodiless def (matching the old `1, 0, ""` for `_analyze_body`).
    """
    body = func_node.child_by_field_name("body")
    if body is None:
        return 1, []
    count = 1
    tokens: list[str] = []
    docstring = _docstring_statement(body)
    for n, t in _shape_nodes(body):
        if n == docstring:
            continue
        if t in _STR_TYPES:
            tokens.append("STR")
            count += _count_interpolation_branches(n)
            continue
        count += _is_branch(n, t)
        if t != "parenthesized_expression":
            tokens.append(_TOKEN.get(t, t))
    return count, tokens


def _is_branch(node: Node, node_type: str) -> bool:
    if node_type == "case_clause":
        return not _is_irrefutable_case(node)
    return node_type in _BRANCH_NODE_TYPES


def _shape_nodes(body: Node) -> Iterator[tuple[Node, str]]:
    """`body` and the nodes under it that shape it, in pre-order, with their types.

    Left out, subtrees and all: nested definitions (they get their own row),
    comments, layout punctuation and the docstring's insides. A string is
    yielded and not entered. A cursor, so no node builds a list of its children.
    """
    docstring = _docstring_statement(body)
    cursor = body.walk()
    # For each ancestor of the cursor, the child types that only lay it out.
    dropped: list[frozenset[str]] = [frozenset()]
    while True:
        n = cursor.node
        assert n is not None
        t = n.type
        kept = t not in dropped[-1] and t not in _LEFT_OUT
        if kept:
            yield n, t
        if kept and _is_entered(n, t, docstring) and cursor.goto_first_child():
            dropped.append(_layout_types(n))
        elif not _next_branch(cursor, dropped):
            return


def _is_entered(node: Node, node_type: str, docstring: Node | None) -> bool:
    return node_type not in _STR_TYPES and node != docstring


def _next_branch(cursor: TreeCursor, dropped: list[frozenset[str]]) -> bool:
    """Move past the current subtree; False once the walk is back at its root."""
    while len(dropped) > 1:  # the first entry is `body`'s, which has no sibling
        if cursor.goto_next_sibling():
            return True
        cursor.goto_parent()
        dropped.pop()
    return False


def _layout_types(node: Node) -> frozenset[str]:
    """The types of `node`'s children that are punctuation only laying it out."""
    dropped = _SEPARATORS
    if node.type in _GROUPED_TYPES:
        dropped = dropped | _PARENS
    if _comma_makes_a_sequence(node):
        dropped = dropped - {","}
    return dropped


def _comma_makes_a_sequence(node: Node) -> bool:
    """True where a lone element's comma changes the meaning: `x[a,]`, `case a,:`."""
    if node.type == "subscript":
        return len(node.children_by_field_name("subscript")) == 1
    if node.type == "case_clause":
        return sum(c.type == "case_pattern" for c in node.children) == 1
    if node.type != "tuple_pattern":
        return False
    return sum(c.type != "comment" for c in node.named_children) == 1


def _docstring_statement(body: Node) -> Node | None:
    """The statement holding the function's docstring, if it has one."""
    first = next((c for c in body.named_children if c.type != "comment"), None)
    if first is None or first.type != "expression_statement":
        return None
    value = first.named_children
    return first if len(value) == 1 and _is_plain_string(value[0]) else None


def _is_plain_string(node: Node) -> bool:
    """A string that runs no code when evaluated and is not bytes."""
    if node.type == "concatenated_string":
        return all(_is_plain_string(part) for part in node.named_children)
    if node.type != "string":
        return False
    prefix = (node.children[0].text or b"").lower()
    return not any(letter in prefix for letter in (b"b", b"f", b"t"))


def _is_irrefutable_case(node: Node) -> bool:
    """True for an unguarded wildcard (`case _:`) or bare capture (`case x:`).

    Such a clause matches every value unconditionally, like `else:`, so it
    adds no decision point. A dotted name (`case mod.VAL:`) is a refutable
    value pattern and has multiple named children inside its `dotted_name`
    node; a guarded clause (`case _ if cond:`) has a `guard` field and still
    branches.
    """
    if node.child_by_field_name("guard") is not None:
        return False
    patterns = [c for c in node.children if c.type == "case_pattern"]
    if len(patterns) != 1:
        return False
    pattern_children = patterns[0].children
    if len(pattern_children) != 1:
        return False
    inner = pattern_children[0]
    if inner.type == "_":
        return True
    return inner.type == "dotted_name" and len(inner.named_children) == 1


def _interpolation_step(node: Node, in_interp: bool) -> tuple[int, list[tuple[Node, bool]]]:
    """Return branch increment and child states for one node in an f-string walk."""
    node_type = node.type
    if node_type in _SCOPE_NODE_TYPES or node_type == "comment":
        return 0, []
    next_in_interp = in_interp or node_type == "interpolation"
    if not next_in_interp and node_type not in _STR_TYPES:
        return 0, []
    branch = int(in_interp and node_type in _BRANCH_NODE_TYPES)
    return branch, [(child, next_in_interp) for child in reversed(node.children)]


def _count_interpolation_branches(str_node: Node) -> int:
    """Count branch nodes inside f-string interpolations while keeping the string folded."""
    branches = 0
    stack: list[tuple[Node, bool]] = [(str_node, False)]
    while stack:
        node, in_interp = stack.pop()
        branch, children = _interpolation_step(node, in_interp)
        branches += branch
        stack.extend(children)
    return branches


def _hash_tokens(tokens: list[str]) -> str:
    """blake2b-128 hexdigest of a NUL-joined token stream (shared by both hashers)."""
    return hashlib.blake2b("\x00".join(tokens).encode(), digest_size=16).hexdigest()


def _name_of(node, source: bytes) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return "<anonymous>"
    return _node_text(name_node, source)


class FunctionFeatures(BaseModel):
    """Extra per-function signals used to de-noise duplicate clusters (issue #242).

    `decorators` is the tuple of decorator head names on the function (dotted, so
    `@typing.overload` -> `"typing.overload"`, `@app.get("/x")` -> `"app.get"`).
    `is_trivial` marks a body that is pure boilerplate (no branch, no call, no
    nested block) - a getter, a `__init__` of assignments, a `pass` stub - which
    clusters by shape but is not refactorable duplication. Both are computed
    lazily (see `extract_function_features`) only for already-clustered members,
    so they never touch the persisted `ParseResult` / `FunctionComplexity`.
    """

    model_config = ConfigDict(frozen=True)

    decorators: tuple[str, ...] = ()
    is_trivial: bool = False
    concrete_hash: str = ""


# A body containing any of these is not trivial boilerplate. Branch nodes are
# already covered by _BRANCH_NODE_TYPES; the rest are blocks/effects that make a
# body worth reading. `call` is the load-bearing one: it separates a getter
# (`return self._x`) from a delegation (`return self._x.foo()`).
_NONTRIVIAL_NODE_TYPES = frozenset(
    _BRANCH_NODE_TYPES
    | {
        "call",
        "with_statement",
        "try_statement",
        "await",
        "yield",
    }
    | _SCOPE_NODE_TYPES
)


def extract_function_features(source: bytes) -> dict[int, FunctionFeatures]:
    """Parse `source` and return per-function features keyed by 1-indexed def line.

    The key matches `FunctionComplexity.line` (the `def` line, not the decorator
    line), so a duplicate-cluster member can be looked up directly. Reuses the
    shared tree-sitter parser; no new dependency.
    """
    tree = _parse(source)
    out: dict[int, FunctionFeatures] = {}

    def visit(node, scope: tuple[str, ...]) -> None:
        out[node.start_point[0] + 1] = FunctionFeatures(
            decorators=_decorator_names(node, source),
            is_trivial=_is_trivial_body(node),
            concrete_hash=_concrete_hash(node, source),
        )

    _walk_function_defs(tree.root_node, source, visit)
    return out


def extract_token_bags(source: bytes) -> dict[int, Counter[str]]:
    """Parse `source` and return each function's normalized-token *multiset*.

    Keyed by 1-indexed `def` line (matching `FunctionComplexity.line`), the same
    key `compute_duplicates` members carry. The multiset is the bag of the same
    folded tokens `shape_hash` hashes as a *sequence* (`_walk_body_tokens`), so a
    Type-3 clone - which reorders/inserts/deletes and thus changes the sequence
    (and the hash) - keeps a nearly-identical bag. This is the position-agnostic
    representation the token-overlap near-miss pass (#246) compares. Computed on
    demand (a second parse, like `extract_function_features`); nothing is
    persisted, so the warm index cache is untouched.
    """
    tree = _parse(source)
    out: dict[int, Counter[str]] = {}

    def visit(node, scope: tuple[str, ...]) -> None:
        _, tokens = _walk_body_tokens(node)
        out[node.start_point[0] + 1] = Counter(tokens)

    _walk_function_defs(tree.root_node, source, visit)
    return out


def _concrete_hash(func_node, source: bytes) -> str:
    """Hash of the UN-normalized body: node types plus each leaf's actual text.

    Unlike the shape hash (identifiers/literals folded to placeholders), this
    preserves the concrete tokens, so two functions share it only when their
    bodies are byte-identical modulo whitespace and comments (a Type-1 clone).
    Members of a shape cluster that also share this are exact copy-paste, the
    highest-confidence duplicates; those that differ are Type-2 (parameterized).
    """
    body = func_node.child_by_field_name("body")
    if body is None:
        return ""
    tokens: list[str] = []
    stack = [body]
    while stack:
        n = stack.pop()
        if n.type == "comment":
            continue
        if n.child_count == 0:
            tokens.append(_node_text(n, source))
        else:
            tokens.append(n.type)
        stack.extend(reversed(n.children))
    if not tokens:
        return ""
    return _hash_tokens(tokens)


def _decorator_names(func_node, source: bytes) -> tuple[str, ...]:
    """Decorator head names on a function, or () if undecorated.

    A decorated function is wrapped in a `decorated_definition`; each `decorator`
    child holds one expression. For `@app.get(...)` the call wrapper is stripped
    to its `function` (`app.get`) so the arguments do not pollute the name.
    """
    parent = func_node.parent
    if parent is None or parent.type != "decorated_definition":
        return ()
    heads = (_decorator_head(c) for c in parent.children if c.type == "decorator")
    return tuple(_node_text(head, source) for head in heads if head is not None)


def _decorator_head(decorator):
    """The expression a decorator names, with any call wrapper stripped."""
    expr = next((c for c in decorator.named_children), None)
    if expr is None or expr.type != "call":
        return expr
    fn = expr.child_by_field_name("function")
    return expr if fn is None else fn


def _is_trivial_body(func_node) -> bool:
    """True when the body is pure boilerplate: no branch, call, block, or nested def."""
    body = func_node.child_by_field_name("body")
    if body is None:
        return True
    stack = list(body.named_children)
    while stack:
        n = stack.pop()
        if n.type in _NONTRIVIAL_NODE_TYPES:
            return False
        stack.extend(n.named_children)
    return True
