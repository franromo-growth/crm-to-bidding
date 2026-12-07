"""Build the requests for Google's Data Manager API (events:ingest).

Nothing is sent. The requests are written to a file, with validateOnly set,
and checked locally against the rules in Google's documentation:

  https://developers.google.com/data-manager/api/reference/rest/v1/events/ingest
  https://developers.google.com/data-manager/api/devguides/concepts/formatting
  https://developers.google.com/data-manager/api/devguides/limits

The lead stage is not uploaded: the tag on the site already counts it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .data import Dataset
from .values import Values

UPLOAD_STAGES = ("mql", "demo", "opportunity", "won")
ENDPOINT = "POST https://datamanager.googleapis.com/v1/events:ingest"
CLICK_ID_FIELD = {"gclid": "gclid", "gbraid": "gbraid"}
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")
CONSENT_STATUS = ("CONSENT_GRANTED", "CONSENT_DENIED")
SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")


def build(data: Dataset, values: Values, config: dict, to_send: dict | None = None) -> dict:
    """`to_send` maps (stage, market, tier, email type) to the value the change
    rule decided to keep in the platform. Without it, the fresh values are used."""
    to_send = to_send or {}
    settings = config["google_upload"]
    since = data.as_of - timedelta(days=settings["days_to_upload"])
    margin = config["values"]["gross_margin"] if config["values"]["basis"] == "margin" else 1.0
    events = {stage: [] for stage in UPLOAD_STAGES}
    skipped = {
        "click ID older than 90 days": 0,
        "no click ID and older than 63 days": 0,
    }
    summary = {stage: dict(events=0, value=0.0, email_only=0) for stage in UPLOAD_STAGES}

    for lead in data.leads:
        if lead.platform != "google_ads":
            continue
        for stage in UPLOAD_STAGES:
            when = lead.stages.get(stage)
            if when is None or when <= since:
                continue
            # The form is filled in within minutes of the click, so the lead's
            # creation time stands in for the click time.
            age = (when - lead.created).days
            has_click_id = lead.click_id_type in CLICK_ID_FIELD
            if has_click_id and age > settings["click_id_max_age_days"]:
                skipped["click ID older than 90 days"] += 1
                continue
            if not has_click_id and age > settings["email_only_max_age_days"]:
                skipped["no click ID and older than 63 days"] += 1
                continue
            if stage == "won":
                value = lead.deal_acv * margin
            else:
                key = (stage, lead.market, lead.tier, lead.email_type)
                value = to_send.get(key, values.cell(*key)["value"])
            event = {
                "eventTimestamp": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "transactionId": f"{lead.lead_id}-{stage}",
                "eventSource": "WEB",
                "conversionValue": round(value, 2),
                "currency": "EUR",
            }
            if has_click_id:
                event["adIdentifiers"] = {CLICK_ID_FIELD[lead.click_id_type]: lead.click_id}
            if age <= settings["email_only_max_age_days"]:
                event["userData"] = {"userIdentifiers": [{"emailAddress": lead.email_sha256}]}
            events[stage].append(event)
            summary[stage]["events"] += 1
            summary[stage]["value"] += value
            summary[stage]["email_only"] += not has_click_id

    requests = []
    size = settings["max_events_per_request"]
    for stage in UPLOAD_STAGES:
        ordered = sorted(events[stage], key=lambda e: (e["eventTimestamp"], e["transactionId"]))
        for start in range(0, len(ordered), size):
            requests.append(
                {
                    "destinations": [
                        {
                            "operatingAccount": {
                                "accountType": "GOOGLE_ADS",
                                "accountId": settings["operating_account_id"],
                            },
                            "loginAccount": {
                                "accountType": "GOOGLE_ADS",
                                "accountId": settings["login_account_id"],
                            },
                            "productDestinationId": settings["conversion_actions"][stage],
                        }
                    ],
                    "encoding": "HEX",
                    "consent": {
                        "adUserData": settings["consent"],
                        "adPersonalization": settings["consent"],
                    },
                    "events": ordered[start : start + size],
                    "validateOnly": True,
                }
            )
    return dict(endpoint=ENDPOINT, requests=requests, summary=summary, skipped=skipped)


def validate_request(request: dict, max_events: int = 2000) -> list[str]:
    """Local check of one request against the documented rules."""
    errors = []
    destinations = request.get("destinations") or []
    if not 1 <= len(destinations) <= 10:
        errors.append("destinations: between 1 and 10 are required")
    for d in destinations:
        account = d.get("operatingAccount", {})
        if account.get("accountType") != "GOOGLE_ADS":
            errors.append("operatingAccount.accountType must be GOOGLE_ADS")
        if not re.fullmatch(r"\d{10}", str(account.get("accountId", ""))):
            errors.append("operatingAccount.accountId must be 10 digits without hyphens")
        if not d.get("productDestinationId"):
            errors.append("productDestinationId (the conversion action) is required")
    consent = request.get("consent", {})
    for field in ("adUserData", "adPersonalization"):
        if consent.get(field) not in CONSENT_STATUS:
            errors.append(f"consent.{field} must be one of {', '.join(CONSENT_STATUS)}")
    events = request.get("events") or []
    if not events:
        errors.append("events: at least one is required")
    if len(events) > max_events:
        errors.append(f"events: {len(events)} exceeds the limit of {max_events} per request")
    has_user_data = any("userData" in e for e in events)
    if has_user_data and request.get("encoding") not in ("HEX", "BASE64"):
        errors.append("encoding must be HEX or BASE64 when userData is sent")
    seen = set()
    for i, event in enumerate(events):
        where = f"events[{i}]"
        stamp = event.get("eventTimestamp", "")
        if not TIMESTAMP.fullmatch(stamp):
            errors.append(f"{where}: eventTimestamp must be RFC 3339")
        else:
            try:
                datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                errors.append(f"{where}: eventTimestamp is not a real date")
        identifiers = event.get("adIdentifiers", {})
        emails = event.get("userData", {}).get("userIdentifiers", [])
        if not identifiers and not emails:
            errors.append(f"{where}: needs a click ID or user data")
        if "gclid" in identifiers and "gbraid" in identifiers:
            errors.append(f"{where}: send gclid or gbraid, not both")
        if len(emails) > 10:
            errors.append(f"{where}: at most 10 user identifiers")
        for identifier in emails:
            if not SHA256_HEX.fullmatch(identifier.get("emailAddress", "")):
                errors.append(f"{where}: emailAddress must be a SHA-256 hash in hex")
        if "conversionValue" in event:
            if event["conversionValue"] < 0:
                errors.append(f"{where}: conversionValue cannot be negative")
            if not re.fullmatch(r"[A-Z]{3}", event.get("currency", "")):
                errors.append(f"{where}: currency must be a 3-letter ISO 4217 code")
        transaction = event.get("transactionId")
        if not transaction:
            errors.append(f"{where}: transactionId is needed to deduplicate and adjust")
        elif transaction in seen:
            errors.append(f"{where}: transactionId {transaction} is repeated in the request")
        seen.add(transaction)
    return errors
