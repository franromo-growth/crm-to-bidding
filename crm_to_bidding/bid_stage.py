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
        max_delay = rule.get("max_delay_days")
        markets = {}
        for market in sorted({x.market for x in leads}):
            rows = []
            market_leads = [x for x in leads if x.market == market]
            for stage in STAGES:
                recent = [x for x in market_leads if stage in x.stages and x.stages[stage] > since]
                delays = [(x.stages[stage] - x.created).total_seconds() / 86400 for x in recent]
                in_time = [
                    x
                    for x, days in zip(recent, delays, strict=True)
                    if max_delay is None or days <= max_delay
                ]
                # The tag counts every lead. A later stage only reaches the
                # platform if the lead carries its click ID.
                usable = [x for x in in_time if stage == "lead" or x.click_id]
                per_period = len(usable) * rule["per_days"] / lookback
                if_all_tracked = len(in_time) * rule["per_days"] / lookback
                # Share of old enough leads that reached the stage in time.
                old = [x for x in market_leads if x.created <= since]
                reached = sum(
                    stage in x.stages
                    and (max_delay is None or (x.stages[stage] - x.created).days <= max_delay)
                    for x in old
                )
                rate = reached / len(old) if old else 0.0
                other_rules = stage == "lead" or (
                    account_ok
                    and rule.get("min_rate_from_lead", 0.0)
                    <= rate
                    <= rule.get("max_rate_from_lead", 1.0)
                )
                enough = per_period >= rule["min_conversions"] and other_rules
                enough_if_tracked = if_all_tracked >= rule["min_conversions"] and other_rules
                rows.append(
                    dict(
                        stage=stage,
                        per_period=per_period,
                        per_30_days=len(usable) * 30 / lookback,
                        enough_if_tracked=enough_if_tracked,
                        median_delay_days=median(delays) if delays else None,
                        rate_from_lead=rate,
                        enough=enough,
                    )
                )
            eligible = [r for r in rows if r["enough"]]
            tracked = [r for r in rows if r["enough_if_tracked"]]
            markets[market] = dict(
                stages=rows,
                primary=eligible[-1]["stage"] if eligible else None,
                primary_if_all_tracked=tracked[-1]["stage"] if tracked else None,
            )
        out[platform] = dict(
            rule=rule,
            markets=markets,
            account_leads_per_month=account_leads_per_month,
            account_ok=account_ok,
        )
    return out
