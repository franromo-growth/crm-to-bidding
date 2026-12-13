# Sending CRM stages to each ad platform

This repo writes a ready-to-send file for Google Ads only. The values in
`reports/values.csv` are the same for every platform; what changes is the tool,
the identifier each one matches on, how late a conversion can arrive and how
much volume the platform needs before it can learn from a stage.

Everything below was read on the platforms' own documentation on 7 and 11 December
2026. These rules change a few times a year: check the linked page before
relying on a number. The volume rules are also in `config.toml`, where the
bid-stage recommendation reads them.

## At a glance

| | Google Ads | Microsoft Ads | Meta | LinkedIn |
|---|---|---|---|---|
| Tool | Data Manager API, `events:ingest` | Offline conversion import, or the Conversions API | Conversions API with CRM events | Conversions API |
| Click ID | `gclid`, `gbraid` | `msclkid` | `lead_id` (instant forms), or `fbc` built from `fbclid` | `li_fat_id` |
| Without click ID | SHA-256 of the email | SHA-256 of the email or phone | SHA-256 of the email or phone | SHA-256 of the email |
| Oldest conversion accepted | 90 days after the click, 63 with email only | 90 days | 7 days | 90 days; 30 to count for optimisation |
| Events per request | 2,000 | 1,000 | 1,000 | Not stated in the schema page |
| Volume needed | Target ROAS: 15 conversions in 30 days on the conversion action. Maximize conversion value: none | 30 conversions in 30 days | 200 leads a month, stage within 28 days, reached by 1% to 40% of leads | 5 qualified leads in two weeks (a recommendation) |
| Bids on the value | Yes | Yes | Not documented for CRM stages | Yes, with the Conversion value goal; not confirmed for CRM stages |

## Google Ads

Covered by the code: `crm_to_bidding/upload.py` builds the requests for the
stages after the lead and checks them against the rules. See the sources at
the top of that file.

Not covered by the code, and needed before any of it reaches a bidder:

### How the value of a lead gets there

The report often recommends bidding on the lead, with a value set from what
the form knows. The lead is counted by the tag on the site, not by an
upload, so its value has to travel another way. Three options:

| Option | How | What it can express | Cost |
|---|---|---|---|
| The tag sends the value | At form submit, the site looks the lead up in `values.csv` (market, company size, email type) and passes the result as the conversion value | Everything in `values.csv` | The table has to be published where the tag can read it, and refreshed when values change. Company size must be a form field, or come from enrichment at submit |
| Upload the lead too | Send the lead through the Data Manager API with its value, and bid on that action instead of the tag's | Everything in `values.csv` | Hours of delay, and a lead without click ID or matched email is lost. In Italy 30% of leads arrive without a click ID and depend on the email match |
| Conversion value rules | A rule in Google Ads multiplies the value by location, device or audience | The market only | Company size and email type, which move the value most, cannot be expressed |

The first is the one this repo assumes. The change rule in section 6 of the
report exists for it: each change of the table is a change of the bidder's
target.

### Switching the conversion a campaign bids on

1. Create the new conversion action as secondary, so that it is recorded
   and does not steer bidding. Leave it for two to four weeks.
2. Compare its count with the CRM (section 3 of the report). A stage that
   arrives short is fixed before it is used.
3. Switch in one move per bid strategy: the new action becomes primary and
   the old one secondary. One primary stage per strategy, so that a
   customer is never counted twice. Where only some campaigns switch, use
   campaign-level conversion goals.
4. Set the first target from what the campaigns already deliver on the new
   values over the last 30 days, not from the target wanted. Move it in
   steps afterwards.
5. Judge nothing until two or three conversion delays have passed: a
   qualified lead arrives a median of 3 days after the click here, a demo
   later. Do not change the values meanwhile.

### Consent

The dataset has no consent column, and the file marks every event as
consented. A real pipeline has to carry each lead's choice from the consent
banner into the CRM and send it with the event: for users in the European
Economic Area, Google asks for it on every upload.

### Structure

Portfolio bid strategies are not available for Performance Max campaigns
([Create a portfolio bid strategy](https://support.google.com/google-ads/answer/6263058),
read 7 December 2026). Search campaigns can share one. Section 2 of the
report counts volume both ways.

## Microsoft Ads

- **Tool.** Offline conversion import (a file in the interface, or
  `ApplyOfflineConversions` in the API). A newer Conversions API takes website
  and CRM events through one endpoint,
  `POST capi.uet.microsoft.com/v1/{tagId}/events`.
- **Identifier.** `msclkid`, which becomes optional when a hashed email or
  phone is sent.
- **Email.** Trim, remove dots and any `+alias` from the part before the `@`,
  lowercase, then SHA-256 as lowercase hex.
- **Format of the import.** `ConversionName` (must match an existing conversion
  goal) and `ConversionTime` in UTC are required. `ConversionValue`,
  `ConversionCurrencyCode`, `MicrosoftClickId` and `HashedEmailAddress` are
  optional.
- **Time limits.** The conversion must be within the last 90 days and inside
  the goal's conversion window. Wait two hours after creating the goal. Best
  results when uploaded within two days.
- **Volume and bidding.** Target ROAS is set inside Maximize conversion value
  since August 2025. The API guide says it stops optimising when a campaign
  falls below 30 conversions in 30 days; the help page recommends reaching 30
  conversions before judging it. Offline conversions count.

Sources:
[OfflineConversion](https://learn.microsoft.com/en-us/advertising/campaign-management-service/offlineconversion?view=bingads-13),
[Conversions API](https://learn.microsoft.com/en-us/advertising/guides/uet-conversion-api-integration?view=bingads-13),
[bid strategies](https://learn.microsoft.com/en-us/advertising/msa-help/hlp_ba_conc_bidstrategy),
[budget and bid strategies in the API](https://learn.microsoft.com/en-us/advertising/guides/budget-bid-strategies?view=bingads-13).

## Meta

- **Tool.** The Conversions API with CRM events. The older Offline Conversions
  API was discontinued in May 2025.
- **Identifier.** The `lead_id` of an instant form is preferred. Otherwise
  `fbc`, built as `fb.{subdomain_index}.{creation_time}.{fbclid}`, and the
  hashed email or phone. At least one is required. `fbc` and `lead_id` are not
  hashed.
- **Email.** Trim, lowercase, SHA-256.
- **Format.** JSON `POST` to `/events`. For CRM stages: `event_name` (the name
  of the stage), `event_time`, `action_source` set to `system_generated`,
  `custom_data.event_source` set to `crm`, `custom_data.lead_event_source`
  and `user_data`. `value` and `currency` are the general parameters for value.
- **Time limit.** `event_time` can be at most 7 days old, and Meta asks not to
  backdate older events. With a sales cycle of one to two months this means
  sending each stage in the week it happens: there is no catching up later.
- **Volume and bidding.** Optimising towards a CRM stage (the Conversion Leads
  goal) is documented for instant forms only, and asks for 200 leads a month,
  a stage that happens within 28 days of the lead and that 1% to 40% of
  leads reach. Value optimisation exists for the Sales objective; whether it
  can run on CRM stage events is not documented.
- **Learning.** An ad set leaves the learning phase after about 50 results in
  the week after its last significant edit, and is marked Learning limited
  when it is unlikely to get them. That count is per ad set, whatever the
  stage, so a small account reaches it only with few ad sets and a frequent
  optimisation event.

Sources:
[About the learning phase](https://www.facebook.com/business/help/112167992830700),
[About learning limited](https://www.facebook.com/business/help/269269737396981)
(both read through search results on 11 December 2026),
[Conversion Leads integration](https://developers.facebook.com/documentation/ads-commerce/conversions-api/conversion-leads-integration),
[payload specification](https://developers.facebook.com/documentation/ads-commerce/conversions-api/conversion-leads-integration/payload-specification),
[customer information parameters](https://developers.facebook.com/documentation/ads-commerce/conversions-api/parameters/customer-information-parameters),
[value optimization](https://developers.facebook.com/documentation/ads-commerce/conversions-api/guides/value-optimization).

## LinkedIn

- **Tool.** The Conversions API, with a conversion rule whose method is
  `CONVERSIONS_API`. A CSV upload and CRM sync also exist.
- **Identifier.** `SHA256_EMAIL`, or the first-party click ID `li_fat_id`.
- **Email.** Lowercase, no whitespace, SHA-256.
- **Format.** JSON `POST` to `/rest/conversionEvents`. Required: `conversion`,
  `conversionHappenedAt` in milliseconds and `user`. Optional:
  `conversionValue` with `currencyCode` and `amount`, and `eventId`. Stage
  types include `QUALIFIED_LEAD`, `MARKETING_QUALIFIED_LEAD`,
  `SALES_QUALIFIED_LEAD` and `PURCHASE`.
- **Time limits.** The event must be within the past 90 days. To be used for
  optimisation, qualified leads must be shared within 30 days.
- **Volume and bidding.** LinkedIn recommends five or more qualified leads
  within two weeks. A Conversion value optimisation goal exists, with
  Maximum delivery bidding (Marketing Solutions Help, "Conversion value
  optimization goal", read 11 December 2026). Whether it optimises on a CRM
  stage sent through the Conversions API, rather than a website conversion,
  was not confirmed. The report treats LinkedIn as able to use the value.

Sources:
[Conversions API](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads-reporting/conversions-api),
[schema](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads-reporting/conversions-api-schema),
[use cases](https://learn.microsoft.com/en-us/linkedin/marketing/conversions/conversions-usecase).

## Open points

- Tallybrook's leads come from website forms, not instant forms. The
  Conversion Leads requirements are applied here as the closest documented
  rule.
