# Sending CRM stages to each ad platform

This repo writes a ready-to-send file for Google Ads only. The values in
`reports/values.csv` are the same for every platform; what changes is the tool,
the identifier each one matches on, how late a conversion can arrive and how
much volume the platform needs before it can learn from a stage.

Everything below was read on the platforms' own documentation on 7 December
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
| Volume needed | 15 conversions in 30 days | 30 conversions in 30 days | 200 leads a month, stage within 28 days, reached by 1 % to 40 % of leads | 5 qualified leads in two weeks (a recommendation) |
| Bids on the value | Yes | Yes | Not documented for CRM stages | No, the value feeds reporting |

## Google Ads

Covered by the code: `crm_to_bidding/upload.py` builds the requests and checks
them against the rules. See the sources at the top of that file.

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
  a stage that happens within 28 days of the lead and that 1 % to 40 % of
  leads reach. Value optimisation exists for the Sales objective; whether it
  can run on CRM stage events is not documented.

Sources:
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
  within two weeks. No bidding on value is documented: the value is used to
  report ROAS.

Sources:
[Conversions API](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads-reporting/conversions-api),
[schema](https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads-reporting/conversions-api-schema),
[use cases](https://learn.microsoft.com/en-us/linkedin/marketing/conversions/conversions-usecase).

## Not confirmed

- Meta's learning phase is widely quoted as about 50 optimisation events per
  ad set in a week. The help page could not be read, so the figure is not used.
- Tallybrook's leads come from website forms, not instant forms. The
  Conversion Leads requirements are applied here as the closest documented
  rule.
