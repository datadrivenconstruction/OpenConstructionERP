"""Compare unit rates only with rates of the same unit.

A rate per window and a rate per metre of skirting do not count the same thing,
so one median over a whole bill flags ordinary work and teaches the estimator
to ignore the warning.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from dataclasses import dataclass

#: Fewer priced lines of one unit than this say nothing about what is usual.
MIN_COMPARABLE = 5


@dataclass(frozen=True)
class RateLimit:
    """What is usual for one group of comparable rates."""

    median: float
    limit: float
    count: int


def comparable_unit(unit: object) -> str | None:
    """Return the unit a rate may be compared within, or ``None``.

    ``None`` means the rate is not comparable at all: no unit, a section header,
    or a lump sum, which prices a whole piece of work.
    """
    from app.modules.boq.units import is_lump_sum_unit, normalise_unit

    raw = str(unit or "").strip()
    if not raw or raw.lower() == "section" or is_lump_sum_unit(raw):
        return None
    return normalise_unit(raw) or raw.lower()


def _quantile(ordered: list[float], fraction: float) -> float:
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def rate_limits(rows: Iterable[tuple[Hashable | None, float]], factor: float) -> dict[Hashable, RateLimit]:
    """Return the limit above which a rate stands out, per group.

    The limit is ``factor`` times the median, widened for a group whose rates are
    spread far apart anyway: counted items run from a socket to a window, and
    there the upper fence of the quartiles (taken as ratios) applies instead.

    Args:
        rows: ``(group key, rate)`` pairs. A ``None`` key or a rate of zero or
            less is left out.
        factor: Multiple of the median that a tight group allows.

    Returns:
        One entry per group with at least :data:`MIN_COMPARABLE` rates.
    """
    groups: dict[Hashable, list[float]] = {}
    for key, rate in rows:
        if key is not None and rate > 0:
            groups.setdefault(key, []).append(rate)

    limits: dict[Hashable, RateLimit] = {}
    for key, rates in groups.items():
        if len(rates) < MIN_COMPARABLE:
            continue
        rates.sort()
        lower, median, upper = (_quantile(rates, f) for f in (0.25, 0.5, 0.75))
        fence = upper * (upper / lower) ** 1.5
        limits[key] = RateLimit(median=median, limit=max(median * factor, fence), count=len(rates))
    return limits
