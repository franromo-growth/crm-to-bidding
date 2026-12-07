# crm-to-bidding

Turn the revenue in a CRM into conversion values an ad platform can bid on,
and check, in euros, what broken tracking keeps from it. For B2B teams whose
sales close weeks after the click.

## The problem

A B2B company closes a sale one or two months after the first click. A bidding
system needs a signal within days. Told only "this was a lead", it pays the
same for a 30-person company on a free email address as for a 400-person
company that will sign a contract eight times larger. Sending it the later
funnel stages with a value fixes that, on three conditions: the values are
right for small markets too, the platform has enough volume to learn from the
stage chosen, and the conversions actually arrive. Each of the three fails
quietly.

## Result

The repo ships with the data of a fictional company, Tallybrook, in which
three tracking problems were planted on purpose. This is what the committed report
finds, next to the planted truth ([full report](reports/report.md)):

| Planted problem | Truth | Found |
|---|---|---|
| Italy loses click IDs | From 2025-11-03, 166 of 554 leads (30 %) | From the week of 2025-11-03, 166 of 554 leads (30 %), alarm after 2 weeks |
| The Netherlands is tiny | 9 won deals; an opportunity is truly worth 2,042 € | 2,030 € (1,614 € to 2,471 €). Without blending it would be 2,047 € |
| Meta counts views | Reports 1.30 leads per CRM lead, 712 of them seen and not clicked | Flagged at 1.30; 712 seen and not clicked |

Controls: no alarm in the five markets without a fault, no flag on the three
platforms that report honestly.

![Share of leads that arrive with a click ID](reports/click_id_capture.svg)

What a lead is worth in Germany, by what the form already knows:

| Company size | Business email | Free email |
|---|---|---|
| 20-49 employees | 90 € | 37 € |
| 50-199 employees | 159 € | 65 € |
| 200-500 employees | 355 € | 146 € |

What follows from it:

- **Italy's bidder is missing a third of its signal.** 12,266 € of
  qualified-lead value from Italy never reached the bidder. That is
  conversion value, not revenue: the leads exist and may still close. With
  every conversion tracked Italy would just reach the volume to bid on
  qualified leads in Google Ads (15.7 a month against the 15 needed).
- **Meta's leads close at half of what their profile predicts.** A
  cost-per-lead target for Meta set from these values should be about half
  of them.
- **The stage to bid on depends on how campaigns are grouped.** Counted per
  market, Germany and France can bid on qualified leads. Counted campaign by
  campaign, none can, and most small-market campaigns do not reach the
  minimum even on leads. The report shows both.

What it gets wrong is in the report too. Checked cell by cell against the
truth, business-email values hold (71 of 72 inside their range) and
free-email values come out 56 % too high on average: only 12 free-email
leads have ever won. The gap between the two is real and wider than the
table above shows. A planted difference between channels goes unseen for
lack of deals, and the 80 % ranges are wider than they need to be.

## Run it

Python 3.11 or later. Nothing to install.

```
git clone https://github.com/franromo-growth/crm-to-bidding
cd crm-to-bidding
python -m crm_to_bidding
```

About four seconds. It writes to `reports/`:

- `report.md`, the report above, with two charts
- `values.csv`, one value per stage, market, company size and email type
- `google_upload_requests.json`, the requests for Google's Data Manager API

Other options:

```
python -m crm_to_bidding --as-of 2026-03-31          # as if run on that day
python -m crm_to_bidding --sent old/values.csv       # compare with the values in the platform
python -m crm_to_bidding --data my_data --out my_reports
python -m unittest discover -s tests                 # 92 tests, about 25 seconds
```

## How it works

```mermaid
flowchart LR
    crm[CRM export] --> adapter[Adapter]
    adapter --> contract[Data contract: CSV files]
    ads[Ad platform exports] --> contract
    contract --> values[Value per stage and segment]
    contract --> tracking[Tracking check]
    values --> stage[Stage to optimise towards, per platform]
    tracking --> euros[Gaps in euros]
    values --> upload[Upload file for Google]
    stage --> report[Report]
    euros --> report
    upload --> report
```

1. The data is checked against the contract. A broken file stops the run with
   the line and the reason.
2. Each funnel step gets a rate, counting recent records as undecided, and
   blending small markets with the average.
3. A value is the chance of becoming a customer times the contract, with a
   range. It changes with market, company size and email type.
4. For each platform, the deepest stage that it can learn from is chosen,
   counting only conversions that carry its click ID.
5. A running alarm watches each market's share of leads with a click ID, and
   the platform's lead count is compared with the CRM.
6. A value in the platform is replaced only when the change is clear, and the
   upload file carries what that rule decided.

The calculation reads only the files of the contract. An adapter is the one
piece that changes with the CRM; one for HubSpot exports is included.

## Input data

Seven CSV files are read, described column by column in
[docs/data_contract.md](docs/data_contract.md). The contract lists two more,
optional, that this tool does not need. Three rows of `leads.csv`:

```
lead_id,created_at,market,campaign_id,ad_id,click_id_type,click_id,email_sha256,email_type,employees,company_size_band
L000001,2025-01-01T08:30:01Z,DE,de_google_pmax,,gclid,Cj0KCQcMJEzO...,b50313bf33e1...,free,196,50-199
L000002,2025-01-01T09:43:45Z,ES,es_meta,es_meta_ad01,fbclid,IwARVRM2Gshf...,3f6c068260b2...,business,274,200-500
```

The data is synthetic: 7,925 leads and 169 won deals over eighteen months,
six markets and four platforms, written by a seeded script.
[docs/tallybrook.md](docs/tallybrook.md) describes the company and the planted
problems. No email address is stored anywhere, only its SHA-256.

With your own data:

```
python -m crm_to_bidding.adapters.hubspot contacts.csv deals.csv --out my_data
```

HubSpot exports use column labels that depend on the account's language, so
the mapping is a file to edit: `crm_to_bidding/adapters/hubspot.toml`. The
market codes and size bands in `docs/data_contract.toml` are Tallybrook's;
change them to yours.

## Method and decisions

Each choice, with what was left out, is in [docs/decisions.md](docs/decisions.md).

- A value per stage and segment, not a score per lead: explainable, and it
  fits the number of deals a company this size has
  ([1](docs/decisions.md#1-a-value-per-stage-not-a-score-per-lead)).
- Recent records count as undecided, and lost deals only for as long as their
  group has been watched
  ([3](docs/decisions.md#3-recent-records-count-as-undecided)).
- Small markets are blended with the average; company size and email type
  only lightly, after a stronger blend overvalued large companies
  ([4](docs/decisions.md#4-small-groups-are-blended-with-the-average)).
- The channel does not change the value of a lead. The report checks each
  channel against its values instead
  ([6](docs/decisions.md#6-the-channel-does-not-change-the-value-of-a-lead)).
- One stage per platform, each with its own volume rule, read from the
  platform's documentation
  ([7](docs/decisions.md#7-one-stage-to-optimise-towards-per-platform),
  [docs/platforms.md](docs/platforms.md)).

## Limits

- **It sends nothing.** The Google file is built and checked locally with
  `validateOnly` set. Meta, Microsoft Ads and LinkedIn get a guide, not a file.
- **Synthetic data is cleaner than a CRM.** Duplicates, stages reopened or
  skipped, and leads re-attributed later are not modelled.
- **Three segments, multiplied.** Market, size and email type each scale the
  base rate. A market where large companies behave differently is not seen.
- **Last click.** The campaign of a lead is what the CRM recorded. No
  incrementality is measured; the Meta figure says what the CRM cannot
  confirm, not what Meta's ads caused.
- **The volume rule is a minimum.** 15 conversions in 30 days makes a
  campaign eligible, not stable. The report counts per market and per
  campaign, and leaves the grouping to whoever runs the account.
- **Annual contract value, no churn.** Good for telling leads apart. An
  absolute return target also needs margin and retention.
- **Platform rules change.** The volume rules were read in December 2026 and
  live in `config.toml`.
- **It needs history.** Below roughly three months of data there are no closed
  deals to learn from, and the run says so and stops.

## Repo map

```
crm_to_bidding/     the pipeline: rates, values, bid_stage, reconcile, upload, history, report
crm_to_bidding/adapters/   CRM exports to the contract (HubSpot)
config.toml         every threshold, with the reason
data/synthetic/     Tallybrook's data, its generator and the planted answers
docs/               data contract, decisions, platform guide, the company
reports/            the committed output of a run
tests/              92 tests, most of them against the planted answers
```

## Licence

MIT. Part of a set of four repos on the same fictional company; the others
will be linked here as they are published.
