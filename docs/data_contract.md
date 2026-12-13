# Data contract

Generated from `docs/data_contract.toml` by `python -m crm_to_bidding.contract docs`. Do not edit by hand.

All amounts are in euros. All timestamps are UTC. To use your own data, export it with these columns: leads, stages and deals from the CRM or from a query on the data warehouse that joins it (BigQuery, Redshift), spend and delivery from the ad platforms. Run the check before anything else.

## markets

File: `markets.csv`. The countries the company sells in.

One row per: `market`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `market` | string | yes | unique; one of `DE`, `FR`, `ES`, `IT`, `BE`, `NL` | Two-letter country code. |
| `language` | string | yes |  | Language of the ads and the site in that market. |
| `lead_share` | number | yes | min 0; max 1 | Planned share of all leads. |

## campaigns

File: `campaigns.csv`. One campaign per market and channel.

One row per: `campaign_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `campaign_id` | string | yes | unique | Stable identifier used by every other table. |
| `campaign_name` | string | yes |  | Name as shown in the ad platform. |
| `market` | string | yes | must exist in `markets.market` | Market the campaign targets. |
| `platform` | string | yes | one of `google_ads`, `meta_ads`, `linkedin_ads`, `microsoft_ads` | Ad platform that runs it. |
| `channel` | string | yes | one of `google_search_brand`, `google_search_generic`, `google_pmax`, `meta`, `linkedin`, `microsoft_search`, `meta_retargeting`, `linkedin_retargeting` | Channel used for budget decisions. |
| `campaign_type` | string | yes |  | Campaign type inside the platform. |

## daily_performance

File: `daily_performance.csv`. What each campaign spent and delivered each day, as exported from the ad platforms.

One row per: `date`, `campaign_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `date` | date | yes |  | Day, in UTC. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Campaign. |
| `impressions` | integer | yes | min 0 | Times an ad was shown. |
| `clicks` | integer | yes | min 0 | Clicks on the ads. |
| `cost_eur` | number | yes | min 0 | Media cost, without fees or taxes. |

## leads

File: `leads.csv`. One row per lead created in the CRM from a paid campaign.

One row per: `lead_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `lead_id` | string | yes | unique | CRM identifier of the lead. |
| `created_at` | datetime | yes |  | When the form was submitted. |
| `market` | string | yes | must exist in `markets.market` | Market of the company that filled in the form. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Campaign the CRM attributes the lead to (from the landing page parameters). |
| `ad_id` | string | no, and the column may be left out | must exist in `meta_ads.ad_id` | The ad the lead came from, read from the landing page parameters. Only Meta leads have it. |
| `click_id_type` | string | no | one of `gclid`, `gbraid`, `fbclid`, `li_fat_id`, `msclkid` | Which platform click identifier the form captured. Empty when none was captured. |
| `click_id` | string | no |  | The click identifier. Needed to send later funnel stages back to the platform. |
| `email_sha256` | string | yes | unique; pattern `[0-9a-f]{64}` | SHA-256 of the email, formatted by Google's rules first (lower case, no spaces; for gmail.com, no dots and nothing after a plus sign). The plain email never leaves the CRM. |
| `email_type` | string | yes | one of `business`, `free` | Whether the address is on a company domain or a free mail provider. Known from the first day. |
| `employees` | integer | yes | min 20; max 500 | Company size declared in the form. |
| `company_size_band` | string | yes | one of `20-49`, `50-199`, `200-500` | Size band. It decides the contract tier, so it is known from the first day. |

## funnel_events

File: `funnel_events.csv`. Every funnel stage a lead has reached so far, with the date it got there.

One row per: `lead_id`, `stage`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `lead_id` | string | yes | must exist in `leads.lead_id` | Lead. |
| `stage` | string | yes | one of `lead`, `mql`, `demo`, `opportunity`, `won` | Stage reached. Stages happen in this order and none is skipped. |
| `occurred_at` | datetime | yes |  | When the lead reached the stage. |

## deals

File: `deals.csv`. One row per sales opportunity. A deal is created when a lead reaches the opportunity stage.

One row per: `deal_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `deal_id` | string | yes | unique | CRM identifier of the deal. |
| `lead_id` | string | yes | unique; must exist in `leads.lead_id` | Lead the deal came from. |
| `market` | string | yes | must exist in `markets.market` | Market. |
| `created_at` | datetime | yes |  | When the opportunity was opened. |
| `status` | string | yes | one of `open`, `won`, `lost` | Open deals have not been decided yet at the end of the period. |
| `acv_tier` | string | yes | one of `small`, `mid`, `large` | Contract tier. |
| `acv_eur` | integer | yes | min 0 | Annual contract value. For open and lost deals, the value on the proposal. |
| `closed_at` | datetime | no |  | When the deal was won or lost. Empty while it is open. |

## platform_conversions

File: `platform_conversions.csv`. What each ad platform reports as conversions, by the day the conversion happened.

One row per: `date`, `campaign_id`, `conversion_action`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `date` | date | yes |  | Day the conversion happened, in UTC. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Campaign the platform credits. |
| `platform` | string | yes | one of `google_ads`, `meta_ads`, `linkedin_ads`, `microsoft_ads` | Platform reporting the number. |
| `conversion_action` | string | yes | one of `lead`, `mql`, `demo`, `opportunity`, `won` | lead is counted by the platform tag on the form. The other stages are offline conversions uploaded from the CRM. |
| `conversions` | integer | yes | min 0 | Conversions as the platform reports them by default. |
| `of_which_view_through` | integer | yes | min 0 | Part of conversions credited to an ad that was seen but not clicked. |
| `conversion_value_eur` | number | yes | min 0 | Value the platform received with those conversions. |

## non_paid_weekly

File: `non_paid_weekly.csv` (optional). What arrives without an ad, by week: organic clicks on the brand name (from Search Console) and leads with no paid source (from the CRM).

One row per: `week_start`, `market`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `week_start` | date | yes |  | Monday of the week, in UTC. |
| `market` | string | yes | must exist in `markets.market` | Country. |
| `organic_brand_clicks` | integer | yes | min 0 | Organic search clicks on queries containing the brand name. |
| `non_paid_leads` | integer | yes | min 0 | Leads created in the CRM with no paid campaign as source. |

## meta_ads

File: `meta_ads.csv` (optional). The ads inside each Meta campaign.

One row per: `ad_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `ad_id` | string | yes | unique | Identifier of the ad. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Campaign the ad runs in. |
| `ad_name` | string | yes |  | Name as it appears in the ad account. |
| `format` | string | yes | one of `image`, `video`, `carousel` | Creative format. |
| `angle` | string | yes | one of `pain_point`, `product_demo`, `customer_story`, `offer`, `comparison` | What the ad leads with. |
| `launched_on` | date | yes |  | First day the ad ran. |
| `paused_on` | date | no |  | First day the ad no longer ran. Empty while it is running. |

## delivery_weekly

File: `delivery_weekly.csv` (optional). What each platform reports about a campaign's room to grow, by week. Weeks in which the campaign did not spend are left out.

One row per: `week_start`, `campaign_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `week_start` | date | yes |  | Monday of the week, in UTC. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Campaign. |
| `daily_budget_eur` | number | yes | min 0 | Daily budget set in the platform, averaged over the week. |
| `bid_strategy` | string | yes |  | Bid strategy as the platform names it. |
| `search_impression_share` | number | no | min 0; max 1 | Search only. Impressions received divided by the impressions the campaign was eligible for. |
| `search_lost_is_budget` | number | no | min 0; max 1 | Search only. Share of eligible impressions lost because the budget ran out. |
| `search_lost_is_rank` | number | no | min 0; max 1 | Search only. Share of eligible impressions lost because the ad did not rank. |
| `frequency_7d` | number | no | min 0 | Meta and LinkedIn only. Average times a person reached that week saw the ads. |
| `audience_reached_share` | number | no | min 0; max 1 | Meta and LinkedIn only. Share of the target audience reached in the last four weeks (audience reached ratio in Meta, audience penetration in LinkedIn). |
| `audience_size` | integer | no | min 0 | Meta and LinkedIn only. Size of the target audience. |

## search_terms

File: `search_terms.csv` (optional). What people typed before clicking an ad of a search campaign, by week. The platforms do not list every search, so the rows of a campaign add up to less than the campaign.

One row per: `week_start`, `campaign_id`, `search_term`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `week_start` | date | yes |  | Monday of the week, in UTC. |
| `campaign_id` | string | yes | must exist in `campaigns.campaign_id` | Search campaign. |
| `search_term` | string | yes |  | The search as typed, lower case, in the language of the searcher. |
| `impressions` | integer | yes | min 0 | Times an ad was shown for the search. |
| `clicks` | integer | yes | min 0 | Clicks on the ads. |
| `cost_eur` | number | yes | min 0 | Media cost, without fees or taxes. |
| `leads` | integer | yes | min 0 | Leads the platform credits to the search. |

## meta_ads_daily

File: `meta_ads_daily.csv` (optional). What each Meta ad spent and delivered each day. The ads of a campaign add up to the campaign's row in daily_performance. Leads by ad are in leads.ad_id.

One row per: `date`, `ad_id`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `date` | date | yes |  | Day, in UTC. |
| `ad_id` | string | yes | must exist in `meta_ads.ad_id` | Ad. |
| `impressions` | integer | yes | min 0 | Times the ad was shown. |
| `clicks` | integer | yes | min 0 | Clicks on the ad. |
| `cost_eur` | number | yes | min 0 | Media cost, without fees or taxes. |

## targets_monthly

File: `targets_monthly.csv` (optional). The plan: budget and lead target for each market and month, set before the month starts.

One row per: `month`, `market`.

| Column | Type | Required | Rules | Meaning |
|---|---|---|---|---|
| `month` | string | yes | pattern `[0-9]{4}-[0-9]{2}` | Calendar month, as YYYY-MM. |
| `market` | string | yes | must exist in `markets.market` | Market. |
| `budget_eur` | number | yes | min 0 | Media budget planned for the month. |
| `target_leads` | integer | yes | min 0 | Leads in the CRM the plan expects from that budget. |
