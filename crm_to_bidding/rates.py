"""How often a record at one funnel stage reaches a later one.

Two difficulties, each handled by one function:

* Recent records have not had time to move on. `win_probability` counts them as
  undecided for the days they have not lived yet, instead of as failures
  (a Kaplan-Meier estimate).
* Small segments have noisy rates. `blend_with_average` pulls each segment
  towards the average, strongly when it has little data and hardly at all when
  it has plenty (an empirical-Bayes beta-binomial estimate).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from .data import Lead

NEVER = math.inf


@dataclass
class Estimate:
    probability: float
    records: int  # records the estimate is based on
    weight: float  # how many fully observed records that is worth
    wins: float  # probability * weight


def observation(
    lead: Lead, stage: str, target: str, as_of: datetime, horizon: int
) -> tuple[float, bool]:
    """(days observed after reaching `stage`, whether `target` was reached in the horizon)."""
    reached = lead.stages[stage]
    if target in lead.stages:
        days = (lead.stages[target] - reached).total_seconds() / 86400
        if days <= horizon:
            return days, True
        return NEVER, False
    observed = (as_of - reached).total_seconds() / 86400
    if lead.lost_at is not None and observed >= horizon:
        return NEVER, False
    # Open or lost, the record counts as a non-win for exactly as long as it
    # has been watched. A lost deal is not dropped on the day it is lost: that
    # would leave only the winners of its cohort in the count. It is not kept
    # for ever either: the winners of a young cohort are not in yet, so
    # keeping its losers longer than it has been watched drags the rate down.
    return observed, False


class NotEnoughHistory(ValueError):
    """The data does not yet hold a single decided outcome for some step."""


def win_probability(observations: list[tuple[float, bool]], horizon: int) -> Estimate:
    """Probability of the event within `horizon` days, allowing for records still open."""
    n = len(observations)
    if n == 0:
        return Estimate(0.0, 0, 0.0, 0.0)
    wins = sorted(days for days, won in observations if won)
    open_until = sorted(days for days, won in observations if not won)
    at_risk, surviving, variance_sum = n, 1.0, 0.0
    i = j = 0
    while i < len(wins):
        moment = wins[i]
        while j < len(open_until) and open_until[j] < moment:
            at_risk -= 1
            j += 1
        same_moment = 0
        while i < len(wins) and wins[i] == moment:
            same_moment += 1
            i += 1
        if at_risk <= 0:
            break
        surviving *= 1 - same_moment / at_risk
        if at_risk > same_moment:
            variance_sum += same_moment / (at_risk * (at_risk - same_moment))
        at_risk -= same_moment
    probability = 1 - surviving
    variance = surviving * surviving * variance_sum
    if 0 < probability < 1 and variance > 0:
        weight = min(n, probability * (1 - probability) / variance)
    else:
        weight = sum(min(days, horizon) / horizon if not won else 1 for days, won in observations)
    return Estimate(probability, n, weight, probability * weight)


def mature_only(
    leads: list[Lead], stage: str, target: str, as_of: datetime, horizon: int
) -> tuple[float | None, int]:
    """The simple cross-check: only records old enough to have fully played out."""
    old = [lead for lead in leads if (as_of - lead.stages[stage]).days >= horizon]
    if not old:
        return None, 0
    reached = sum(observation(lead, stage, target, as_of, horizon)[1] for lead in old)
    return reached / len(old), len(old)


def blend_with_average(
    groups: dict[str, Estimate],
    strength_min: float,
    strength_max: float,
    multiplier: float = 1.0,
) -> tuple[dict[str, tuple[float, float]], float]:
    """Pull each group's rate towards the pooled rate.

    Returns, per group, the two parameters of its Beta distribution after
    blending, and the prior strength: how many average records every group is
    blended with. The strength is estimated from how much the groups really
    differ beyond what chance explains, then kept inside the given limits.
    """
    total_weight = sum(g.weight for g in groups.values())
    pooled = sum(g.wins for g in groups.values()) / total_weight
    pooled = min(max(pooled, 1e-6), 1 - 1e-6)
    spread = sum(g.weight * (g.probability - pooled) ** 2 for g in groups.values()) / total_weight
    chance = pooled * (1 - pooled) * len(groups) / total_weight
    real_spread = spread - chance
    if real_spread <= 0:
        strength = strength_max
    else:
        strength = pooled * (1 - pooled) / real_spread - 1
        strength = min(max(strength, strength_min), strength_max)
    strength *= multiplier
    alpha, beta = pooled * strength, (1 - pooled) * strength
    return (
        {name: (alpha + g.wins, beta + g.weight - g.wins) for name, g in groups.items()},
        strength,
    )
