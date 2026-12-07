"""Compare what the ad platforms report with what the CRM holds.

Three checks:

1. Click-ID capture. Without a click ID, later funnel stages cannot be sent
   back to the platform. A running alarm watches the weekly capture rate of
   each market and says when it dropped and by how much.
2. Tag against CRM. Leads counted by the platform tag, divided by leads in the
   CRM. A platform that claims clearly more than the CRM holds is flagged.
3. Euros. The value of the conversions the bidder never received, and the
   value a platform claims that the CRM cannot confirm. Neither is lost
   revenue: the leads exist and may still close.
"""

from __future__ import annotations

import math
import random
from bisect import bisect_right
from datetime import date, timedelta
from functools import cache

from .data import Dataset
from .rates import Estimate, blend_with_average
from .values import Values


def wilson(successes: int, n: int, z: float = 1.2816) -> tuple[float, float]:
    """Range for a proportion that behaves well with small counts (80 % by default)."""
    if n == 0:
        return 0.0, 1.0
    p = successes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    scale = 1 + z * z / n
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


@cache
def _binomial_cdf(n: int, p: float) -> tuple:
    pmf, total, out = (1 - p) ** n, 0.0, []
    for k in range(n + 1):
        total += pmf
        out.append(total)
        pmf *= (n - k) / (k + 1) * p / (1 - p)
    return tuple(out)


def _binomial(rng: random.Random, n: int, p: float) -> int:
    p = min(max(round(p, 6), 1e-6), 1 - 1e-6)
    spread = n * p * (1 - p)
    if spread > 30 or (1 - p) ** n == 0.0:
        # Plenty of data: the normal curve is close enough and never overflows.
        return min(n, max(0, round(rng.gauss(n * p, spread**0.5))))
    return min(bisect_right(_binomial_cdf(n, p), rng.random()), n)


class Alarm:
    """A running score that grows when captures fall short of normal (CUSUM).

    Each week adds evidence for "the rate has dropped" over "nothing changed".
    Good weeks pull the score back to zero. The alarm fires when the score
    passes a threshold set by simulation, so that a healthy market almost
    never triggers it.
    """

    def __init__(self, normal_rate: float, drop: float):
        lowered = normal_rate * (1 - drop)
        self.normal_rate = normal_rate
        self.per_capture = math.log(lowered / normal_rate)
        self.per_miss = math.log((1 - lowered) / (1 - normal_rate))

    def scores(self, weeks: list[tuple[int, int]]) -> list[float]:
        score, out = 0.0, []
        for captured, n in weeks:
            score = max(
                0.0,
                score + captured * self.per_capture + (n - captured) * self.per_miss,
            )
            out.append(score)
        return out

    def threshold(
        self, sizes: list[int], false_alarm: float, rng: random.Random, known: tuple
    ) -> float:
        """Score that a healthy market passes only `false_alarm` of the time.

        The normal rate is itself an estimate from a few weeks. Each simulated
        history draws its true rate from what those weeks support (`known`, the
        two parameters of a Beta), so a market whose normal is poorly known
        gets a higher threshold.
        """
        peaks = []
        for _ in range(4000):
            rate = rng.betavariate(*known)
            weeks = [(_binomial(rng, n, rate), n) for n in sizes]
            peaks.append(max(self.scores(weeks), default=0.0))
        peaks.sort()
        return peaks[min(len(peaks) - 1, int(len(peaks) * (1 - false_alarm)))]


def _most_likely_start(weeks: list[tuple[int, int]], fired: int, normal: float) -> int:
    """The week the drop most likely began, given that the alarm fired.

    For each candidate week, the weeks before it are scored at the normal rate
    and the weeks from it on at their own rate. The best fit wins.
    """

    def fit(counts: list[tuple[int, int]], rate: float) -> float:
        rate = min(max(rate, 1e-6), 1 - 1e-6)
        return sum(c * math.log(rate) + (n - c) * math.log(1 - rate) for c, n in counts)

    best, best_fit = fired, -math.inf
    for start in range(fired + 1):
        after = weeks[start:]
        captured, n = sum(c for c, _ in after), sum(n for _, n in after)
        if n == 0 or captured / n >= normal:
            continue
        total = fit(weeks[:start], normal) + fit(after, captured / n)
        if total > best_fit:
            best, best_fit = start, total
    return best


def _week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def click_id_capture(data: Dataset, config: dict) -> dict:
    settings = config["reconciliation"]
    learn = settings["baseline_weeks"]
    weekly = {}
    for market in sorted({lead.market for lead in data.leads}):
        by_week: dict[date, list] = {}
        for lead in data.leads:
            if lead.market == market:
                cell = by_week.setdefault(_week(lead.created.date()), [0, 0])
                cell[0] += bool(lead.click_id)
                cell[1] += 1
        weeks = sorted(by_week)
        weekly[market] = (weeks, [tuple(by_week[w]) for w in weeks])

    # The normal rate of a small market rests on few leads, so it is blended
    # with the other markets, the same way the funnel rates are.
    baselines = {}
    for market, (_, counts) in weekly.items():
        captured = sum(c for c, _ in counts[:learn])
        n = sum(n for _, n in counts[:learn])
        baselines[market] = Estimate(captured / n, n, n, captured)
    blended, _ = blend_with_average(
        baselines,
        config["rates"]["blending"]["market"]["min"],
        config["rates"]["blending"]["market"]["max"],
    )

    out = {}
    for market, (weeks, counts) in weekly.items():
        a, b = blended[market]
        normal = a / (a + b)
        alarm = Alarm(normal, settings["drop_to_detect"])
        rng = random.Random(f"alarm:{market}")
        watched = counts[learn:]
        limit = alarm.threshold(
            [n for _, n in watched], settings["false_alarm_probability"], rng, (a, b)
        )
        scores = alarm.scores(watched)
        fired = next((i for i, s in enumerate(scores) if s > limit), None)
        result = dict(
            weeks=weeks,
            counts=counts,
            normal_rate=normal,
            baseline_leads=baselines[market].records,
            threshold=limit,
            alarm_week=None,
        )
        if fired is not None:
            start = _most_likely_start(watched, fired, normal)
            after = watched[start:]
            captured, n = sum(c for c, _ in after), sum(n for _, n in after)
            low, high = wilson(n - captured, n)
            result.update(
                alarm_week=weeks[learn + fired],
                drop_start=weeks[learn + start],
                weeks_to_alarm=fired - start + 1,
                rate_after=captured / n,
                leads_after=n,
                missing_after=n - captured,
                missing_share=(n - captured) / n,
                missing_share_low=low,
                missing_share_high=high,
            )
        out[market] = result
    return out


def detection_power(capture: dict, config: dict) -> dict:
    """How fast a drop would be noticed in each market, by simulation.

    This is what the alarm can and cannot see: small markets have few leads a
    week, so a small drop takes long to stand out from chance.
    """
    settings = config["reconciliation"]
    out = {}
    for market, result in capture.items():
        learn = settings["baseline_weeks"]
        # With less history than the learning period, use the weeks there are.
        sizes = [n for _, n in result["counts"][learn:]] or [n for _, n in result["counts"]]
        typical = max(1, round(sum(sizes) / len(sizes)))
        alarm = Alarm(result["normal_rate"], settings["drop_to_detect"])
        rng = random.Random(f"power:{market}")
        rows = {}
        for loss in (0.10, 0.20, 0.30):
            rate = result["normal_rate"] * (1 - loss)
            waits = []
            for _ in range(300):
                weeks = [(_binomial(rng, typical, rate), typical) for _ in range(26)]
                scores = alarm.scores(weeks)
                hit = next(
                    (i + 1 for i, s in enumerate(scores) if s > result["threshold"]),
                    None,
                )
                waits.append(hit if hit else 99)
            waits.sort()
            rows[loss] = dict(
                median_weeks=waits[len(waits) // 2],
                within_4_weeks=sum(w <= 4 for w in waits) / len(waits),
            )
        out[market] = dict(leads_per_week=typical, losses=rows)
    return out


def tag_against_crm(data: Dataset, config: dict) -> list[dict]:
    """Leads the platform tag reports, per lead in the CRM.

    Counted over the whole period and over the last `recent_days`, so that a
    tag that broke last month is not diluted by a year of good data.
    """
    settings = config["reconciliation"]
    recent_from = (data.as_of - timedelta(days=settings["recent_days"])).date()
    crm: dict[tuple, list] = {}
    for lead in data.leads:
        cell = crm.setdefault((lead.platform, lead.market), [0, 0])
        cell[0] += 1
        cell[1] += lead.created.date() > recent_from
    reported: dict[tuple, list] = {}
    for row in data.platform:
        if row["conversion_action"] == "lead":
            market = data.campaigns[row["campaign_id"]]["market"]
            cell = reported.setdefault((row["platform"], market), [0, 0, 0])
            cell[0] += int(row["conversions"])
            cell[1] += int(row["of_which_view_through"])
            cell[2] += int(row["conversions"]) * (date.fromisoformat(row["date"]) > recent_from)
    low, high = settings["tag_ratio_low"], settings["tag_ratio_high"]
    out = []
    for key in sorted(set(crm) | set(reported)):
        total, views, recent = reported.get(key, [0, 0, 0])
        leads, recent_leads = crm.get(key, [0, 0])
        ratio = total / leads if leads else math.inf
        recent_ratio = recent / recent_leads if recent_leads else None
        # A recent ratio on a handful of leads is noise: ask for 100.
        recent_off = (
            recent_ratio is not None and recent_leads >= 100 and not low <= recent_ratio <= high
        )
        out.append(
            dict(
                platform=key[0],
                market=key[1],
                crm_leads=leads,
                platform_leads=total,
                view_through=views,
                ratio=ratio,
                ratio_clicks_only=(total - views) / leads if leads else math.inf,
                recent_ratio=recent_ratio,
                recent_leads=recent_leads,
                flagged=not low <= ratio <= high or recent_off,
            )
        )
    return out


def in_euros(data: Dataset, values: Values, capture: dict, tags: list[dict], config: dict) -> dict:
    """Translate the gaps into conversion value, by market.

    Only leads from platforms that bid on the value count: a missing value
    costs nothing where the platform would not have used it.
    """
    settings = config["reconciliation"]
    bidders = {
        name for name, rule in config["bid_stage"]["platforms"].items() if rule["bids_on_value"]
    }
    window = config["google_upload"]["email_only_max_age_days"]
    not_received = {}
    for market, result in capture.items():
        if result["alarm_week"] is None:
            continue
        start = result["drop_start"]
        stages = {}
        for stage in ("mql", "demo", "opportunity", "won"):
            events = [
                lead
                for lead in data.leads
                if lead.market == market
                and lead.platform in bidders
                and stage in lead.stages
                and _week(lead.created.date()) >= start
            ]
            missing = [lead for lead in events if not lead.click_id]

            def worth(lead, stage=stage):
                if stage == "won":
                    return lead.deal_acv
                return values.cell(stage, lead.market, lead.tier, lead.email_type)["value"]

            missing_value = sum(worth(lead) for lead in missing)
            expected_missing = (1 - result["normal_rate"]) * len(events)
            excess_share = max(0.0, 1 - expected_missing / len(missing)) if missing else 0.0
            # The limit runs from the click to the day of the upload, which is today.
            in_window = [lead for lead in missing if (data.as_of - lead.created).days <= window]
            stages[stage] = dict(
                events=len(events),
                missing=len(missing),
                missing_value=missing_value,
                excess_value=missing_value * excess_share,
                sendable_by_email_value=sum(worth(lead) for lead in in_window),
                too_late_for_email=len(missing) - len(in_window),
            )
        not_received[market] = stages

    unconfirmed = []
    for row in tags:
        if row["flagged"] and row["view_through"]:
            leads = [
                lead
                for lead in data.leads
                if lead.platform == row["platform"] and lead.market == row["market"]
            ]
            average = sum(
                values.cell("lead", lead.market, lead.tier, lead.email_type)["value"]
                for lead in leads
            ) / len(leads)
            unconfirmed.append(
                dict(
                    platform=row["platform"],
                    market=row["market"],
                    view_through=row["view_through"],
                    value=row["view_through"] * average,
                )
            )
    return dict(
        not_received=not_received,
        unconfirmed=unconfirmed,
        assumed_match_rate=settings["assumed_email_match_rate"],
        platforms=sorted(bidders),
    )
