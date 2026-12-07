"""Two uses of running the calculation on an earlier date.

* Change rule: a value already sent to the platform is only replaced when the
  new estimate is clearly different. Bidding systems relearn after every
  change, so small moves are not worth it.
* Backtest: the values computed then are compared with what those leads went
  on to bring.
"""

from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path

from .data import Dataset
from .values import Values


def read_sent_values(path: Path) -> dict:
    """The values in the platform today, from the values.csv of an earlier run."""
    with path.open(newline="", encoding="utf-8") as f:
        return {
            (r["stage"], r["market"], r["company_size"], r["email_type"]): float(
                r["value_to_send_eur"]
            )
            for r in csv.DictReader(f)
        }


def apply_change_rule(current: Values, previous: Values | dict | None, config: dict) -> dict:
    """`previous` is what the platform holds: a dict read from an earlier
    values.csv, or, failing that, the values recomputed on an earlier date."""
    threshold = config["change_rule"]["min_relative_change"]
    rows, changed, new = [], 0, 0
    if isinstance(previous, Values):
        previous = {
            (c["stage"], c["market"], c["tier"], c["email_type"]): c["value"]
            for c in previous.cells
        }
    previous = previous or {}
    for cell in current.cells:
        key = (cell["stage"], cell["market"], cell["tier"], cell["email_type"])
        before = previous.get(key)
        if not before:
            rows.append(dict(cell, previous=None, send=cell["value"], action="new"))
            new += 1
            continue
        move = cell["value"] / before - 1
        outside = not cell["low"] <= before <= cell["high"]
        replace = abs(move) > threshold and outside
        changed += replace
        rows.append(
            dict(
                cell,
                previous=before,
                move=move,
                send=cell["value"] if replace else before,
                action="change" if replace else "keep",
            )
        )
    return dict(rows=rows, changed=changed, new=new, kept=len(rows) - changed - new)


def backtest(data: Dataset, previous: Values, previous_as_of, config: dict) -> dict:
    """Leads created in the horizon before the earlier date: predicted against actual."""
    horizon = config["rates"]["horizon_days"]
    margin = config["values"]["gross_margin"] if config["values"]["basis"] == "margin" else 1.0
    start = previous_as_of - timedelta(days=horizon)
    by_market: dict[str, dict] = {}
    for lead in data.leads:
        if not start < lead.created <= previous_as_of:
            continue
        row = by_market.setdefault(
            lead.market, dict(leads=0, predicted=0.0, variance=0.0, actual=0.0)
        )
        row["leads"] += 1
        try:
            cell = previous.cell("lead", lead.market, lead.tier, lead.email_type)
        except KeyError:
            continue
        p, contract = cell["probability"], previous.acv[lead.tier]
        row["predicted"] += cell["value"]
        row["variance"] += p * (1 - p) * contract**2
        if lead.won_at is not None:
            row["actual"] += lead.deal_acv * margin
    total = {
        field: sum(r[field] for r in by_market.values())
        for field in ("leads", "predicted", "variance", "actual")
    }
    for row in [*by_market.values(), total]:
        # 80 % range of what chance alone gives when the values are right.
        spread = 1.2816 * row["variance"] ** 0.5
        row["low"], row["high"] = max(0.0, row["predicted"] - spread), row["predicted"] + spread
    return dict(
        start=start,
        end=previous_as_of,
        markets=dict(sorted(by_market.items())),
        total=total,
    )


def by_channel(data: Dataset, values: Values, config: dict) -> list[dict]:
    """Do leads from each channel close as the values say they should?

    The values do not look at where a lead came from: the same company is worth
    the same whatever ad brought it. This check shows how far each channel sits
    from that. The gap belongs in the ROAS target and the budget of the channel,
    not in the value of the lead.
    """
    horizon = config["rates"]["horizon_days"]
    margin = config["values"]["gross_margin"] if config["values"]["basis"] == "margin" else 1.0
    cut = data.as_of - timedelta(days=horizon)
    rows: dict[tuple, dict] = {}
    for lead in data.leads:
        if lead.created > cut:
            continue
        row = rows.setdefault(
            (lead.platform, lead.channel),
            dict(leads=0, predicted=0.0, variance=0.0, actual=0.0, won=0),
        )
        cell = values.cell("lead", lead.market, lead.tier, lead.email_type)
        p, contract = cell["probability"], values.acv[lead.tier] * margin
        row["leads"] += 1
        row["predicted"] += p * contract
        row["variance"] += p * (1 - p) * contract**2
        if lead.won_at is not None:
            row["actual"] += lead.deal_acv * margin
            row["won"] += 1
    out = []
    for (platform, channel), row in sorted(rows.items()):
        # 80 % range of what chance alone would give if the values were right.
        spread = 1.2816 * row["variance"] ** 0.5
        low, high = max(0.0, row["predicted"] - spread), row["predicted"] + spread
        out.append(
            dict(
                platform=platform,
                channel=channel,
                leads=row["leads"],
                won=row["won"],
                predicted=row["predicted"],
                actual=row["actual"],
                ratio=row["actual"] / row["predicted"],
                low=low,
                high=high,
                outside=not low <= row["actual"] <= high,
            )
        )
    return out
