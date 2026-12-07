# Tallybrook, the company in the data

Tallybrook does not exist. It is a fictional B2B software company, and every
number in `data/synthetic/` is produced by `data/synthetic/generate.py`. Nothing
comes from a real company, account or person.

The same company and the same generator are used in four repositories, so the
results can be compared across them.

## The company

| | |
|---|---|
| Product | Expense and invoice software, sold by annual contract |
| Customers | Companies with 20 to 500 employees |
| Markets | Germany and France (large), Spain and Italy (mid), Belgium and the Netherlands (small) |
| Contract tiers | 2,400 €, 6,000 € and 18,000 € a year, by company size |
| Funnel | Lead, MQL (marketing qualified lead), demo, opportunity, won |
| Sales cycle | 30 to 75 days from lead to won. Larger contracts take longer |
| Paid channels | Google Search (brand and generic), Performance Max, Meta and LinkedIn in every market. Microsoft Ads in Germany only |
| Period | 1 January 2025 to 30 June 2026 |

With the default seed the data holds 7,874 leads, 171 won deals worth
1,272,000 € in annual contract value, and 1,133,593 € of media spend.

| Market | Leads | Won deals |
|---|---|---|
| Germany | 2,364 | 59 |
| France | 1,886 | 36 |
| Spain | 1,191 | 28 |
| Italy | 1,237 | 20 |
| Belgium | 767 | 19 |
| Netherlands | 429 | 9 |

## Problems planted on purpose

Real accounts have tracking problems that nobody announces. Three are built
into the data, with the exact truth written to `ground_truth.json`, so that any
analysis can be checked against what really happened.

| Problem | What was planted | Why it is there |
|---|---|---|
| Italy loses click IDs | From 3 November 2025 the Italian lead form drops 30 % of click identifiers (156 of 519 leads). The hashed email still arrives | A reconciliation should find the market, the date and the size of the loss |
| The Netherlands is tiny | Exactly 9 won deals in 18 months | A value model should not overreact to nine deals |
| Meta counts views | Meta reports 2,129 leads where the CRM holds 1,637, because it includes people who saw an ad and did not click | A reconciliation should separate what a platform claims from what the CRM can confirm |

The other markets and platforms are the control: they carry only the normal
background noise described below, and an analysis should raise no alarm there.

## A known difference between leads

About one lead in six signs up with a free mail address instead of a company
one. Those leads become customers far less often, and Meta brings more of them
than search does. The size of the effect is written in `ground_truth.json`, so
a value model that looks at the email type can be checked against it.

## Background noise

- 3 % of leads everywhere arrive without a click identifier.
- The platform tag sees 95 % of leads at form submit. The rest are lost to
  consent choices and blockers.
- 55 % of hashed emails can be matched by a platform. The rule is deterministic
  and written in `ground_truth.json`.
- Deals that have not closed by 30 June 2026 stay open. Recent leads have had
  less time to close than old ones, as in any real export.

## What synthetic data can and cannot show

It shows whether the logic is right: the truth is known, so an error has
nowhere to hide. It does not show how real accounts behave. Real data is
messier, and the response curves and conversion rates here are assumptions.

## Regenerating

```
python data/synthetic/generate.py
```

The same seed always writes byte-identical files. The tests fail if the
committed files differ from a fresh run.
