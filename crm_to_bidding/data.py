"""Load the contract tables and cut them at a date.

Everything downstream works on a Dataset "as of" a moment in time: it only
contains what the CRM and the platforms knew at that moment. That is what lets
the pipeline be run on the past and checked against what happened next.
"""

from __future__ import annotations

import csv
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

from . import STAGES, TIER_OF_BAND

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "synthetic"
CONFIG = ROOT / "config.toml"
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def load_config(path: Path = CONFIG) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def _read(folder: Path, name: str) -> list[dict]:
    with (folder / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@dataclass
class Lead:
    lead_id: str
    created: datetime
    market: str
    campaign_id: str
    platform: str
    channel: str
    click_id_type: str
    click_id: str
    email_sha256: str
    email_type: str
    tier: str
    stages: dict  # stage -> datetime reached, only what is known as of the cut
    lost_at: datetime | None = None
    deal_acv: int | None = None

    @property
    def won_at(self) -> datetime | None:
        return self.stages.get("won")


@dataclass
class Dataset:
    as_of: datetime
    leads: list[Lead]
    campaigns: dict
    performance: list[dict]
    platform: list[dict]

    def at_stage(self, stage: str) -> list[Lead]:
        return [lead for lead in self.leads if stage in lead.stages]


def load(data_dir: Path = DATA_DIR, as_of: date | None = None) -> Dataset:
    data_dir = Path(data_dir)
    campaigns = {r["campaign_id"]: r for r in _read(data_dir, "campaigns.csv")}
    performance = _read(data_dir, "daily_performance.csv")
    if as_of is None:
        as_of = date.fromisoformat(max(r["date"] for r in performance))
    cut = datetime.combine(as_of, time(23, 59, 59))
    day = as_of.isoformat()

    events: dict[str, dict] = {}
    for r in _read(data_dir, "funnel_events.csv"):
        when = datetime.strptime(r["occurred_at"], STAMP)
        if when <= cut:
            events.setdefault(r["lead_id"], {})[r["stage"]] = when
    deals = {}
    for r in _read(data_dir, "deals.csv"):
        if datetime.strptime(r["created_at"], STAMP) <= cut:
            deals[r["lead_id"]] = r

    leads = []
    for r in _read(data_dir, "leads.csv"):
        created = datetime.strptime(r["created_at"], STAMP)
        if created > cut:
            continue
        campaign = campaigns[r["campaign_id"]]
        lead = Lead(
            lead_id=r["lead_id"],
            created=created,
            market=r["market"],
            campaign_id=r["campaign_id"],
            platform=campaign["platform"],
            channel=campaign["channel"],
            click_id_type=r["click_id_type"],
            click_id=r["click_id"],
            email_sha256=r["email_sha256"],
            email_type=r["email_type"],
            tier=TIER_OF_BAND[r["company_size_band"]],
            stages={s: events[r["lead_id"]][s] for s in STAGES if s in events[r["lead_id"]]},
        )
        deal = deals.get(lead.lead_id)
        if deal:
            lead.deal_acv = int(deal["acv_eur"])
            if deal["status"] == "lost":
                closed = datetime.strptime(deal["closed_at"], STAMP)
                if closed <= cut:
                    lead.lost_at = closed
        leads.append(lead)

    return Dataset(
        as_of=cut,
        leads=leads,
        campaigns=campaigns,
        performance=[r for r in performance if r["date"] <= day],
        platform=[r for r in _read(data_dir, "platform_conversions.csv") if r["date"] <= day],
    )
