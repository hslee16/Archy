# Pre-registration: imported names on import edges (#1720)

Written and committed before any of the feature was built. The bars below do not
change after results are seen. Results go in
[`EDGE_NAMES_RESULT.md`](EDGE_NAMES_RESULT.md), failures included.

## The field

Each edge gets `names`: a sorted list of the names the link takes from the
edge's target, or `null` when the names used are unknown. It is never `[]`.

| Case | `names` | Reason |
|---|---|---|
| `from m import a, b` where `a`, `b` are not modules | `["a", "b"]` | the statement says what it takes |
| `from m import a as x` | `["a"]` | the name in the target, not the local binding |
| relative `from .m import a` | `["a"]` | same as absolute |
| `from p import sub`, `sub` a module (edge to `p.sub`) | `null` | the whole module is imported, as by `import p.sub` |
| `import m`, `import m as x` | `null` | uses are not visible in the statement |
| `from m import *` | `null` | the set depends on `m` at run time; `["*"]` would read as a name |
| `importlib.import_module("m")`, `__import__("m")` | `null` | returns the module |
| call-only edge (no import statement) | `null` | no statement names anything |
| two or more statements behind one edge | the union, or `null` if any of them is `null` | a partial list reads as the whole list |
| `TYPE_CHECKING` and deferred imports | included in the union | `lines` already includes them |
| name re-exported by a package `__init__` (edge to the defining module) | the name in the defining module (`from .impl import Bar as Foo` gives `Bar`) | `names` describes the edge's target |
| edge that falls back to a prefix of the written module (`from os.path import join`, edge to `os`) | `["path.join"]` | each entry is reachable as `target.entry` |

## Bar 1: exact match against an independent oracle

**Required: 100%.** One edge that differs fails the bar.

- Corpus: every project in `bench/projects.yaml` at its pinned SHA (the `archy`
  entry at this branch's base), scanning `src_dir`. A project that cannot be
  obtained is reported as not measured, never as passed.
- Oracle: `bench/edge_names_oracle.py`, using the standard library `ast` module
  for parsing and its own resolution. It imports nothing from archy's parser or
  resolver. It takes the module set (qualname, file, package or not) from the
  graph's nodes: discovery is not what is under test.
- Unit: one `(source, target)` pair. The compared set is the union of the pairs
  the oracle derives from `from` statements and the pairs where archy reports a
  non-null `names`. For each, archy's `names` must equal the oracle's, including
  null. A pair one side has and the other lacks is a mismatch.
- A source file `ast` cannot parse is excluded on both sides and counted.

A mismatch caused by a defect in the oracle may be fixed in the oracle; each such
fix is listed in the result with the number of mismatches it removed, and the
first-run figure is reported.

## Bar 2: MCP payload size

Serialized `model_dump_json` bytes of `archy_graph`, this branch against `main`,
on the same clones, for every project separately:

- default call (`response_format='summary'`): **0 bytes of growth**.
- full dump (`response_format='full'`, `internal_only` true and false,
  `max_nodes` high enough not to refuse): **at most 15% growth**.
- focused (`focus=[m]` for each of the 5 internal modules with the highest
  fan-in, default depth and direction, bytes summed): **at most 15% growth**.

**If exceeded:** names stay out of the summary (the issue's fallback, names kept
to full and focused views, is already the shape: the summary lists no edges). A
full dump over budget on any project then drops the `names` field altogether, so
that names are kept to focused views; it is omitted, not sent as null, because
null means "unknown". A focused view over budget fails the bar outright and is
reported as such.

## Not claimed

That names on edges change what an agent does, or make its work better. Nothing
here measures that.
