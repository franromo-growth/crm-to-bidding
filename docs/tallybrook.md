# Tallybrook, the company in the data

Tallybrook does not exist. It is a fictional B2B software company, and every
number in `data/synthetic/` is produced by `data/synthetic/generate.py`. Nothing
comes from a real company, account or person.

The same company and the same generator are used in three repositories, so the
results can be compared across them.

## The company

| | |
|---|---|
| Product | Expense and invoice software, sold by annual contract |
| Customers | Companies with 20 to 500 employees |
| Markets | Germany and France (large), Spain and Italy (mid), Belgium and the Netherlands (small) |
| Contract tiers | €2,400, €6,000 and €18,000 a year, by company size |
| Funnel | Lead, MQL (marketing qualified lead), demo, opportunity, won |
| Sales cycle | 30 to 75 days from lead to won. Larger contracts take longer |
| Paid channels | Google Search (brand and generic), Performance Max, Meta and LinkedIn in every market. Microsoft Ads in Germany only. Meta retargeting in the four larger markets, LinkedIn retargeting in Germany and France |
| Period | 1 January 2025 to 30 June 2026 |

With the default seed the data holds 7,925 leads, 168 won deals worth
€1,204,800 in annual contract value, and €1,099,454 of media spend.

| Market | Leads | Won deals |
|---|---|---|
| Germany | 2,403 | 54 |
| France | 1,879 | 39 |
| Spain | 1,187 | 26 |
| Italy | 1,235 | 17 |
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
| Italy loses click IDs | From 3 November 2025 the Italian lead form drops 30% of click identifiers (166 of 554 leads). The hashed email still arrives | A reconciliation should find the market, the date and the size of the loss |
| The Netherlands is tiny | Exactly 9 won deals in 18 months | A value model should not overreact to nine deals |
| Meta counts views | Meta reports 2,648 leads where the CRM holds 2,037, because it includes people who saw an ad and did not click | A reconciliation should separate what a platform claims from what the CRM can confirm |

Budget:

| Problem | What was planted | Why it is there |
|---|---|---|
| One split copied everywhere | Every market spends the same share on each channel, but a Meta lead costs 40% less in Spain and Italy and 40% more in Germany, and a LinkedIn lead 50% more in Spain and Italy and 15% less in Germany and the Netherlands | A budget plan should point at those campaigns |
| Brand search and retargeting collect demand | Their spend and leads both follow demand, and a larger budget is not spent. Only 15% of brand leads and 30% of retargeting leads would be lost without the campaign | A plan that funds the best average return would fund them, and gain nothing |
| Demand has a calendar | Demand is 25% lower in August, 35% lower over Christmas and 10% higher in the first quarter and in September and October. Search spend follows it; the other budgets are set by decision | Curves fitted on spend and leads alone read demand as the effect of spend |
| A brand holdout | Brand search was switched off in France from 2 February to 29 March 2026. 1,137 paid clicks were not bought; 85% of them, and of the leads, came back without an ad | The one experiment in the data: what brand search is worth can be measured, in clicks if not in leads |
| A good return with no room, in search | Generic search in Spain loses 60% of the impressions it could have to rank and almost none to budget | More budget would not be spent. The lever there is the bid or the quality of the ad |
| Cheap leads with no room, in Meta | Meta in Spain already reaches most of its audience, several times a week | More budget buys repetitions, not leads |

`delivery_weekly.csv` holds what each platform says about that room: budget
and bid strategy for every campaign, impression share and where it is lost
for search, frequency and the share of the audience reached for Meta and
LinkedIn. Each campaign's true ceiling is in `ground_truth.json`.

Day to day:

| Problem | What was planted | Why it is there |
|---|---|---|
| A capped budget | Performance Max in France spent 60% less from 8 to 11 June 2026 | A weekly review should report it |
| A jump in click prices | Generic search in Germany paid 35% more per click from 15 to 28 June 2026, for the same spend | A weekly review should report it, and nothing in the weeks without a cause |
| Meta ads that mislead | Of 40 Meta ads, three bring leads at little more than half the usual cost that rarely qualify (most are on free email, and on any email they qualify half as often, so a qualified lead is meant to cost about 1.7 times what it costs on the other ads), three have faded over their last weeks and three started in the last three weeks | An ad review should judge by what leads become, and know when it is too early |
| Searches that waste money | Search terms are listed by week for every search campaign, in five languages (Belgium searches in two). About a sixth of the listed clicks of a generic campaign are wasted: job seekers, free templates, definitions, private budgeting, and the same word with another meaning (bank fees, shipping costs, health claims). In brand campaigns about a quarter are existing customers looking for the login or for support. From 6 April 2026 template searches triple in generic search in France. Around each head term there is a long tail of variants (a year, a town, "online") that show in a few weeks only, some of them typed for the first time late in the period | A search-term review should find the waste in every language, and should not block the searches that only look like it: free trials, prices, comparisons with a competitor |

`meta_ads_daily.csv` splits each Meta campaign's day between its ads, and
`targets_monthly.csv` holds the plan: the budget and the leads each market
was expected to bring each month, set without knowing about the incidents
or the brand test.

The other markets, platforms, weeks and ads are the control: they carry only
the normal background noise described below, and an analysis should raise no
alarm there.

## A known difference between leads

About one lead in six signs up with a free mail address instead of a company
one. Those leads become customers far less often, and Meta brings more of them
than search does. The size of the effect is written in `ground_truth.json`, so
a value model that looks at the email type can be checked against it.

## Background noise

- 3% of leads everywhere arrive without a click identifier.
- The platform tag sees 95% of leads at form submit. The rest are lost to
  consent choices and blockers.
- 55% of hashed emails can be matched by a platform. The rule is deterministic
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
