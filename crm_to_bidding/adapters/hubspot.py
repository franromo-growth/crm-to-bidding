"""Convert a HubSpot export of contacts and deals into the contract files.

    python -m crm_to_bidding.adapters.hubspot contacts.csv deals.csv --out my_data

It writes `leads.csv`, `funnel_events.csv` and `deals.csv`. The other files of
the contract (campaigns, daily performance, platform conversions) come from the
ad platforms, not from the CRM.

Plain email addresses are read here and never written: only their SHA-256.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from .. import STAGES, TIER_OF_BAND

MAPPING = Path(__file__).with_name("hubspot.toml")
DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
)


class ExportError(ValueError):
    """The export cannot be converted; the message says what to fix."""


def normalise_email(email: str) -> str:
    """Google's formatting rules, applied before hashing."""
    email = "".join(email.split()).lower()
    user, _, domain = email.partition("@")
    if domain in ("gmail.com", "googlemail.com"):
        user = user.split("+")[0].replace(".", "")
    return f"{user}@{domain}"


def hash_email(email: str) -> str:
    return hashlib.sha256(normalise_email(email).encode("utf-8")).hexdigest()


def parse_date(text: str) -> datetime | None:
    """HubSpot does not document the date format of its exports, so try several."""
    text = text.strip()
    if not text:
        return None
    if text.isdigit() and len(text) >= 12:  # milliseconds since 1970, from the API
        return datetime.fromtimestamp(int(text) / 1000, UTC).replace(tzinfo=None)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        pass
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise ExportError(f"Cannot read the date {text!r}")


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(path: Path, needed: dict[str, str], what: str) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [
            f"{column!r} ({field})"
            for field, column in needed.items()
            if column not in (reader.fieldnames or [])
        ]
        if missing:
            raise ExportError(
                f"{path.name}: the {what} export has no column "
                + ", ".join(missing)
                + ". Add it to the export or edit hubspot.toml."
            )
        return list(reader)


def convert(contacts_path: Path, deals_path: Path, out_dir: Path, mapping: dict | None = None):
    mapping = mapping or tomllib.loads(MAPPING.read_text("utf-8"))
    c, d = mapping["contacts"], mapping["deals"]
    needed = {k: v for k, v in c.items() if isinstance(v, str)} | {
        f"stage {k}": v for k, v in c["stages"].items()
    }
    contacts = _read(contacts_path, needed, "contacts")
    deals = _read(deals_path, {k: v for k, v in d.items() if isinstance(v, str)}, "deals")
    free = set(mapping["email"]["free_domains"])
    skipped = {
        "no email": 0,
        "country not in [markets]": 0,
        "company size outside the bands": 0,
        "no campaign": 0,
        "duplicate email": 0,
    }
    filled = 0
    leads, events, seen = [], [], set()
    lead_info = {}
    for row in contacts:
        email = row[c["email"]].strip()
        if "@" not in email:
            skipped["no email"] += 1
            continue
        market = mapping["markets"].get(row[c["country"]].strip())
        if market is None:
            skipped["country not in [markets]"] += 1
            continue
        try:
            employees = int(float(row[c["employees"]]))
        except ValueError:
            employees = -1
        band = next(
            (b["label"] for b in mapping["size_bands"] if b["min"] <= employees <= b["max"]), None
        )
        if band is None:
            skipped["company size outside the bands"] += 1
            continue
        campaign = row[c["campaign"]].strip()
        if not campaign:
            skipped["no campaign"] += 1
            continue
        hashed = hash_email(email)
        if hashed in seen:
            skipped["duplicate email"] += 1
            continue
        seen.add(hashed)
        click_type, click_id = "", ""
        for kind, column in c["click_ids"].items():
            if row.get(column, "").strip():
                click_type, click_id = kind, row[column].strip()
                break
        lead_id = row[c["id"]].strip()
        created = parse_date(row[c["created"]])
        leads.append(
            [
                lead_id,
                _stamp(created),
                market,
                campaign,
                click_type,
                click_id,
                hashed,
                "free" if normalise_email(email).split("@")[1] in free else "business",
                employees,
                band,
            ]
        )
        # The contract wants every stage up to the deepest one reached. A stage
        # HubSpot skipped takes the date of the next one.
        dates = {"lead": created}
        for stage, column in c["stages"].items():
            dates[stage] = parse_date(row[column])
        later = None
        for stage in reversed(STAGES):
            if dates.get(stage) is None and later is not None:
                dates[stage] = later
                filled += 1
            later = dates.get(stage) or later
        for stage in STAGES:
            if dates.get(stage) is not None:
                events.append([lead_id, stage, _stamp(max(dates[stage], created))])
        lead_info[lead_id] = (market, band)

    deal_rows, used = [], set()
    deal_skips = {"contact not among the converted leads": 0, "second deal of the same contact": 0}
    for row in sorted(deals, key=lambda r: parse_date(r[d["created"]])):
        contact_ids = [x.strip() for x in row[d["contact"]].replace(";", ",").split(",")]
        lead_id = next((x for x in contact_ids if x in lead_info), None)
        if lead_id is None:
            deal_skips["contact not among the converted leads"] += 1
            continue
        if lead_id in used:
            deal_skips["second deal of the same contact"] += 1
            continue
        used.add(lead_id)
        stage = row[d["stage"]].strip()
        status = (
            "won" if stage in d["won_stages"] else "lost" if stage in d["lost_stages"] else "open"
        )
        closed = parse_date(row[d["closed"]]) if status != "open" else None
        market, band = lead_info[lead_id]
        deal_rows.append(
            [
                row[d["id"]].strip(),
                lead_id,
                market,
                _stamp(parse_date(row[d["created"]])),
                status,
                TIER_OF_BAND.get(band, band),
                round(float(row[d["amount"]] or 0)),
                _stamp(closed) if closed else "",
            ]
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, header, rows in (
        (
            "leads.csv",
            "lead_id created_at market campaign_id click_id_type click_id email_sha256 "
            "email_type employees company_size_band",
            leads,
        ),
        ("funnel_events.csv", "lead_id stage occurred_at", events),
        (
            "deals.csv",
            "deal_id lead_id market created_at status acv_tier acv_eur closed_at",
            deal_rows,
        ),
    ):
        with (out_dir / name).open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(header.split())
            writer.writerows(rows)
    return dict(
        leads=len(leads),
        deals=len(deal_rows),
        skipped_contacts=skipped,
        skipped_deals=deal_skips,
        stages_filled_in=filled,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crm_to_bidding.adapters.hubspot")
    parser.add_argument("contacts", type=Path)
    parser.add_argument("deals", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, default=MAPPING)
    args = parser.parse_args(argv)
    try:
        summary = convert(
            args.contacts, args.deals, args.out, tomllib.loads(args.mapping.read_text("utf-8"))
        )
    except ExportError as error:
        print(error)
        return 1
    print(f"{summary['leads']} leads and {summary['deals']} deals written to {args.out}")
    for group in ("skipped_contacts", "skipped_deals"):
        for reason, n in summary[group].items():
            if n:
                print(f"  left out, {reason}: {n}")
    if summary["stages_filled_in"]:
        print(
            f"  stages HubSpot skipped, given the date of the next one: "
            f"{summary['stages_filled_in']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
