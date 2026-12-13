# Decisions

Each entry is a choice that could reasonably have gone another way: what was
chosen, why, and what was left out. Numbers quoted here come from the committed
report and the tests.

## 1. A value per stage, not a score per lead

**Chosen.** Every funnel stage gets a value in euros: the probability of
becoming a customer from that stage, times the value of the contract. The
value changes with three things the form knows on day one: market, company
size and whether the email is on a company domain.

**Why.** A bidding system takes a number per conversion. A handful of segments
with a value each can be explained to sales, checked by hand and kept stable.
A predictive score per lead needs far more closed deals than a company of this
size has (168 in eighteen months), and nobody can check it by hand.

**Left out.** Lead scoring with a model. It is a different tool for a
different data volume.

## 2. Each funnel step is estimated on its own

**Chosen.** The probability of winning from a stage is the product of the
steps that follow it: lead to MQL, MQL to demo, demo to opportunity,
opportunity to won.

**Why.** The first steps have thousands of records and the last has a few
hundred. Estimating the whole path in one go throws the early evidence away.
A first version did that, and it flattened the effect of a free email address:
it found that those leads were worth half, when the planted truth is closer to
a third.

**Left out.** Interactions between segments (for example, large companies
behaving differently in one market). Each segment multiplies the base rate,
and the result is rescaled so the average matches what was observed.

## 3. Recent records count as undecided

**Chosen.** A lead created last week has not failed to close; it has not had
time. Rates use a Kaplan-Meier estimate over a 90-day horizon, which lets open
records count for the days they have been observed.

**Why.** Dividing won deals by all leads, recent ones included, undervalues
every stage and makes values drift upwards for months with no change in the
business. Waiting until every record is old enough wastes the newest quarter
of data.

**One trap.** A lost deal is not "undecided", but it cannot simply be kept
as a failure for ever either. Losses are recorded fast and wins arrive late,
so a young group of opportunities shows its losers long before its winners.
Each lost deal therefore counts as a non-win for exactly as long as its group
has been watched. Dropping it on the day it is lost inflates the win rate;
keeping it for the full horizon deflates it (a true 30% read as 18% on four
months of history in a test). The exact treatment is a competing-risks
estimate (Aalen-Johansen), with the loss as an event of its own. It was left
out as harder to explain. Keeping every lost deal as a failure for good,
the simplest alternative, moved no value here by more than 0.2%.

**Cross-check.** The report shows the same probability counted by hand on
records at least 90 days old. The two agree within a few percent at every
stage.

## 4. Small groups are blended with the average

**Chosen.** Every market is pulled towards the rate of all markets together.
The pull is the equivalent of a number of average records, estimated from how
much the markets really differ beyond what chance explains, and kept between
20 and 200. Company size and email type get a light, fixed pull of 20 records.

**Why.** A small market would otherwise get the most extreme value, which is
the opposite of what the evidence supports. In the committed run Italy's
opportunities close at 20.7% counted directly and Belgium's at 32.5%,
where every market was built to close at about the same rate. Blended they
read 24.8% and 28.1%. The Netherlands, the smallest market, happens to sit
on the average in this run, so blending barely moves it: an opportunity
there is worth 2,057 euros unblended, 2,021 blended, and 2,042 in truth.

**Two limits that were wrong at first.** With an upper limit of 2,000 the
method decided that markets do not differ at all; 200 gave the same average
error on other random versions of the data and better ranges. And blending
company size as strongly as markets pulled large companies towards the
average. They win less often and pay the most, so the values came out 5%
too high overall and 10% too high for large companies, measured against
what leads really closed. With the light pull the gap is under 2%.

## 5. Ranges, and a rule for when to change a value

**Chosen.** Every value comes with an 80% range, from 2,000 simulated draws
of every rate. A value already in the platform is replaced only when the new
one differs by more than 15% and the old one falls outside the new range.

**Why.** Bidding systems relearn after a change in conversion values. A value
that moves 6% because of three deals is noise, and sending it costs more than
it gains. When the values already in the platform are known, the upload file
carries the value the rule decided to keep, not the freshly computed one.

**What it compares with.** The values in the platform, read from the
`values.csv` of the earlier run (`--sent`). Without that file there is
nothing in the platform to protect, so today's values are sent, and the rule
is shown as a simulation against the values recomputed 91 days earlier. In
the committed run no value would change.

**Known weakness.** The ranges are cautious: on other random versions of the
data the true value falls inside them nearly nine times in ten, not eight.
Wide ranges make the rule slow to change a value. That is the safer direction
to err in, and it is a real cost: a value that has truly drifted 20% can
stay unchanged for a quarter.

## 6. The channel does not change the value of a lead

**Chosen.** The same company is worth the same whatever ad brought it. The
report checks, channel by channel, whether leads closed as their values said;
the gap goes into the ROAS target and the budget of the channel.

**Why.** Three reasons. Inside one platform, a channel factor scales every
conversion alike and changes nothing in how it bids. The channel in a CRM is
the last click, which credits brand search with demand other channels
created; a value by channel would pay it for that. And it splits thin data
eight more ways.

**What the check shows.** Meta's leads closed at 0.48 of what their size and
email predict, outside what chance explains. Every other channel is inside
its range.

**What it cannot show.** Brand search was planted to close clearly better
and reads 1.14 in the committed run, inside what chance explains: two dozen
deals per channel are too few. The report says so in its last section.

## 7. One stage to optimise towards, per platform

**Chosen.** For each platform and market, the deepest stage that meets what
that platform asks for with half as much again to spare. Every other stage
is uploaded for observation only.

**Why the margin.** The minimum is the volume at which a platform lets a
strategy start, and close to it bidding is rarely stable. With 1.5 times the
minimum, a month 30% below normal still clears it. A stage that reaches only
the minimum is shown in the report and not chosen. The first version chose at
the minimum, which contradicted the rule the manual states.

**Why.** Platforms learn from volume, and each one sets its own bar (see
`docs/platforms.md`). Optimising towards two stages of the same funnel counts
a customer twice.

**Only what arrives for certain is counted.** A stage after the lead counts
only when the lead carries the click ID. Conversions sent by hashed email
are left out, because only part of them match. Italy has just enough MQLs in
the CRM to reach the minimum in Google Ads, and not enough that Google can
receive.

**Per campaign, and pooled across markets.** A bid strategy learns from its
own conversions, so the count that matters is the one of the campaigns
that share a strategy. The first version counted per market, as if a
market's campaigns shared one. In Google Ads they cannot: portfolio bid
strategies are not available for Performance Max, and brand search in a
shared strategy would pass its conversions off as the result of the rest.
The report now counts each campaign alone, as the account is built, and
two groupings it could adopt: generic search in one portfolio across the
six markets, and Performance Max merged into one campaign. The count per
market stays as a ceiling. Google's own bar for Target ROAS counts the
conversion action across the account, and Maximize conversion value has
none, so the 15 per strategy is a working minimum chosen here. It is a minimum
for learning, not the volume at which bidding is stable.

**Left out.** Giving each stage only the value it adds over the one before,
which lets several stages count at once without counting a customer twice;
it gives a small account more signal and is harder to explain and to audit.
The choice between the groupings is left to the person running the
account: it trades signal against control of each market's budget.

## 8. A running alarm for click-ID capture

**Chosen.** Each market's weekly share of leads with a click ID is watched by
a running score (CUSUM) that grows when captures fall short of normal. The
threshold is set by simulation so that a healthy market triggers it about
once in a hundred runs of this length.

**Why.** A fixed rule such as "alert below 90%" fires constantly in a market
with five leads a week and too late in one with thirty. The running score
adds up small shortfalls across weeks.

**Normal is learnt, and blended.** The first twelve weeks define each market's
normal rate, blended with the other markets. The threshold allows for how
poorly that rate is known: a market whose normal rests on few leads gets a
higher one.

**How it did on 40 random versions of the data.** Italy's planted fault was
found every time, within one to five weeks. The start was dated to the right
week 35 times and a week late 5 times. The 200 healthy market histories
raised one false alarm.

**What it misses.** A 10% drop in a market with five leads a week takes about
16 weeks to show. The report prints this table instead of hiding it.

## 9. Euros are "value the bidder did not receive"

**Chosen.** The tracking gap is priced as the conversion value that never
reached the bidding system, split into the part beyond the normal loss and the
part that can still be sent with a hashed email.

**Why.** Calling it lost revenue would be false: the leads exist and may
close. What is lost is the signal that tells the bidder which traffic is worth
paying for. The rows per stage are the same customers and are not added up.

**Only where it matters.** Leads from platforms that do not bid on the value
are left out. And little of the past can be recovered: without a click ID a
conversion can be sent by hashed email only within 63 days of the click.

## 10. The upload is built and checked, never sent

**Chosen.** The Google file targets the Data Manager API with `validateOnly`
set, one request per conversion action, and is checked locally against the
documented rules. The lead stage is not uploaded: the tag already counts it.

**Why.** A public repo should not hold credentials or touch an ad account.
The local validator covers what can be checked without one: field names,
identifiers, hashing, limits and duplicate transaction IDs.

**Other platforms.** A verified guide instead of three more request builders.
The rules change several times a year, and a guide with links ages better
than code nobody runs.

## 11. No dependencies

**Chosen.** Standard library only: CSV in, Markdown, CSV, JSON and SVG out.

**Why.** A fresh clone runs with one command and stays runnable in two years.
The statistics used here are a few dozen lines each, and reading them is part
of the point.

**Cost.** No data frames, so the code loops. At this size the whole run takes
about four seconds.

## 12. Synthetic data with planted problems

**Chosen.** A fictional company, generated by a seeded script, with three
problems planted on purpose and the answers kept in a separate file that only
the tests and the last section of the report read.

**Why.** Real client data cannot be published. Planted problems make the
claims checkable: the report shows what was planted next to what was found,
the healthy controls, and what was missed.

**Limit.** Synthetic data is cleaner than a real CRM. Duplicates, stages
skipped or reopened, and leads re-attributed after the fact are not modelled.
