#!/usr/bin/env python3
"""Synthetic data generator for Tallybrook, a fictional B2B SaaS company.

Tallybrook sells expense and invoice software to companies with 20 to 500
employees in six European markets. Nothing here comes from a real company.

The generator is deterministic: the same seed always writes byte-identical
files. It uses only the Python standard library.

Usage:
    python data/synthetic/generate.py                # writes next to this file
    python data/synthetic/generate.py --out some/dir --seed 20250101

Three known problems are planted on purpose, so that anything built on top of
this data can be checked against a known truth (see ground_truth.json):

1. Italy: from 2025-11-03 the lead form loses exactly 30 % of click IDs.
   The hashed email still arrives.
2. Netherlands: exactly 9 closed-won deals in the whole period.
3. Meta: reported lead conversions include view-through conversions that the
   CRM never attributes to Meta.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_SEED = 20250101
START = date(2025, 1, 1)
END = date(2026, 6, 30)
END_TS = datetime(2026, 6, 30, 23, 59, 59)

# Target number of leads over the whole period (realised count varies slightly).
TARGET_LEADS = 8000

# market: (language, share of leads, cost multiplier, demo-step modifier)
MARKETS = {
    "DE": ("de", 0.30, 1.25, 1.00),
    "FR": ("fr", 0.25, 1.10, 1.00),
    "ES": ("es", 0.15, 0.80, 1.05),
    "IT": ("it", 0.15, 0.80, 0.95),
    "BE": ("nl-fr", 0.10, 1.00, 1.00),
    "NL": ("nl", 0.05, 1.15, 1.00),
}

# channel: platform, campaign type, share of a market's leads, cost per lead,
# cost per click, click-through rate, response-curve elasticity, click-id type,
# funnel modifiers (mql, demo, opportunity, won)
CHANNELS = {
    "google_search_brand": dict(
        platform="google_ads",
        type="search_brand",
        share=0.14,
        cpl=45,
        cpc=1.2,
        ctr=0.18,
        elasticity=0.35,
        click_id="gclid",
        funnel=(1.35, 1.15, 1.05, 1.15),
    ),
    "google_search_generic": dict(
        platform="google_ads",
        type="search_generic",
        share=0.30,
        cpl=150,
        cpc=4.5,
        ctr=0.045,
        elasticity=0.65,
        click_id="gclid",
        funnel=(1.05, 1.05, 1.00, 1.00),
    ),
    "google_pmax": dict(
        platform="google_ads",
        type="performance_max",
        share=0.20,
        cpl=120,
        cpc=2.2,
        ctr=0.012,
        elasticity=0.70,
        click_id="gclid",
        funnel=(0.85, 0.95, 1.00, 0.95),
    ),
    "meta": dict(
        platform="meta_ads",
        type="lead_gen_website",
        share=0.22,
        cpl=95,
        cpc=1.6,
        ctr=0.009,
        elasticity=0.75,
        click_id="fbclid",
        funnel=(0.70, 0.85, 0.95, 0.90),
    ),
    "linkedin": dict(
        platform="linkedin_ads",
        type="sponsored_content",
        share=0.14,
        cpl=280,
        cpc=7.5,
        ctr=0.005,
        elasticity=0.80,
        click_id="li_fat_id",
        funnel=(1.10, 1.00, 1.00, 1.05),
    ),
    "microsoft_search": dict(
        platform="microsoft_ads",
        type="search_generic",
        share=0.08,
        cpl=130,
        cpc=3.2,
        ctr=0.04,
        elasticity=0.60,
        click_id="msclkid",
        funnel=(1.00, 1.00, 1.00, 1.00),
    ),
}
MICROSOFT_MARKETS = {"DE"}

STAGES = ("lead", "mql", "demo", "opportunity", "won")
# Base conversion rate into each stage after "lead".
BASE_RATES = {"mql": 0.40, "demo": 0.35, "opportunity": 0.60, "won": 0.25}

# tier: employees band, annual contract value, share of leads, won-step modifier,
# days from lead to won (min, max)
TIERS = {
    "small": dict(band=(20, 49), acv=2400, lead_share=0.255, won_mod=1.15, cycle=(30, 55)),
    "mid": dict(band=(50, 199), acv=6000, lead_share=0.440, won_mod=1.00, cycle=(35, 65)),
    "large": dict(band=(200, 500), acv=18000, lead_share=0.305, won_mod=0.80, cycle=(45, 75)),
}

# Email type declared in the form: share of free-mail addresses by channel, and
# how each type changes the funnel (mql, demo, opportunity, won).
FREE_EMAIL_SHARE = {
    "google_search_brand": 0.08,
    "google_search_generic": 0.12,
    "google_pmax": 0.18,
    "meta": 0.32,
    "linkedin": 0.06,
    "microsoft_search": 0.12,
}
EMAIL_FUNNEL = {
    "business": (1.10, 1.00, 1.00, 1.04),
    "free": (0.50, 1.00, 1.00, 0.80),
}
FREE_EMAIL_DOMAINS = {
    "DE": ("gmail.com", "gmx.de", "web.de"),
    "FR": ("gmail.com", "orange.fr", "outlook.fr"),
    "ES": ("gmail.com", "hotmail.com", "outlook.es"),
    "IT": ("gmail.com", "libero.it", "hotmail.it"),
    "BE": ("gmail.com", "telenet.be", "outlook.be"),
    "NL": ("gmail.com", "ziggo.nl", "outlook.com"),
}

# Planted problems.
ITALY_FAULT_START = date(2025, 11, 3)
ITALY_CLICK_ID_LOSS = 0.30
BASELINE_CLICK_ID_LOSS = 0.03
NL_WON_DEALS = 9
META_VIEW_THROUGH_RATIO = 0.35

# Share of leads the platform tag sees at form submit (consent, blockers).
TAG_OBSERVATION_RATE = 0.95
# Share of hashed emails a platform could match (enhanced conversions for leads).
EMAIL_MATCH_PERCENT = 55

SPEND_WEEKDAY = (1.15, 1.15, 1.15, 1.15, 1.15, 0.625, 0.625)
LEAD_WEEKDAY = (1.25, 1.25, 1.25, 1.25, 1.25, 0.375, 0.375)
ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def rng_for(seed: int, name: str) -> random.Random:
    """Independent, reproducible random stream per component."""
    return random.Random(f"{seed}:{name}")


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def noise(rng: random.Random, sigma: float) -> float:
    """Log-normal multiplier with mean 1."""
    return rng.lognormvariate(-sigma * sigma / 2, sigma)


def days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_email(email: str) -> str:
    """Google's formatting rules for an email address before hashing."""
    email = "".join(email.split()).lower()
    local, _, domain = email.partition("@")
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+")[0].replace(".", "")
    return f"{local}@{domain}"


def hash_email(email: str) -> str:
    return hashlib.sha256(normalise_email(email).encode()).hexdigest()


def email_is_matchable(email_sha256: str) -> bool:
    """Deterministic stand-in for 'the platform knows this email'."""
    return int(email_sha256[:8], 16) % 100 < EMAIL_MATCH_PERCENT


def make_click_id(rng: random.Random, kind: str) -> str:
    if kind == "gclid":
        return "Cj0KCQ" + "".join(rng.choices(ALNUM, k=58))
    if kind == "gbraid":
        return "0AAAAA" + "".join(rng.choices(ALNUM, k=40))
    if kind == "fbclid":
        return "IwAR" + "".join(rng.choices(ALNUM, k=57))
    if kind == "msclkid":
        return "".join(rng.choices("0123456789abcdef", k=32))
    if kind == "li_fat_id":
        h = "".join(rng.choices("0123456789abcdef", k=32))
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
    raise ValueError(kind)


def stage_rates(market: str, channel: str, tier: str, email_type: str) -> dict:
    """Probability of reaching each stage from the previous one."""
    mods = CHANNELS[channel]["funnel"]
    email = EMAIL_FUNNEL[email_type]
    rates = {
        "mql": BASE_RATES["mql"] * mods[0] * email[0],
        "demo": BASE_RATES["demo"] * mods[1] * email[1] * MARKETS[market][3],
        "opportunity": BASE_RATES["opportunity"] * mods[2] * email[2],
        "won": BASE_RATES["won"] * mods[3] * email[3] * TIERS[tier]["won_mod"],
    }
    return {k: min(v, 0.95) for k, v in rates.items()}


def build_campaigns() -> list[dict]:
    campaigns = []
    for market in MARKETS:
        channels = [c for c in CHANNELS if c != "microsoft_search" or market in MICROSOFT_MARKETS]
        total_share = sum(CHANNELS[c]["share"] for c in channels)
        for channel in channels:
            spec = CHANNELS[channel]
            mult = MARKETS[market][2]
            daily_leads = (
                TARGET_LEADS
                / ((END - START).days + 1)
                * MARKETS[market][1]
                * spec["share"]
                / total_share
            )
            daily_spend = daily_leads * spec["cpl"] * mult
            campaigns.append(
                dict(
                    campaign_id=f"{market.lower()}_{channel}",
                    campaign_name=f"{market} | {channel.replace('_', ' ').title()}",
                    market=market,
                    channel=channel,
                    platform=spec["platform"],
                    campaign_type=spec["type"],
                    ref_daily_spend=daily_spend,
                    ref_daily_leads=daily_leads,
                    curve_b=spec["elasticity"],
                    curve_a=daily_leads / daily_spend ** spec["elasticity"],
                )
            )
    return campaigns


def simulate_performance(seed: int, campaign: dict):
    """Daily spend, clicks, impressions and lead counts for one campaign.

    Response curve (the truth a budget model should recover): within a week,
    expected leads per day = a * (mean daily spend that week) ** b.
    """
    rng = rng_for(seed, f"performance:{campaign['campaign_id']}")
    spec = CHANNELS[campaign["channel"]]
    mult = MARKETS[campaign["market"]][2]
    quarter_mult, week_mult, cost = {}, {}, {}
    for d in days(START, END):
        quarter = (d.year, (d.month - 1) // 3)
        week = d - timedelta(days=d.weekday())
        if quarter not in quarter_mult:
            quarter_mult[quarter] = rng.uniform(0.65, 1.40)
        if week not in week_mult:
            week_mult[week] = noise(rng, 0.15)
        cost[d] = round(
            campaign["ref_daily_spend"]
            * quarter_mult[quarter]
            * week_mult[week]
            * SPEND_WEEKDAY[d.weekday()]
            * noise(rng, 0.06),
            2,
        )
    by_week = defaultdict(list)
    for d in cost:
        by_week[d - timedelta(days=d.weekday())].append(d)
    rows = []
    for week in sorted(by_week):
        mean_spend = sum(cost[d] for d in by_week[week]) / len(by_week[week])
        rate = campaign["curve_a"] * mean_spend ** campaign["curve_b"]
        for d in by_week[week]:
            expected = rate * LEAD_WEEKDAY[d.weekday()]
            leads = poisson(rng, expected)
            clicks = max(leads, round(cost[d] / (spec["cpc"] * mult * noise(rng, 0.08))))
            impressions = max(clicks, round(clicks / (spec["ctr"] * noise(rng, 0.10))))
            rows.append(
                dict(
                    date=d,
                    cost=cost[d],
                    clicks=clicks,
                    impressions=impressions,
                    leads=leads,
                    expected=expected,
                )
            )
    return rows


def simulate_leads(seed: int, campaigns: list[dict], performance: dict) -> list[dict]:
    """One record per lead, with its full (uncensored) funnel path."""
    leads, serial = [], 0
    tier_names = list(TIERS)
    tier_weights = [TIERS[t]["lead_share"] for t in tier_names]
    for campaign in campaigns:
        rng = rng_for(seed, f"leads:{campaign['campaign_id']}")
        market, channel = campaign["market"], campaign["channel"]
        for row in performance[campaign["campaign_id"]]:
            for _ in range(row["leads"]):
                serial += 1
                created = datetime.combine(row["date"], datetime.min.time()) + timedelta(
                    seconds=int(rng.triangular(7, 21, 11) * 3600)
                )
                tier = rng.choices(tier_names, tier_weights)[0]
                if rng.random() < FREE_EMAIL_SHARE[channel]:
                    email_type = "free"
                    domain = rng.choice(FREE_EMAIL_DOMAINS[market])
                    tag = "+work" if rng.random() < 0.1 else ""
                    email = f"First.Last{serial}{tag}@{domain}"
                else:
                    email_type = "business"
                    email = f"contact{serial}@company{serial}.{market.lower()}.example"
                kind = CHANNELS[channel]["click_id"]
                if kind == "gclid" and rng.random() < 0.08:
                    kind = "gbraid"
                rates = stage_rates(market, channel, tier, email_type)
                reached = ["lead"]
                for stage in STAGES[1:]:
                    if rng.random() >= rates[stage]:
                        break
                    reached.append(stage)
                cycle = rng.uniform(*TIERS[tier]["cycle"])
                offsets = {
                    "mql": cycle * rng.uniform(0.03, 0.10),
                    "demo": cycle * rng.uniform(0.20, 0.35),
                    "opportunity": cycle * rng.uniform(0.45, 0.65),
                    "won": cycle,
                }
                times = {s: created + timedelta(days=offsets[s]) for s in STAGES[1:]}
                times["lead"] = created
                leads.append(
                    dict(
                        created=created,
                        market=market,
                        campaign_id=campaign["campaign_id"],
                        channel=channel,
                        tier=tier,
                        employees=rng.randint(*TIERS[tier]["band"]),
                        email_sha256=hash_email(email),
                        email_type=email_type,
                        click_id_type=kind,
                        click_id=make_click_id(rng, kind),
                        reached=reached,
                        times=times,
                        lost_after=timedelta(days=rng.uniform(15, 50)),
                        tag_observed=rng.random() < TAG_OBSERVATION_RATE,
                        baseline_loss=rng.random() < BASELINE_CLICK_ID_LOSS,
                    )
                )
    leads.sort(key=lambda lead: (lead["created"], lead["campaign_id"], lead["email_sha256"]))
    for i, lead in enumerate(leads, 1):
        lead["lead_id"] = f"L{i:06d}"
    return leads


def is_won(lead: dict) -> bool:
    return lead["reached"][-1] == "won" and lead["times"]["won"] <= END_TS


def plant_netherlands(seed: int, leads: list[dict]) -> None:
    """Force exactly NL_WON_DEALS closed-won deals in the Netherlands."""
    rng = rng_for(seed, "plant:netherlands")
    nl = [lead for lead in leads if lead["market"] == "NL"]
    won = [lead for lead in nl if is_won(lead)]
    if len(won) > NL_WON_DEALS:
        for lead in rng.sample(won, len(won) - NL_WON_DEALS):
            lead["reached"] = lead["reached"][:-1]
    elif len(won) < NL_WON_DEALS:
        pool = [
            lead
            for lead in nl
            if lead["reached"][-1] == "opportunity" and lead["times"]["won"] <= END_TS
        ]
        need = NL_WON_DEALS - len(won)
        if len(pool) < need:
            raise RuntimeError("Not enough Dutch opportunities to plant 9 wins")
        for lead in rng.sample(pool, need):
            lead["reached"] = lead["reached"] + ["won"]


def plant_italy(seed: int, leads: list[dict]) -> dict:
    """Drop exactly 30 % of click IDs on Italian leads after the fault date."""
    rng = rng_for(seed, "plant:italy")
    affected = [
        lead
        for lead in leads
        if lead["market"] == "IT" and lead["created"].date() >= ITALY_FAULT_START
    ]
    dropped = set(
        id(lead) for lead in rng.sample(affected, round(ITALY_CLICK_ID_LOSS * len(affected)))
    )
    affected_ids = set(id(lead) for lead in affected)
    for lead in leads:
        lost = id(lead) in dropped if id(lead) in affected_ids else lead["baseline_loss"]
        if lost:
            lead["click_id_type"], lead["click_id"] = "", ""
    return dict(leads_after_fault=len(affected), click_ids_lost=len(dropped))


def write_csv(path: Path, header: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def expected_stage_values(campaigns: list[dict], leads: list[dict]) -> dict:
    """Expected revenue per record at each stage, from the model parameters.

    This is the 'true' value a conversion-value model should approximate. For
    every market and stage it gives the value over all records and by segment:
    contract tier, email type, and both together.
    """
    lead_count = defaultdict(int)
    for lead in leads:
        lead_count[lead["campaign_id"]] += 1

    def value(market: str, stage_index: int, tiers: list[str], emails: list[str]) -> float:
        weight_sum, value_sum = 0.0, 0.0
        for c in (c for c in campaigns if c["market"] == market):
            for email in emails:
                share = FREE_EMAIL_SHARE[c["channel"]]
                email_share = share if email == "free" else 1 - share
                for tier in tiers:
                    rates = stage_rates(market, c["channel"], tier, email)
                    weight = lead_count[c["campaign_id"]] * email_share * TIERS[tier]["lead_share"]
                    for s in STAGES[1 : stage_index + 1]:
                        weight *= rates[s]
                    p_win = 1.0
                    for s in STAGES[stage_index + 1 :]:
                        p_win *= rates[s]
                    weight_sum += weight
                    value_sum += weight * p_win * TIERS[tier]["acv"]
        return round(value_sum / weight_sum, 2)

    all_tiers, all_emails = list(TIERS), list(EMAIL_FUNNEL)
    out = {}
    for market in MARKETS:
        out[market] = {}
        for i, stage in enumerate(STAGES[:-1]):
            segments = {"all": value(market, i, all_tiers, all_emails)}
            for tier in all_tiers:
                segments[tier] = value(market, i, [tier], all_emails)
            for email in all_emails:
                segments[email] = value(market, i, all_tiers, [email])
            for tier in all_tiers:
                for email in all_emails:
                    segments[f"{tier}/{email}"] = value(market, i, [tier], [email])
            out[market][stage] = segments
    return out


def generate(out_dir: Path, seed: int = DEFAULT_SEED) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    campaigns = build_campaigns()
    by_id = {c["campaign_id"]: c for c in campaigns}
    performance = {c["campaign_id"]: simulate_performance(seed, c) for c in campaigns}
    leads = simulate_leads(seed, campaigns, performance)
    plant_netherlands(seed, leads)
    italy = plant_italy(seed, leads)

    write_csv(
        out_dir / "markets.csv",
        ["market", "language", "lead_share"],
        [(m, v[0], v[1]) for m, v in MARKETS.items()],
    )
    write_csv(
        out_dir / "campaigns.csv",
        ["campaign_id", "campaign_name", "market", "platform", "channel", "campaign_type"],
        [
            (
                c["campaign_id"],
                c["campaign_name"],
                c["market"],
                c["platform"],
                c["channel"],
                c["campaign_type"],
            )
            for c in campaigns
        ],
    )
    write_csv(
        out_dir / "daily_performance.csv",
        ["date", "campaign_id", "impressions", "clicks", "cost_eur"],
        [
            (
                r["date"].isoformat(),
                c["campaign_id"],
                r["impressions"],
                r["clicks"],
                f"{r['cost']:.2f}",
            )
            for c in campaigns
            for r in performance[c["campaign_id"]]
        ],
    )
    write_csv(
        out_dir / "leads.csv",
        [
            "lead_id",
            "created_at",
            "market",
            "campaign_id",
            "click_id_type",
            "click_id",
            "email_sha256",
            "email_type",
            "employees",
            "company_size_band",
        ],
        [
            (
                lead["lead_id"],
                ts(lead["created"]),
                lead["market"],
                lead["campaign_id"],
                lead["click_id_type"],
                lead["click_id"],
                lead["email_sha256"],
                lead["email_type"],
                lead["employees"],
                "{}-{}".format(*TIERS[lead["tier"]]["band"]),
            )
            for lead in leads
        ],
    )

    # Funnel events and deals, censored at the end of the period.
    events, deals = [], []
    for lead in leads:
        for stage in lead["reached"]:
            if lead["times"][stage] <= END_TS:
                events.append((lead["lead_id"], stage, lead["times"][stage]))
        opened = lead["times"]["opportunity"]
        if "opportunity" in lead["reached"] and opened <= END_TS:
            status, closed = "open", None
            if lead["reached"][-1] == "won":
                if lead["times"]["won"] <= END_TS:
                    status, closed = "won", lead["times"]["won"]
            elif opened + lead["lost_after"] <= END_TS:
                status, closed = "lost", opened + lead["lost_after"]
            deals.append(dict(lead=lead, opened=opened, status=status, closed=closed))
    write_csv(
        out_dir / "funnel_events.csv",
        ["lead_id", "stage", "occurred_at"],
        [(a, b, ts(c)) for a, b, c in events],
    )
    deals.sort(key=lambda d: (d["opened"], d["lead"]["lead_id"]))
    write_csv(
        out_dir / "deals.csv",
        [
            "deal_id",
            "lead_id",
            "market",
            "created_at",
            "status",
            "acv_tier",
            "acv_eur",
            "closed_at",
        ],
        [
            (
                f"D{i:05d}",
                d["lead"]["lead_id"],
                d["lead"]["market"],
                ts(d["opened"]),
                d["status"],
                d["lead"]["tier"],
                TIERS[d["lead"]["tier"]]["acv"],
                ts(d["closed"]) if d["closed"] else "",
            )
            for i, d in enumerate(deals, 1)
        ],
    )

    # What each platform reports. "lead" comes from the tag at form submit;
    # later stages are offline conversions, which need a click ID to be uploaded.
    reported = defaultdict(lambda: [0, 0, 0])  # conversions, view-through, value
    for lead in leads:
        if lead["tag_observed"]:
            reported[(lead["created"].date(), lead["campaign_id"], "lead")][0] += 1
        if lead["click_id"]:
            for stage in lead["reached"][1:]:
                when = lead["times"][stage]
                if when <= END_TS:
                    cell = reported[(when.date(), lead["campaign_id"], stage)]
                    cell[0] += 1
                    if stage == "won":
                        cell[2] += TIERS[lead["tier"]]["acv"]
    view_through_total = 0
    for c in campaigns:
        if c["platform"] != "meta_ads":
            continue
        rng = rng_for(seed, f"view_through:{c['campaign_id']}")
        for r in performance[c["campaign_id"]]:
            extra = poisson(rng, META_VIEW_THROUGH_RATIO * r["expected"])
            if extra:
                cell = reported[(r["date"], c["campaign_id"], "lead")]
                cell[0] += extra
                cell[1] += extra
                view_through_total += extra
    write_csv(
        out_dir / "platform_conversions.csv",
        [
            "date",
            "campaign_id",
            "platform",
            "conversion_action",
            "conversions",
            "of_which_view_through",
            "conversion_value_eur",
        ],
        [
            (d.isoformat(), cid, by_id[cid]["platform"], action, *cell)
            for (d, cid, action), cell in sorted(
                reported.items(), key=lambda kv: (kv[0][0], kv[0][1], STAGES.index(kv[0][2]))
            )
        ],
    )

    # Ground truth.
    stage_counts = {m: dict.fromkeys(STAGES, 0) for m in MARKETS}
    lead_market = {lead["lead_id"]: lead["market"] for lead in leads}
    for lead_id_, stage, _ in events:
        stage_counts[lead_market[lead_id_]][stage] += 1
    won = [d for d in deals if d["status"] == "won"]
    meta_crm_leads = sum(
        1 for lead in leads if by_id[lead["campaign_id"]]["platform"] == "meta_ads"
    )
    meta_reported = sum(
        cell[0]
        for (d, cid, action), cell in reported.items()
        if action == "lead" and by_id[cid]["platform"] == "meta_ads"
    )
    truth = dict(
        company="Tallybrook (fictional)",
        seed=seed,
        period=dict(start=START.isoformat(), end=END.isoformat()),
        currency="EUR",
        timezone="UTC",
        parameters=dict(
            base_stage_rates=BASE_RATES,
            channel_funnel_modifiers={
                k: dict(zip(STAGES[1:], v["funnel"], strict=True)) for k, v in CHANNELS.items()
            },
            market_demo_modifiers={m: v[3] for m, v in MARKETS.items()},
            tiers={
                t: dict(
                    employees=list(s["band"]),
                    acv_eur=s["acv"],
                    lead_share=s["lead_share"],
                    won_modifier=s["won_mod"],
                    days_lead_to_won=list(s["cycle"]),
                )
                for t, s in TIERS.items()
            },
            free_email_share_by_channel=FREE_EMAIL_SHARE,
            email_funnel_modifiers={
                k: dict(zip(STAGES[1:], v, strict=True)) for k, v in EMAIL_FUNNEL.items()
            },
            tag_observation_rate=TAG_OBSERVATION_RATE,
            baseline_click_id_loss=BASELINE_CLICK_ID_LOSS,
        ),
        planted_problems=dict(
            italy_click_id_loss=dict(
                market="IT",
                start=ITALY_FAULT_START.isoformat(),
                rate=ITALY_CLICK_ID_LOSS,
                **italy,
                note="Exact by construction. The hashed email still arrives.",
            ),
            netherlands_low_volume=dict(
                market="NL", won_deals=NL_WON_DEALS, note="Exact by construction."
            ),
            meta_view_through=dict(
                platform="meta_ads",
                expected_ratio_to_crm_leads=META_VIEW_THROUGH_RATIO,
                view_through_leads=view_through_total,
                crm_leads=meta_crm_leads,
                platform_reported_leads=meta_reported,
                reported_to_crm_ratio=round(meta_reported / meta_crm_leads, 4),
            ),
        ),
        email_matching=dict(
            rule="int(email_sha256[:8], 16) % 100 < match_percent",
            match_percent=EMAIL_MATCH_PERCENT,
            note="Stand-in for whether a platform can match the hashed email.",
        ),
        realised=dict(
            leads=len(leads),
            won_deals=len(won),
            won_acv_eur=sum(TIERS[d["lead"]["tier"]]["acv"] for d in won),
            cost_eur=round(sum(r["cost"] for rows in performance.values() for r in rows), 2),
            stage_counts_by_market=stage_counts,
            won_deals_by_tier={t: sum(1 for d in won if d["lead"]["tier"] == t) for t in TIERS},
        ),
        expected_value_per_stage_eur=expected_stage_values(campaigns, leads),
        response_curves=dict(
            formula="expected leads per day in a week = a * (mean daily spend that week) ** b",
            campaigns={
                c["campaign_id"]: dict(
                    a=round(c["curve_a"], 6),
                    b=c["curve_b"],
                    reference_daily_spend_eur=round(c["ref_daily_spend"], 2),
                )
                for c in campaigns
            },
        ),
    )
    with (out_dir / "ground_truth.json").open("w", encoding="utf-8") as f:
        json.dump(truth, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return truth


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    truth = generate(args.out, args.seed)
    r = truth["realised"]
    print(f"Tallybrook data written to {args.out}")
    print(
        f"  leads {r['leads']}, won deals {r['won_deals']}, "
        f"ACV {r['won_acv_eur']} EUR, spend {r['cost_eur']} EUR"
    )


if __name__ == "__main__":
    main()
