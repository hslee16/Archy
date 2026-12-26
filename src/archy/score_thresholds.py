"""Score tolerance shared by the history gate and comparison reports.

archy:owns        is_regression
archy:mirrored-by is_regression -> archy.history, archy.score_compare,
                  archy.score_compare_models
"""

from __future__ import annotations

# The default score tolerance for both the report and the strict gate.
TOLERANCE = 0.02
# A change written as 0.02 in decimal is not 0.02 in binary (0.01 - 0.03 is
# -0.019999999999999997), so a comparison with either threshold allows this much.
FLOAT_SLACK = 1e-9


def is_regression(change: float, tolerance: float = TOLERANCE) -> bool:
    return change < -tolerance - FLOAT_SLACK
