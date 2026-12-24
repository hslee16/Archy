# Result: longest chain and the cut that shortens it (#1721)

Bars: [`DEPTH_CHAIN_PREREG.md`](DEPTH_CHAIN_PREREG.md), committed before the
feature was built and not edited since. Measured 2026-12-22.

**The cut failed bar 2 and is not shown.** The longest chain, the tie count and
the test-rooted count ship without it. "No single link" was dropped as well: it
was read off the size of the cut.

## Bar 1: the stated amount. Met on the scans measured

48 scans, 0 with a disagreement. All 48 had a listed cut (30 distinct); for
each, deleting the listed imports gave the stated `depth_after`, lower than
`depth`. Depth, tie count, test-rooted count, the shown chain and the "no single
link" statement (7 scans) matched an independent reading too. The arithmetic was
right. What failed is that the cuts were not reasonable refactors.

This was measured with `bench/depth_chain_oracle.py` as it was while the cut
existed. The script now checks only the chain facts.

**10 scans were not measured**, none of them passed: `numpy` (both) and the
repository roots of `flask`, `pytest`, `pydantic`, `mypy`, `ansible`, `dagster`
and `pytorch` are refused by the scan because two files would share a module
name, and the `home-assistant` root is over the 10,000-module limit.

On archy at `ecb91328` the whole-repository scan reports 12 links and 2,180 tied
chains, every one starting in a test.

## Bar 2: blind judgment. Failed

**5 yes of 30: precision 0.167, below the 0.40 floor.** Under the
pre-registration no cut is shown.

The judge was one fresh model agent, not a person, and saw no thresholds. Its
first pass covered only items 1-19 because it stopped reading early; it then
answered 20-30, with 1-19 unchanged. The items were every distinct listed cut,
under the question in the pre-registration.

| Item | Repository | Importer -> imported | Verdict |
|---|---|---|---|
| 1 | pygments | `pygments.lexer` -> `pygments.filters` | no |
| 2 | flask | `flask.app` -> `flask.signals`; `flask.app` -> `flask.typing`; `flask.ctx` -> `flask.signals`; `flask.ctx` -> `flask.typing`; `flask.helpers` -> `flask.signals`; `flask.sansio.app` -> `flask.typing`; `flask.sansio.blueprints` -> `flask.typing`; `flask.sansio.scaffold` -> `flask.typing`; `flask.templating` -> `flask.signals` | no |
| 3 | scikit-learn | `sklearn.externals.array_api_compat.numpy` -> `sklearn.externals.array_api_compat.numpy._info` | no |
| 4 | home-assistant | `homeassistant.util.executor` -> `homeassistant.util.thread` | no |
| 5 | mypy | `mypy.scope` -> `mypy.nodes` | no |
| 6 | pytorch | `torch.fx.experimental.unification.multipledispatch.variadic` -> `torch.fx.experimental.unification.multipledispatch.utils` | yes |
| 7 | mkdocs | `mkdocs.commands.serve` -> `mkdocs.commands.build` | no |
| 8 | archy | `archy.__main__` -> `archy.cli` | no |
| 9 | pytest | `_pytest.compat` -> `_pytest.outcomes` | no |
| 10 | scrapy | `scrapy.item` -> `scrapy.utils.trackref` | no |
| 11 | starlette | `starlette.concurrency` -> `starlette.exceptions` | no |
| 12 | click | `click._textwrap` -> `click._compat` | no |
| 13 | setuptools | `setuptools._vendor.packaging.utils` -> `setuptools._vendor.packaging.tags` | no |
| 14 | msgspec | `benchmarks.bench_gc` -> `msgspec`; `tests.prof.perf.test_encode_decode` -> `benchmarks.bench_encodings` | no |
| 15 | msgspec | `msgspec` -> `msgspec.msgpack`; `msgspec.inspect` -> `msgspec._utils`; `msgspec.structs` -> `msgspec._utils` | no |
| 16 | aiohttp | `aiohttp._cookie_helpers` -> `aiohttp.log` | no |
| 17 | httpx | `httpx._models` -> `httpx._status_codes` | no |
| 18 | pydantic | `pydantic._internal._generate_schema` -> `pydantic.v1`; `pydantic.version` -> `pydantic._internal._git` | no |
| 19 | fastapi | `fastapi._compat.shared` -> `fastapi.types` | yes |
| 20 | django | `django.core.exceptions` -> `django.utils.hashable` | no |
| 21 | requests | `requests.structures` -> `requests.compat` | yes |
| 22 | anyio | `anyio._core._typedattr` -> `anyio._core._exceptions` | no |
| 23 | botocore | `botocore.vendored.requests.exceptions` -> `botocore.vendored.requests.packages.urllib3.exceptions` | no |
| 24 | rich | `rich._emoji_replace` -> `rich._emoji_codes`; `rich._unicode_data` -> `rich._unicode_data._versions` | no |
| 25 | datasette | `datasette.utils.asgi` -> `datasette.utils` | yes |
| 26 | archy | `archy.diff_summary` -> `archy.diff`; `archy.parse_models` -> `archy.complexity`; `archy.score_compare` -> `archy.diff_since` | no |
| 27 | sqlalchemy | `sqlalchemy.dialects.postgresql.operators` -> `sqlalchemy.sql.operators` | no |
| 28 | dagster | `dagster._vendored.croniter.croniter` -> `dagster._vendored.dateutil.tz` | yes |
| 29 | boto3 | `boto3.resources.collection` -> `boto3.resources.action` | no |
| 30 | ansible | `ansible.module_utils._internal._patches._dataclass_annotation_patch` -> `ansible.module_utils._internal._patches` | no |

## What this does not show

That any agent uses the chain facts, or that a lower depth is a better design.
