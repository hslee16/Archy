"""The text form of the longest chain and its cut, for `score` and `diff`.

The wording states what is so and advises nothing: the pre-registration
(docs/research/DEPTH_CHAIN_PREREG.md) allows a remedy verb only after a blind
judgment of the cuts.
"""

from __future__ import annotations

from archy.cli_render_common import _format_lines
from archy.depth_chain import ChainLink, ChainStep, DepthChain
from archy.parse_models import format_names


def _depth_chain_lines(chain: DepthChain) -> list[str]:
    return [
        f"# longest chain: {chain.depth} {_plural(chain.depth, 'link')}, {_ties(chain)}; "
        f"{_tests(chain)}",
        f"#   {_step(chain.steps[0])}",
        *(
            f"#   -> {_step(step)}{format_names(hop.link.names)}{_more(hop.imports)}"
            for hop, step in zip(chain.hops, chain.steps[1:], strict=True)
        ),
        *_cut_lines(chain),
    ]


def _plural(n: int, noun: str) -> str:
    return noun if n == 1 else f"{noun}s"


def _ties(chain: DepthChain) -> str:
    if chain.ties == 1:
        return "the only chain that long"
    return f"one of {chain.ties} chains that long"


def _tests(chain: DepthChain) -> str:
    starts = "it starts in a test" if chain.test_rooted else "it does not start in a test"
    if chain.ties == 1:
        return starts
    if chain.test_rooted_ties == chain.ties:
        return f"{starts}, as does every one of them"
    if not chain.test_rooted_ties:
        return f"{starts}, and none of them does"
    return f"{starts} ({chain.test_rooted_ties} of the {chain.ties} do)"


def _step(step: ChainStep) -> str:
    if step.size == 1:
        return step.modules[0]
    more = step.size - len(step.modules)
    rest = f", +{more} more" if more else ""
    return f"cycle of {step.size} modules ({', '.join(step.modules)}{rest})"


def _more(imports: int) -> str:
    return f"  (1 of {imports} imports joining these steps)" if imports > 1 else ""


def _cut_lines(chain: DepthChain) -> list[str]:
    cut = chain.cut
    inside = " (imports inside a cycle were not tried)" if chain.through_cycle else ""
    lines = []
    if cut.no_single_link:
        lines.append(f"# no single import shortens every longest chain{inside}")
    after = f"the longest chain is {cut.depth_after} {_plural(cut.depth_after, 'link')}"
    if not cut.imports:
        return [
            *lines,
            f"# the smallest set that shortens every longest chain is {cut.size} imports, "
            "too many to list",
        ]
    these = "this import" if cut.size == 1 else f"these {cut.size} imports"
    return [
        *lines,
        f"# without {these} {after}, not {chain.depth}{'' if cut.no_single_link else inside}:",
        *(f"#   {_import(link)}" for link in cut.imports),
    ]


def _import(link: ChainLink) -> str:
    return f"{link.source} -> {link.target}  {_format_lines(link.lines)}{format_names(link.names)}"
