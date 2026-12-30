# Does a re-export facade move depth? Result (#1164)

Judged by [`FACADE_DEPTH_PREREG.md`](FACADE_DEPTH_PREREG.md) (merged in #1517) and
its Amendment 1 (merged in #2119). The rule predates every run; the amendment was
written after two projects, `requests` and `flask`, had each been run once to
check the plumbing, which it discloses, and before the other 27. Produced by
`uv run python bench/facade_depth.py run` and `report` at `52cb75a7`; the full
output is `bench/facade_depth_results.json`, and a second run of all 29 projects
reproduces it byte for byte.

**Verdict, by the fixed rule: not a metric defect.** Keeping a re-export facade
lowered depth by more than the 0.02 tolerance in **5 of 27** projects, where the
rule needs a majority. #916 stays closed with the documented behaviour, and no
design ticket is opened.

## What was run

29 projects, each at the commit `bench/projects.yaml` pins, archy itself at
`1e40555b`. In each, the largest eligible module (at least 8 top-level
definitions and 300 code lines, not a package `__init__`, not a test file) was
cut into two halves by definition count, and the project graph was edited two
ways: arm A keeps the old module as a facade that imports both halves, arm B
removes it and points every importer at the half that owns what it imports.

27 projects were scored. Two were dropped, as the pre-registration requires, and
are not counted as zeros:

- `msgspec`: 2 eligible modules, fewer than the 3 required.
- `boto3`: 4 eligible modules, and in every one the two halves name each other,
  so each split was refused.

Across the corpus 1,806 modules were eligible and 96 splits were refused for that
reason, each time moving on to the next largest module.

## Depth

| Condition | Required | Measured | Holds |
|---|---|---|---|
| 1. Arm A moves depth down by more than 0.02 | a majority of 27 | **5** | no |
| 2. Arm B moves depth by 0.02 or less | a majority of 27 | **26** | yes |
| 3. Median of (A minus B) in depth | below -0.02 | **0.0000** | no |

All three were needed. The other outcome the pre-registration names, both arms
moving depth in a majority (the split itself costing depth), did not occur either:
arm B moved depth in 1 project.

The five where the facade cost depth: `starlette` (-0.0513), `flask` (-0.0727),
`numpy` (-0.0556), `anyio` (-0.0821) and `archy` (-0.0234). In `botocore` it
moved by -0.0145, inside the tolerance. In the other 21 the change in arm A is
exactly zero.

| Project | Module split | Code lines | On a longest chain | Chain: before, A, B | Depth A | Depth B | Modularity A | Modularity B |
|---|---|---|---|---|---|---|---|---|
| starlette | `starlette.testclient` | 660 | no | 4, 5, 4 | -0.0513 | +0.0000 | +0.0004 | +0.0058 |
| httpx | `httpx._client` | 1732 | yes | 4, 4, 4 | +0.0000 | +0.0000 | +0.0087 | +0.0051 |
| click | `click.termui` | 754 | yes | 3, 3, 3 | +0.0000 | +0.0000 | +0.0187 | -0.0069 |
| rich | `rich.console` | 2289 | yes | 4, 4, 4 | +0.0000 | +0.0000 | +0.0080 | -0.0181 |
| flask | `flask.app` | 1235 | yes | 2, 3, 2 | -0.0727 | +0.0000 | +0.0082 | +0.0034 |
| requests | `requests.models` | 868 | yes | 6, 6, 6 | +0.0000 | +0.0000 | +0.0005 | -0.0023 |
| pytest | `_pytest.main` | 972 | yes | 9, 9, 9 | +0.0000 | +0.0000 | -0.0128 | -0.0027 |
| pydantic | `pydantic._internal._generate_schema` | 2355 | yes | 5, 5, 5 | +0.0000 | +0.0000 | -0.0008 | -0.0018 |
| fastapi | `fastapi.routing` | 4951 | yes | 5, 5, 5 | +0.0000 | +0.0000 | -0.0018 | -0.0131 |
| django | `django.contrib.admin.options` | 2417 | no | 22, 22, 22 | +0.0000 | +0.0000 | -0.0001 | -0.0000 |
| sqlalchemy | `sqlalchemy.sql.compiler` | 6517 | yes | 12, 12, 12 | +0.0000 | +0.0000 | -0.0129 | -0.0010 |
| scrapy | `scrapy.crawler` | 798 | yes | 7, 7, 7 | +0.0000 | +0.0000 | -0.0008 | +0.0028 |
| scikit-learn | `sklearn.preprocessing._data` | 2999 | no | 28, 28, 28 | +0.0000 | +0.0000 | -0.0003 | -0.0029 |
| numpy | `numpy.f2py.crackfortran` | 3254 | yes | 8, 10, 8 | -0.0556 | +0.0000 | +0.0016 | +0.0023 |
| pytorch | `torch._torch_docs` | 11311 | yes | 20, 20, 20 | +0.0000 | +0.0000 | +0.0034 | +0.0034 |
| aiohttp | `aiohttp.client` | 1338 | yes | 3, 3, 3 | +0.0000 | +0.0000 | +0.0038 | +0.0042 |
| anyio | `anyio._backends._trio` | 1147 | yes | 5, 7, 6 | -0.0821 | -0.0440 | +0.0083 | +0.0057 |
| datasette | `datasette.app` | 2711 | yes | 9, 9, 9 | +0.0000 | +0.0000 | +0.0121 | +0.0082 |
| mkdocs | `mkdocs.config.config_options` | 954 | yes | 5, 5, 5 | +0.0000 | +0.0000 | +0.0051 | +0.0099 |
| home-assistant | `homeassistant.components.zwave_js.api` | 2778 | no | 14, 14, 14 | +0.0000 | +0.0000 | -0.0008 | -0.0009 |
| mypy | `mypy.checker` | 7684 | yes | 20, 20, 20 | +0.0000 | +0.0000 | -0.0014 | -0.0101 |
| ansible | `ansible.modules.user` | 2914 | no | 20, 20, 20 | +0.0000 | +0.0000 | +0.0006 | +0.0002 |
| dagster | `dagster._core.execution.asset_backfill` | 1811 | yes | 9, 9, 9 | +0.0000 | +0.0000 | -0.0056 | -0.0035 |
| botocore | `botocore.handlers` | 1329 | yes | 15, 16, 15 | -0.0145 | +0.0000 | -0.0051 | -0.0089 |
| pygments | `pygments.lexers._lilypond_builtins` | 5157 | no | 8, 8, 8 | +0.0000 | +0.0000 | +0.0015 | +0.0008 |
| setuptools | `setuptools._vendor.more_itertools.recipes` | 1051 | no | 15, 15, 15 | +0.0000 | +0.0000 | +0.0019 | +0.0019 |
| archy | `archy.health` | 564 | no | 10, 11, 10 | -0.0234 | +0.0000 | +0.0016 | +0.0101 |

"Chain" is the number of links in the longest import chain once cycles are
collapsed, which is what the depth axis is computed from.

## Why 21 of 27 are exactly zero

A depth change that is the same in most projects is an artifact until shown
otherwise, and the pre-registration said so. The zeros were checked after the run
by rebuilding each graph and reading, for the split module, how far its longest
chain is from the project's longest and which strongly connected component holds
it before and after the arm A edit. None of this was pre-registered. It shows the
zeros are not a harness fault. It explains most of them and not all.

**Six of the 21 split a module that is not on a longest chain.** The facade adds
at most two links to the chains through the module (one for the hop, one more when
a half imports the other). Five of the six are 4 to 13 links short of the longest
chain, so nothing could have moved. The sixth, `sklearn.preprocessing._data`, is
one link short with one half importing the other, the same position as the two
off-chain modules that did move (below), and it did not move. That zero is not
explained here.

**The other fifteen are on a longest chain, and every one is inside an import
cycle.** The depth axis collapses a cycle to one node. Of the 19 on-chain modules,
17 are in a cycle (the exceptions are `anyio._backends._trio` and
`botocore.handlers`, and both moved). In all fifteen unchanged cases the facade
stays in its cycle; in fourteen at least one half joins that cycle too, and in the
fifteenth, `torch._torch_docs`, neither half joins the 1,307-module cycle and the
longest chain is still 20. The cycles range from 4 modules (`mypy.checker`) to
1,307.

Being in a cycle goes with a zero and does not guarantee one. `flask.app` is in a
19-module cycle that one half joins, as in `httpx` and `datasette`, and its chain
still went from 2 to 3, because the half left outside the cycle lengthened it.
`numpy.f2py.crackfortran` is in a 5-module cycle and went from 8 to 10. So the
honest statement is an association: 15 of the 17 on-chain modules in a cycle did
not move, and both of the 2 outside a cycle did.

Where depth moved, the chain grew by one link or by two. Two needs one half to
import the other (`numpy` 8 to 10, `anyio` 5 to 7), and that alone is not enough:
`botocore.handlers` has such halves and grew by one, 15 to 16.

**One statement in the pre-registration was wrong.** It says a split of a module
off the longest path cannot move depth. Two of the five moves are off-path
modules, `starlette.testclient` and `archy.health`: each is on a chain one link
short of the longest, and the facade with two chained halves adds two.

## Secondary readings

None of these was a rescue and none changes the verdict.

| Reading | N | A down by more than 0.02 | B within 0.02 | Median A minus B | Rule says |
|---|---|---|---|---|---|
| Primary module on a longest chain | 19 | 3 | 18 | 0.0000 | inconclusive (N below 20) |
| Second-largest module | 27 | 4 | 27 | 0.0000 | not a defect |
| Three splits in turn | 26 | 11 | 23 | 0.0000 | not a defect |

The second-largest module lowered depth by more than 0.02 in `fastapi`,
`sqlalchemy`, `botocore` and `pygments`, four projects where the primary reading
did not cross the tolerance (`botocore` moved by -0.0145 there). With three splits
applied in turn, arm A lowered depth in 11 of 26 (`requests` has only two modules
that could be split), still short of the 14 a majority needs, and by at most
-0.0821. Arm B moved depth in 3 of the 26.

## Modularity

Judged independently, as pre-registered: **not a defect.** With the primary
split, arm A moved modularity down by more than 0.02 in 0 of 27 projects. The
largest moves in either direction are +0.0187 (`click`, arm A) and -0.0181
(`rich`, arm B), both inside the tolerance, and the median of A minus B is
+0.0004. The overall score moved by at most 0.0138 in any project and arm.

In the secondary cells neither arm lowered modularity by more than 0.02 in any
project either. It rose past the tolerance in a few: by +0.0204 at most with the
second-largest module (`fastapi`, arm A) and by +0.0569 at most with three splits
(`click`, arm A). The overall score moved by at most 0.0252 with three splits
(`httpx`, arm B).

## What this does and does not show

- The -0.133 that #916 reported on archy came from several hand-made splits
  made one after another. The single mechanical split measured here costs archy
  -0.0234. Both are real costs of real hops; neither is typical of the corpus.
- The cut is by definition count and makes no attempt at a good design. A
  thoughtful split could put the halves in a different relation to the rest of
  the graph.
- "Not a defect" is a statement about the rule fixed in advance: a majority of
  projects. It is not a claim that the facade never costs depth. It did, in 5 of
  27, by up to -0.0821.
- The reading of the zeros is post hoc and partial. It was not a hypothesis,
  nothing was pre-registered about it, and one zero (`scikit-learn`) is left
  unexplained.
- Nothing here says whether a facade is good design, or whether the CodeScene
  health gain on the same splits is real.
