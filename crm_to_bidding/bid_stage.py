"""Which funnel stage each platform should optimise towards, market by market.

The rule is the same everywhere: one stage only, the deepest one that still
meets what the platform asks for. What each platform asks for is different,
and is read from config.toml (sources in docs/platforms.md).
"""

from __future__ import annotations

from datetime import timedelta
from statistics import median

from . import STAGES
from .data import Dataset


def recommend(data: Dataset, config: dict) -> dict:
    settings = config["bid_stage"]
    lookback = settings["lookback_days"]
    since = data.as_of - timedelta(days=lookback)
    out = {}
    for platform, rule in settings["platforms"].items():
        leads = [x for x in data.leads if x.platform == platform]
        if not leads:
            continue
        recent_leads = [x for x in leads if x.created > since]
        account_leads_per_month = len(recent_leads) * 30 / lookback
        account_ok = account_leads_per_month >= rule.get("min_account_leads_per_month", 0)
        markets = {}
        for market in sorted({x.market for x in leads}):
            market_leads = [x for x in leads if x.market == market]
            markets[market] = _deepest(
                market_leads, since, lookback, rule, account_ok, settings["comfort"]
            )
            # A bid strategy learns from its own conversions. If each campaign
            # runs its own, the volume that counts is the campaign's.
            markets[market]["campaigns"] = {
                campaign: _deepest(
                    [x for x in market_leads if x.campaign_id == campaign],
                    since,
                    lookback,
                    rule,
                    account_ok,
                    settings["comfort"],
                )
                for campaign in sorted({x.campaign_id for x in market_leads})
            }
        groupings = [
            dict(
                name=g["name"],
                short=g["short"],
                cost=g["cost"],
                campaigns=len({x.campaign_id for x in leads if x.channel in g["channels"]}),
                **_deepest(
                    [x for x in leads if x.channel in g["channels"]],
                    since,
                    lookback,
                    rule,
                    account_ok,
                    settings["comfort"],
                ),
            )
            for g in rule.get("groupings", [])
        ]
        out[platform] = dict(
            rule=rule,
            markets=markets,
            groupings=groupings,
            account_leads_per_month=account_leads_per_month,
            account_ok=account_ok,
        )
    return out


def _deepest(
    leads: list, since, lookback: int, rule: dict, account_ok: bool, comfort: float
) -> dict:
    """Volume per stage for one group of leads, and the deepest stage it can bid on.

    `primary` is the deepest stage with room above the floor; `floor` the
    deepest that only reaches it.
    """
    max_delay = rule.get("max_delay_days")
    rows = []
    for stage in STAGES:
        recent = [x for x in leads if stage in x.stages and x.stages[stage] > since]
        delays = [(x.stages[stage] - x.created).total_seconds() / 86400 for x in recent]
        in_time = [
            x
            for x, days in zip(recent, delays, strict=True)
            if max_delay is None or days <= max_delay
        ]
        # The tag counts every lead. A later stage only reaches the platform
        # for certain if the lead carries its click ID.
        usable = [x for x in in_time if stage == "lead" or x.click_id]
        per_period = len(usable) * rule["per_days"] / lookback
        if_all_tracked = len(in_time) * rule["per_days"] / lookback
        # Share of old enough leads that reached the stage in time.
        old = [x for x in leads if x.created <= since]
        reached = sum(
            stage in x.stages
            and (max_delay is None or (x.stages[stage] - x.created).days <= max_delay)
            for x in old
        )
        rate = reached / len(old) if old else 0.0
        other_rules = stage == "lead" or (
            account_ok
            and rule.get("min_rate_from_lead", 0.0) <= rate <= rule.get("max_rate_from_lead", 1.0)
        )
        rows.append(
            dict(
                stage=stage,
                per_period=per_period,
                per_period_if_tracked=if_all_tracked,
                per_30_days=len(usable) * 30 / lookback,
                enough_if_tracked=if_all_tracked >= rule["min_conversions"] and other_rules,
                median_delay_days=median(delays) if delays else None,
                rate_from_lead=rate,
                enough=per_period >= rule["min_conversions"] and other_rules,
                comfortable=per_period >= rule["min_conversions"] * comfort and other_rules,
            )
        )
    comfortable = [r for r in rows if r["comfortable"]]
    eligible = [r for r in rows if r["enough"]]
    tracked = [r for r in rows if r["enough_if_tracked"]]
    return dict(
        stages=rows,
        primary=comfortable[-1]["stage"] if comfortable else None,
        floor=eligible[-1]["stage"] if eligible else None,
        floor_if_all_tracked=tracked[-1]["stage"] if tracked else None,
    )
