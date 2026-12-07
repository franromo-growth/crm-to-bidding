"""The value of a record at each funnel stage, by market, company size and email type.

value = probability of winning from that stage x annual contract value

The probability of winning is the product of the steps still ahead: a lead has
to become an MQL, then a demo, then an opportunity, then a won deal. Each step
is estimated on its own, because a step has far more examples than the final
sale: thousands of leads become MQLs, only a couple of hundred become
customers.

Within a step, the rate is a base rate adjusted by three factors: the market,
the company size and the email type. Each factor is estimated separately and
blended with the average, so the combinations never have to be estimated one
by one from a handful of deals.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from . import STAGES, VALUE_STAGES
from .data import Dataset
from .rates import (
    Estimate,
    NotEnoughHistory,
    blend_with_average,
    mature_only,
    observation,
    win_probability,
)

DIMENSIONS = ("market", "tier", "email_type")


@dataclass
class Step:
    """One funnel step, for example mql -> demo."""

    stage: str
    target: str
    base: Estimate
    factors: dict  # dimension -> {group: factor on the base rate}
    raw: dict  # dimension -> {group: Estimate}, before blending
    blended: dict  # dimension -> {group: (alpha, beta)}
    strength: dict  # dimension -> prior strength, in records
    calibration: float = 1.0
    population: dict = field(default_factory=dict)  # (market, tier, email) -> records

    def probability(self, market: str, tier: str, email_type: str) -> float:
        p = self.base.probability * self.calibration
        for dimension, group in zip(DIMENSIONS, (market, tier, email_type), strict=True):
            p *= self.factors[dimension][group]
        return min(p, 1.0)


@dataclass
class Values:
    as_of: str
    basis: str
    acv: dict  # tier -> value of one won deal
    steps: dict  # stage -> Step leaving that stage
    cells: list  # one dict per stage x market x tier x email type
    markets: dict  # (stage, market) -> value, low, high, records
    checks: dict  # stage -> comparison with the mature-records estimate

    def __post_init__(self):
        self._index = {(c["stage"], c["market"], c["tier"], c["email_type"]): c for c in self.cells}

    def cell(self, stage: str, market: str, tier: str, email_type: str) -> dict:
        return self._index[(stage, market, tier, email_type)]

    def win_probability(self, stage: str, market: str, tier: str, email_type: str) -> float:
        p = 1.0
        for later in VALUE_STAGES[VALUE_STAGES.index(stage) :]:
            p *= self.steps[later].probability(market, tier, email_type)
        return p


def quantile(sorted_values: list[float], q: float) -> float:
    position = q * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def fit_step(data: Dataset, stage: str, config: dict) -> Step:
    horizon = config["rates"]["horizon_days"]
    target = STAGES[STAGES.index(stage) + 1]
    leads = data.at_stage(stage)
    observed = {id(lead): observation(lead, stage, target, data.as_of, horizon) for lead in leads}
    base = win_probability(list(observed.values()), horizon)
    if base.wins <= 0 or base.probability >= 1:
        raise NotEnoughHistory(
            f"No record has gone from {stage} to {target} yet (or all have) up to "
            f"{data.as_of.date()}: {len(leads)} records at {stage}. "
            "The values need at least a few closed deals."
        )

    factors, raw, blended, strength = {}, {}, {}, {}
    for dimension in DIMENSIONS:
        groups: dict[str, list] = {}
        for lead in leads:
            groups.setdefault(getattr(lead, dimension), []).append(observed[id(lead)])
        raw[dimension] = {
            name: win_probability(obs, horizon) for name, obs in sorted(groups.items())
        }
        limits = config["rates"]["blending"][dimension]
        multiplier = config["rates"].get("strength_multiplier", 1.0)
        blended[dimension], strength[dimension] = blend_with_average(
            raw[dimension],
            limits["min"],
            limits["max"],
            multiplier if dimension == "market" else 1.0,
        )
        factors[dimension] = {
            name: (a / (a + b)) / base.probability for name, (a, b) in blended[dimension].items()
        }

    step = Step(stage, target, base, factors, raw, blended, strength)
    for lead in leads:
        key = (lead.market, lead.tier, lead.email_type)
        step.population[key] = step.population.get(key, 0) + 1
    # The three factors are estimated separately. Rescale so that, over the
    # records actually at this stage, the average rate equals the base rate.
    average = sum(step.probability(*key) * n for key, n in step.population.items()) / len(leads)
    step.calibration = base.probability / average
    return step


def contract_values(data: Dataset, config: dict) -> dict:
    """Value of one won deal per tier: the mean of the deals won so far.

    A tier with no won deal yet takes the mean value on its open proposals.
    """
    won: dict[str, list] = {}
    proposed: dict[str, list] = {}
    for lead in data.leads:
        if lead.won_at is not None:
            won.setdefault(lead.tier, []).append(lead.deal_acv)
        elif lead.deal_acv:
            proposed.setdefault(lead.tier, []).append(lead.deal_acv)
    acv = {}
    for tier in sorted({lead.tier for lead in data.leads}):
        amounts = won.get(tier) or proposed.get(tier)
        if not amounts:
            raise NotEnoughHistory(
                f"No deal, won or open, for {tier} companies up to {data.as_of.date()}."
            )
        acv[tier] = sum(amounts) / len(amounts)
    if config["values"]["basis"] == "margin":
        acv = {tier: v * config["values"]["gross_margin"] for tier, v in acv.items()}
    return acv


def compute(data: Dataset, config: dict) -> Values:
    settings = config["values"]
    horizon = config["rates"]["horizon_days"]
    rng = random.Random(settings["random_seed"])
    draws = settings["simulations"]
    tail = (1 - settings["interval"]) / 2
    acv = contract_values(data, config)
    steps = {stage: fit_step(data, stage, config) for stage in VALUE_STAGES}

    # Uncertainty: draw every step's base rate and every group's rate from what
    # the data supports, and recompute each value many times. Checked on other
    # random versions of the data, the 80% range holds the truth a little
    # more often than 80% of the time.
    step_draws = {}
    for stage, step in steps.items():
        hits = step.base.wins
        base = [rng.betavariate(hits + 0.5, step.base.weight - hits + 0.5) for _ in range(draws)]
        groups = {
            dimension: {
                name: [rng.betavariate(a, b) for _ in range(draws)]
                for name, (a, b) in step.blended[dimension].items()
            }
            for dimension in DIMENSIONS
        }
        step_draws[stage] = (base, groups)

    def simulate_step(stage: str, key: tuple) -> list[float]:
        base, groups = step_draws[stage]
        point = steps[stage].base.probability
        out = []
        for i in range(draws):
            # The base rate and the group rates come from the same records.
            # Each group draw already carries the uncertainty of the overall
            # level, so the factors are taken against the point estimate.
            # That uncertainty therefore enters once per dimension, which is
            # why the ranges hold the truth more often than they promise
            # (report, section 8). Left wide on purpose: see docs/decisions.md.
            p = steps[stage].calibration * base[i] / point**3
            for dimension, group in zip(DIMENSIONS, key, strict=True):
                p *= groups[dimension][group][i]
            out.append(min(p, 1.0))
        return out

    step_cache: dict[tuple, list] = {}
    cells, markets, checks = [], {}, {}
    values = Values(data.as_of.date().isoformat(), settings["basis"], acv, steps, [], {}, {})

    for position, stage in enumerate(VALUE_STAGES):
        population = steps[stage].population
        market_draws: dict[str, list] = {}
        market_value: dict[str, float] = {}
        market_records: dict[str, int] = {}
        expected_wins = 0.0
        for key in sorted(population):
            market, tier, _ = key
            records = population[key]
            probability = values.win_probability(stage, *key)
            simulated = [1.0] * draws
            for later in VALUE_STAGES[position:]:
                if (later, key) not in step_cache:
                    step_cache[(later, key)] = simulate_step(later, key)
                simulated = [
                    a * b for a, b in zip(simulated, step_cache[(later, key)], strict=True)
                ]
            ordered = sorted(p * acv[tier] for p in simulated)
            cells.append(
                dict(
                    stage=stage,
                    market=market,
                    tier=tier,
                    email_type=key[2],
                    records=records,
                    probability=probability,
                    value=probability * acv[tier],
                    low=quantile(ordered, tail),
                    high=quantile(ordered, 1 - tail),
                )
            )
            totals = market_draws.setdefault(market, [0.0] * draws)
            for i in range(draws):
                totals[i] += simulated[i] * acv[tier] * records
            market_value[market] = market_value.get(market, 0.0) + probability * acv[tier] * records
            market_records[market] = market_records.get(market, 0) + records
            expected_wins += probability * records
        for market, totals in market_draws.items():
            n = market_records[market]
            ordered = sorted(t / n for t in totals)
            markets[(stage, market)] = dict(
                value=market_value[market] / n,
                low=quantile(ordered, tail),
                high=quantile(ordered, 1 - tail),
                records=n,
            )
        # Cross-check against the simplest possible estimate: records old
        # enough to have fully played out, counted by hand.
        leads = data.at_stage(stage)
        mature, mature_records = mature_only(leads, stage, "won", data.as_of, horizon)
        checks[stage] = dict(
            model=expected_wins / len(leads),
            mature=mature,
            mature_records=mature_records,
            records=len(leads),
        )

    values.cells, values.markets, values.checks = cells, markets, checks
    values.__post_init__()
    return values
