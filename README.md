# crm-to-bidding

Turn the revenue in a CRM into conversion values an ad platform can bid on,
and check, in euros, what broken tracking keeps from it. For B2B teams whose
sales close weeks after the click.

## The problem

A B2B company closes a sale one or two months after the first click. A bidding
system needs a signal within days. Told only "this was a lead", it pays the
same for a 30-person company on a free email address as for a 400-person
company that will sign a contract seven and a half times larger. Sending it the later
funnel stages with a value fixes that, on three conditions: the values are
right for small markets too, the platform has enough volume to learn from the
stage chosen, and the conversions arrive. None of the three raises an error
when it fails.

## Result

The repo ships with the data of a fictional company, Tallybrook, in which
three tracking problems were planted on purpose. This is what the committed report
finds, next to the planted truth ([full report](reports/report.md)):

| Planted problem | Truth | Found |
|---|---|---|
| Italy loses click IDs | From 2025-11-03, 166 of 554 leads (30%) | From the week of 2025-11-03, 166 of 554 leads (30%), alarm after 2 weeks |
| The Netherlands is tiny | 9 won deals; an opportunity is truly worth €2,042 | €2,021 (€1,595 to €2,456). Without blending it would be €2,057 |
| Meta counts views | Reports 1.30 leads per CRM lead, 712 of them seen and not clicked | Flagged at 1.30. The 712 seen and not clicked are read from the platform's own column, not detected |

Controls: no alarm in the five markets without a fault, no flag on the three
platforms that report honestly.

![Share of leads that arrive with a click ID](reports/click_id_capture.svg)

What a lead is worth in Germany, by what the form already knows:

| Company size | Business email | Free email |
|---|---|---|
| 20-49 employees | €90 | €35 |
| 50-199 employees | €158 | €62 |
| 200-500 employees | €358 | €140 |

What follows from it:

- **As the account is built, most campaigns learn from too little to bid to
  a value target.** Each campaign runs its own bid strategy, and only 3 of
  18 Google campaigns bring comfortably more than the working minimum of 15
  conversions a month.
  The rest can still maximise conversion value with no target. Pooled
  across the six markets, generic search can bid on qualified leads with
  room to spare, and Performance Max reaches them only at the minimum. The
  report counts both and says what each grouping costs.
- **A stage is chosen with room, not at the minimum.** A stage needs half as much again as the working minimum, so that one slow month does not push it under. Stages that only reach the minimum are shown and not chosen.
- **Italy's bidding lost conversions, not only its reporting.** €13,476 of qualified-lead value
  could not be sent back, and with every conversion tracked it would just
  reach the minimum for qualified leads (15.7 a month against 15).
- **Meta's leads close at half of what their profile predicts**, on 16 won
  deals. Meta's cost-per-lead target, measured on the leads the CRM records, should start at about half of what these values alone imply.
- **Meta cannot leave its learning phase at this volume.** It needs about 50
  results per ad set a week; the whole account brings 22 leads. Fewer ad
  sets still help, and Meta is judged on the CRM's cost per qualified lead.

What it gets wrong is in the report too. Checked cell by cell against the
truth, business-email values hold (71 of 72 inside their range) and
free-email values come out 46% too high on average: only 11 free-email
leads have ever become customers. A planted difference between channels goes unseen for
lack of deals, and the 80% ranges are wider than they need to be.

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
python -m unittest discover -s tests                 # 99 tests, about 25 seconds
```

## How it works

```mermaid
flowchart LR
    crm[CRM export or warehouse query] --> adapter[Adapter]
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

The calculation reads only the files of the contract. An adapter is the one piece that changes with the source, a CRM export or a query on the data warehouse; one for HubSpot exports is included.

## Input data

Seven CSV files are read, described column by column in
[docs/data_contract.md](docs/data_contract.md). The contract lists six more, optional, that this tool does not need. Three rows of `leads.csv`:

```
lead_id,created_at,market,campaign_id,ad_id,click_id_type,click_id,email_sha256,email_type,employees,company_size_band
L000001,2025-01-01T08:30:01Z,DE,de_google_pmax,,gclid,Cj0KCQcMJEzO...,b50313bf33e1...,free,196,50-199
L000002,2025-01-01T09:43:45Z,ES,es_meta,es_meta_ad01,fbclid,IwARVRM2Gshf...,3f6c068260b2...,business,274,200-500
```

The data is synthetic: 7,925 leads and 168 won deals over eighteen months,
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

Each choice, with what was left out, is in
[docs/decisions.md](docs/decisions.md). How the values reach each platform,
including the value of the lead itself and the steps to switch the
conversion a campaign bids on, is in [docs/platforms.md](docs/platforms.md).

| Decision | Instead of |
|---|---|
| A value per stage and segment | A score per lead |
| Recent records count as undecided | Counting them as lost |
| Small markets blended with the average | Trusting nine deals |
| The channel does not change the value of a lead | A value per channel, which last click would bend |
| One stage per bid strategy, with each platform's volume rule | Sending every stage as a target |
| A value changes only when the change is clear | Refreshing the bidder's target every run |

## Limits

- **It sends nothing.** The Google file is built and checked locally with
  `validateOnly` set. Meta, Microsoft Ads and LinkedIn get a guide, not a file.
- **The lead's own value is not in the file.** The tag counts the lead, so
  its value has to be set on the site. The guide compares three ways.
- **No consent column.** Every event is marked as consented. A real
  pipeline must carry each lead's choice.
- **Synthetic data is cleaner than a CRM.** Duplicates, stages reopened or
  skipped, and leads re-attributed later are not modelled.
- **Three segments, multiplied.** Market, size and email type each scale the
  base rate. A market where large companies behave differently is not seen.
- **Last click.** The campaign of a lead is what the CRM recorded. No
  incrementality is measured; the Meta figure says what the CRM cannot
  confirm, not what Meta's ads caused.
- **The volume rule is a working minimum.** Google lets a conversion action
  with 15 conversions in 30 days use Target ROAS anywhere in the account,
  and maximising conversion value has no minimum. The report asks 15 of each
  bid strategy, because a strategy learns from its own campaigns, and even
  that is a minimum, not stability. The report counts per campaign and for
  two ways of pooling markets, and leaves the choice to whoever runs the
  account.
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
tests/              99 tests, most of them against the planted answers
```

## How it was built

This repo is also an example of how I work with AI. I wrote the brief,
decided the method and what to plant in the data, and directed Claude Code
through the build. When reviews found a flaw, I decided what to change and
what to leave, and the reasons are in [docs/decisions.md](docs/decisions.md). Most of the code is
Claude's. The method and the decisions are mine.

## Related

Same company, same data: [growth-budget-planner](https://github.com/franromo-growth/growth-budget-planner)
decides where the next euro goes, and [paid-media-skills](https://github.com/franromo-growth/paid-media-skills)
runs the weekly reviews as read-only agents. The rules behind all three are
in [growth-operating-manual](https://github.com/franromo-growth/growth-operating-manual).

## Licence

MIT.
