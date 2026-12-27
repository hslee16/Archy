"""The text form of the longest chain, for `score` and `diff`."""

from __future__ import annotations

from archy.depth_chain import ChainStep, DepthChain
from archy.parse_models import format_names


def _depth_chain_json(chain: DepthChain | None) -> dict | None:
    return None if chain is None else chain.model_dump(mode="json")


def _depth_chain_lines(chain: DepthChain) -> list[str]:
    return [
        f"# longest chain: {chain.depth} {_plural(chain.depth, 'link')}, {_ties(chain)}; "
        f"{_tests(chain)}",
        f"#   {_step(chain.steps[0])}",
        *(
            f"#   -> {_step(step)}{format_names(hop.link.names)}{_more(hop.imports)}"
            for hop, step in zip(chain.hops, chain.steps[1:], strict=True)
        ),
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
