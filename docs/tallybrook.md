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

With the default seed the data holds 8,068 leads, 172 won deals worth
1,216,800 € in annual contract value, and 1,118,358 € of media spend.

| Market | Leads | Won deals |
|---|---|---|
| Germany | 2,451 | 57 |
| France | 1,910 | 38 |
| Spain | 1,235 | 28 |
| Italy | 1,251 | 17 |
| Belgium | 789 | 23 |
| Netherlands | 432 | 9 |

## Problems planted on purpose

Real accounts have problems that nobody announces. Several are built into the
data, with the exact truth written to `ground_truth.json`, so that any
analysis can be checked against what really happened. Their sizes were fixed
before any analysis was run on them.

Tracking:

| Problem | What was planted | Why it is there |
|---|---|---|
| Italy loses click IDs | From 3 November 2025 the Italian lead form drops 30 % of click identifiers (169 of 562 leads). The hashed email still arrives | A reconciliation should find the market, the date and the size of the loss |
| The Netherlands is tiny | Exactly 9 won deals in 18 months | A value model should not overreact to nine deals |
| Meta counts views | Meta reports 2,422 leads where the CRM holds 1,892, because it includes people who saw an ad and did not click | A reconciliation should separate what a platform claims from what the CRM can confirm |

Budget:

| Problem | What was planted | Why it is there |
|---|---|---|
| One split copied everywhere | Every market spends the same share on each channel, but a Meta lead costs 40 % less in Spain and Italy and 40 % more in Germany, and a LinkedIn lead 50 % more in Spain and Italy and 15 % less in Germany and the Netherlands | A budget plan should point at those campaigns |
| Brand search collects demand | Brand spend and brand leads both follow demand. Only 15 % of brand leads would be lost without the campaign | A plan that funds the best average return would fund brand, and gain nothing |
| Demand has a calendar | Demand is 25 % lower in August, 35 % lower over Christmas and 10 % higher in the first quarter and in September and October. Search spend follows it; the other budgets are set by decision | Curves fitted on spend and leads alone read demand as the effect of spend |
| A brand holdout | Brand search was switched off in France from 2 February to 29 March 2026. 1,206 paid clicks were not bought; 85 % of them, and of the leads, came back without an ad | The one experiment in the data: what brand search is worth can be measured, in clicks if not in leads |

Day to day:

| Problem | What was planted | Why it is there |
|---|---|---|
| A capped budget | Performance Max in France spent 60 % less from 8 to 11 June 2026 | A weekly review should report it |
| A jump in click prices | Generic search in Germany paid 35 % more per click from 15 to 28 June 2026, for the same spend | A weekly review should report it, and nothing in the weeks without a cause |
| Meta ads that mislead | Of 40 Meta ads, three bring cheap leads that rarely qualify (most on free email), three have faded over their last weeks and three started in the last three weeks | An ad review should judge by what leads become, and know when it is too early |

The other markets, platforms, weeks and ads are the control: they carry only
the normal background noise described below, and an analysis should raise no
alarm there.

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
