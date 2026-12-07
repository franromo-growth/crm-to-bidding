"""Checks that the Tallybrook synthetic data keeps its known truth.

Run with:  python -m unittest discover -s tests
"""

import csv
import filecmp
import importlib.util
import json
import statistics
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

GENERATOR = Path(__file__).resolve().parents[1] / "data" / "synthetic" / "generate.py"
spec = importlib.util.spec_from_file_location("generate", GENERATOR)
generate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate)

FILES = [
    "markets.csv",
    "campaigns.csv",
    "daily_performance.csv",
    "leads.csv",
    "funnel_events.csv",
    "deals.csv",
    "platform_conversions.csv",
    "meta_ads.csv",
    "delivery_weekly.csv",
    "non_paid_weekly.csv",
    "search_terms.csv",
    "meta_ads_daily.csv",
    "targets_monthly.csv",
    "ground_truth.json",
]


def read(folder: Path, name: str) -> list[dict]:
    with (folder / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class TallybrookData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name) / "a"
        generate.generate(cls.dir)
        cls.campaigns = {r["campaign_id"]: r for r in read(cls.dir, "campaigns.csv")}
        cls.performance = read(cls.dir, "daily_performance.csv")
        cls.leads = read(cls.dir, "leads.csv")
        cls.events = read(cls.dir, "funnel_events.csv")
        cls.deals = read(cls.dir, "deals.csv")
        cls.reported = read(cls.dir, "platform_conversions.csv")
        cls.truth = json.loads((cls.dir / "ground_truth.json").read_text("utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # --- reproducibility -------------------------------------------------

    def test_same_seed_gives_identical_files(self):
        other = Path(self.tmp.name) / "b"
        generate.generate(other)
        match, mismatch, errors = filecmp.cmpfiles(self.dir, other, FILES, shallow=False)
        self.assertEqual((mismatch, errors), ([], []))
        self.assertEqual(sorted(match), sorted(FILES))

    def test_committed_files_match_a_fresh_run(self):
        committed = GENERATOR.parent
        match, mismatch, errors = filecmp.cmpfiles(self.dir, committed, FILES, shallow=False)
        self.assertEqual((mismatch, errors), ([], []))

    def test_other_seed_gives_other_data(self):
        other = Path(self.tmp.name) / "c"
        generate.generate(other, seed=7)
        self.assertFalse(filecmp.cmp(self.dir / "leads.csv", other / "leads.csv", shallow=False))

    # --- planted problems ------------------------------------------------

    def test_netherlands_has_exactly_nine_won_deals(self):
        won = [d for d in self.deals if d["market"] == "NL" and d["status"] == "won"]
        self.assertEqual(len(won), 9)

    def test_italy_loses_30_percent_of_click_ids_after_the_fault(self):
        start = generate.ITALY_FAULT_START.isoformat()
        after = [
            lead
            for lead in self.leads
            if lead["market"] == "IT" and lead["created_at"][:10] >= start
        ]
        before = [
            lead
            for lead in self.leads
            if lead["market"] == "IT" and lead["created_at"][:10] < start
        ]
        loss_after = sum(not lead["click_id"] for lead in after) / len(after)
        loss_before = sum(not lead["click_id"] for lead in before) / len(before)
        self.assertGreaterEqual(loss_after, 0.29)
        self.assertLessEqual(loss_after, 0.31)
        self.assertLess(loss_before, 0.06)
        self.assertTrue(all(len(lead["email_sha256"]) == 64 for lead in after))

    def test_other_markets_keep_baseline_click_id_loss(self):
        for market in ("DE", "FR", "ES", "BE", "NL"):
            rows = [lead for lead in self.leads if lead["market"] == market]
            loss = sum(not lead["click_id"] for lead in rows) / len(rows)
            self.assertLess(loss, 0.06, market)

    def test_meta_reports_more_leads_than_the_crm_has(self):
        crm = sum(
            self.campaigns[lead["campaign_id"]]["platform"] == "meta_ads" for lead in self.leads
        )
        rows = [
            r
            for r in self.reported
            if r["platform"] == "meta_ads" and r["conversion_action"] == "lead"
        ]
        reported = sum(int(r["conversions"]) for r in rows)
        view = sum(int(r["of_which_view_through"]) for r in rows)
        self.assertGreater(reported / crm, 1.20)
        self.assertLess(reported / crm, 1.45)
        planted = self.truth["planted_problems"]["meta_view_through"]
        self.assertEqual(view, planted["view_through_leads"])
        self.assertEqual(reported, planted["platform_reported_leads"])

    def test_only_meta_has_view_through_conversions(self):
        for r in self.reported:
            if r["platform"] != "meta_ads" or r["conversion_action"] != "lead":
                self.assertEqual(r["of_which_view_through"], "0")

    def test_free_email_leads_are_planted_as_weaker(self):
        won = {d["lead_id"] for d in self.deals if d["status"] == "won"}
        rate = {}
        for kind in ("business", "free"):
            rows = [lead for lead in self.leads if lead["email_type"] == kind]
            rate[kind] = sum(lead["lead_id"] in won for lead in rows) / len(rows)
        self.assertLess(rate["free"], 0.7 * rate["business"])

    def test_meta_brings_more_free_email_leads_than_search(self):
        def free_share(channel):
            rows = [
                lead
                for lead in self.leads
                if self.campaigns[lead["campaign_id"]]["channel"] == channel
            ]
            return sum(lead["email_type"] == "free" for lead in rows) / len(rows)

        self.assertGreater(free_share("meta"), 2 * free_share("google_search_generic"))

    def test_email_hash_follows_google_formatting_rules(self):
        # Example published in Google's Data Manager API guide.
        self.assertEqual(
            generate.hash_email(" John.Smith@EXAMPLE.COM ").upper(),
            "8E621E3D0368631D263D07A351FA8D34FBA0D17C15FBCDEC11A5F58008D022A0",
        )
        self.assertEqual(
            generate.normalise_email("Cloudy.SanFrancisco+shopping@gmail.com"),
            "cloudysanfrancisco@gmail.com",
        )
        self.assertEqual(
            generate.normalise_email("user.name+NYC@Example.com"), "user.name+nyc@example.com"
        )

    # --- shape of the company -------------------------------------------

    def test_volumes_are_in_the_expected_range(self):
        won = [d for d in self.deals if d["status"] == "won"]
        self.assertTrue(7500 <= len(self.leads) <= 8500, len(self.leads))
        self.assertTrue(150 <= len(won) <= 190, len(won))
        self.assertEqual(statistics.median(int(d["acv_eur"]) for d in won), 6000)
        self.assertEqual({int(d["acv_eur"]) for d in self.deals}, {2400, 6000, 18000})

    def test_markets_are_uneven(self):
        count = {}
        for lead in self.leads:
            count[lead["market"]] = count.get(lead["market"], 0) + 1
        order = sorted(count, key=count.get, reverse=True)
        self.assertEqual(order[:2], ["DE", "FR"])
        self.assertEqual(order[-2:], ["BE", "NL"])

    def test_microsoft_ads_only_runs_in_germany(self):
        markets = {c["market"] for c in self.campaigns.values() if c["platform"] == "microsoft_ads"}
        self.assertEqual(markets, {"DE"})

    def test_lead_to_won_takes_30_to_75_days(self):
        from datetime import datetime

        fmt = "%Y-%m-%dT%H:%M:%SZ"
        created = {
            lead["lead_id"]: datetime.strptime(lead["created_at"], fmt) for lead in self.leads
        }
        for d in self.deals:
            if d["status"] == "won":
                span = (datetime.strptime(d["closed_at"], fmt) - created[d["lead_id"]]).days
                self.assertTrue(30 <= span <= 75, span)

    # --- integrity -------------------------------------------------------

    def test_everything_is_inside_the_period(self):
        lo, hi = generate.START.isoformat(), generate.END.isoformat()
        stamps = (
            [r["date"] for r in self.performance]
            + [lead["created_at"] for lead in self.leads]
            + [e["occurred_at"] for e in self.events]
            + [d["created_at"] for d in self.deals]
            + [d["closed_at"] for d in self.deals if d["closed_at"]]
            + [r["date"] for r in self.reported]
        )
        self.assertTrue(all(lo <= s[:10] <= hi for s in stamps))

    def test_references_resolve(self):
        lead_ids = {lead["lead_id"] for lead in self.leads}
        self.assertEqual(len(lead_ids), len(self.leads))
        self.assertTrue(all(lead["campaign_id"] in self.campaigns for lead in self.leads))
        self.assertTrue(all(e["lead_id"] in lead_ids for e in self.events))
        self.assertTrue(all(d["lead_id"] in lead_ids for d in self.deals))
        self.assertTrue(all(r["campaign_id"] in self.campaigns for r in self.performance))
        self.assertEqual(len({lead["email_sha256"] for lead in self.leads}), len(self.leads))

    def test_funnel_is_consistent(self):
        stages = {}
        for e in self.events:
            stages.setdefault(e["lead_id"], []).append(e["stage"])
        order = list(generate.STAGES)
        for lead_id, reached in stages.items():
            self.assertEqual(reached, order[: len(reached)], lead_id)
        won_events = {lead for lead, s in stages.items() if "won" in s}
        won_deals = {d["lead_id"] for d in self.deals if d["status"] == "won"}
        self.assertEqual(won_events, won_deals)
        opportunities = {lead for lead, s in stages.items() if "opportunity" in s}
        self.assertEqual(opportunities, {d["lead_id"] for d in self.deals})

    def test_a_day_never_has_more_leads_than_clicks(self):
        clicks = {(r["date"], r["campaign_id"]): int(r["clicks"]) for r in self.performance}
        leads = {}
        for lead in self.leads:
            key = (lead["created_at"][:10], lead["campaign_id"])
            leads[key] = leads.get(key, 0) + 1
        for key, n in leads.items():
            self.assertLessEqual(n, clicks[key], key)
        for r in self.performance:
            self.assertGreaterEqual(int(r["impressions"]), int(r["clicks"]))

    def test_offline_conversions_need_a_click_id(self):
        with_id = {lead["lead_id"] for lead in self.leads if lead["click_id"]}
        campaign = {lead["lead_id"]: lead["campaign_id"] for lead in self.leads}
        expected = {}
        for e in self.events:
            if e["stage"] != "lead" and e["lead_id"] in with_id:
                key = (e["occurred_at"][:10], campaign[e["lead_id"]], e["stage"])
                expected[key] = expected.get(key, 0) + 1
        got = {
            (r["date"], r["campaign_id"], r["conversion_action"]): int(r["conversions"])
            for r in self.reported
            if r["conversion_action"] != "lead"
        }
        self.assertEqual(got, expected)

    def test_company_page_quotes_the_current_numbers(self):
        page = (GENERATOR.parents[2] / "docs" / "tallybrook.md").read_text("utf-8")
        realised = self.truth["realised"]
        meta = self.truth["planted_problems"]["meta_view_through"]
        for number in (
            realised["leads"],
            realised["won_deals"],
            realised["won_acv_eur"],
            round(realised["cost_eur"]),
            meta["platform_reported_leads"],
            meta["crm_leads"],
        ):
            self.assertIn(f"{number:,}", page)
        for counts in realised["stage_counts_by_market"].values():
            self.assertIn(f"| {counts['lead']:,} | {counts['won']} |", page)

    # --- planted for the budget work ---------------------------------------

    def _by_campaign(self):
        spend, leads = {}, {}
        for r in self.performance:
            spend[r["campaign_id"]] = spend.get(r["campaign_id"], 0) + float(r["cost_eur"])
        for lead in self.leads:
            leads[lead["campaign_id"]] = leads.get(lead["campaign_id"], 0) + 1
        return spend, leads

    def test_every_market_spends_the_same_share_per_channel(self):
        spend, _ = self._by_campaign()
        shares = {}
        for market in ("DE", "ES", "IT", "NL"):
            mine = {k: v for k, v in spend.items() if k.startswith(market.lower() + "_")}
            # Left out: channels that do not run everywhere, and those that follow demand.
            for channel in (*generate.ONLY_IN, "google_search_brand", "google_search_generic"):
                mine.pop(f"{market.lower()}_{channel}", None)
            total = sum(mine.values())
            shares[market] = {k.split("_", 1)[1]: v / total for k, v in mine.items()}
        for market in ("ES", "IT", "NL"):
            for channel, share in shares[market].items():
                self.assertAlmostEqual(share, shares["DE"][channel], delta=0.06, msg=channel)

    def test_a_lead_costs_what_the_matrix_says(self):
        spend, leads = self._by_campaign()

        def cost(campaign):
            return spend[campaign] / leads[campaign]

        self.assertLess(cost("es_meta"), 0.45 * cost("de_meta"))
        self.assertLess(cost("it_meta"), 0.45 * cost("de_meta"))
        self.assertGreater(cost("es_linkedin"), cost("de_linkedin"))
        for market, share in generate.MARKETS.items():
            mine = sum(1 for lead in self.leads if lead["market"] == market)
            self.assertAlmostEqual(mine / len(self.leads), share[1], delta=0.02, msg=market)

    def test_demand_dips_in_august_and_search_spend_follows(self):
        def monthly(channel, column):
            out = {}
            for r in self.performance:
                if self.campaigns[r["campaign_id"]]["channel"] == channel:
                    out[r["date"][:7]] = out.get(r["date"][:7], 0) + float(r[column])
            return out

        search = monthly("google_search_generic", "cost_eur")
        self.assertLess(search["2025-08"], 0.9 * search["2025-06"])
        self.assertLess(search["2025-08"], 0.9 * search["2025-10"])
        leads = {}
        for lead in self.leads:
            leads[lead["created_at"][:7]] = leads.get(lead["created_at"][:7], 0) + 1
        self.assertLess(leads["2025-08"], 0.85 * leads["2025-10"])

    def test_brand_search_is_off_in_france_during_the_holdout(self):
        holdout = self.truth["planted_for_budget"]["brand_holdout"]
        inside = [
            r
            for r in self.performance
            if r["campaign_id"] == "fr_google_search_brand"
            and holdout["start"] <= r["date"] <= holdout["end"]
        ]
        self.assertEqual(len(inside), 56)
        self.assertEqual(sum(float(r["cost_eur"]) + int(r["clicks"]) for r in inside), 0)
        self.assertFalse(
            [
                lead
                for lead in self.leads
                if lead["campaign_id"] == "fr_google_search_brand"
                and holdout["start"] <= lead["created_at"][:10] <= holdout["end"]
            ]
        )

    def test_most_brand_clicks_come_back_without_the_ad(self):
        holdout = self.truth["planted_for_budget"]["brand_holdout"]
        rows = [r for r in read(self.dir, "non_paid_weekly.csv") if r["market"] == "FR"]
        during = [
            int(r["organic_brand_clicks"])
            for r in rows
            if holdout["start"] <= r["week_start"] <= holdout["end"]
        ]
        before = [
            int(r["organic_brand_clicks"])
            for r in rows
            if "2026-01-05" <= r["week_start"] < "2026-02-02"
        ]
        gained = sum(during) - len(during) * sum(before) / len(before)
        self.assertAlmostEqual(gained / holdout["paid_clicks_withheld"], 0.85, delta=0.2)

    def test_incidents_show_in_the_days_they_were_planted(self):
        def day(campaign, date):
            return next(
                r for r in self.performance if r["campaign_id"] == campaign and r["date"] == date
            )

        capped, normal = day("fr_google_pmax", "2026-06-09"), day("fr_google_pmax", "2026-06-02")
        self.assertLess(float(capped["cost_eur"]), 0.6 * float(normal["cost_eur"]))

        def cpc(start, end):
            rows = [
                r
                for r in self.performance
                if r["campaign_id"] == "de_google_search_generic" and start <= r["date"] <= end
            ]
            return sum(float(r["cost_eur"]) for r in rows) / sum(int(r["clicks"]) for r in rows)

        self.assertAlmostEqual(
            cpc("2026-06-15", "2026-06-28") / cpc("2026-05-18", "2026-06-14"), 1.35, delta=0.08
        )

    def test_meta_ads_follow_the_budget_and_carry_the_planted_cases(self):
        ads = read(self.dir, "meta_ads.csv")
        per_market = {}
        for ad in ads:
            market = self.campaigns[ad["campaign_id"]]["market"]
            per_market[market] = per_market.get(market, 0) + 1
        self.assertEqual(per_market, generate.META_ADS_PER_MARKET)
        truth = self.truth["meta_ads"]["ads"]
        kinds = [a["planted"] for a in truth.values() if a["planted"]]
        self.assertEqual(sorted(set(kinds)), ["false_winner", "fatigued", "too_new"])
        self.assertEqual(len(kinds), 9)
        meta = [lead for lead in self.leads if lead["ad_id"]]
        self.assertEqual(
            {lead["campaign_id"] for lead in meta},
            {c for c, row in self.campaigns.items() if row["channel"] == "meta"},
        )
        self.assertFalse(
            [
                lead
                for lead in self.leads
                if not lead["ad_id"] and self.campaigns[lead["campaign_id"]]["channel"] == "meta"
            ]
        )

    def test_false_winners_bring_leads_that_rarely_qualify(self):
        mql = {e["lead_id"] for e in self.events if e["stage"] == "mql"}
        truth = self.truth["meta_ads"]["ads"]
        winners = {k for k, v in truth.items() if v["planted"] == "false_winner"}
        ours = [lead for lead in self.leads if lead["ad_id"] in winners]
        rest = [lead for lead in self.leads if lead["ad_id"] and lead["ad_id"] not in winners]

        def rate(leads, test):
            return sum(test(lead) for lead in leads) / len(leads)

        for ad in winners:
            self.assertGreaterEqual(truth[ad]["crm_leads"], 30, ad)
        self.assertGreater(rate(ours, lambda x: x["email_type"] == "free"), 0.6)
        self.assertLess(
            rate(ours, lambda x: x["lead_id"] in mql),
            0.7 * rate(rest, lambda x: x["lead_id"] in mql),
        )
        # The campaign as a whole keeps the channel's share of free email.
        everyone = ours + rest
        self.assertAlmostEqual(
            rate(everyone, lambda x: x["email_type"] == "free"), 0.32, delta=0.03
        )

    # --- room to grow -------------------------------------------------------

    def _recent(self, campaign: str, column: str) -> float:
        rows = [
            float(r[column])
            for r in read(self.dir, "delivery_weekly.csv")
            if r["campaign_id"] == campaign and r["week_start"] >= "2026-04-01"
        ]
        return sum(rows) / len(rows)

    def test_search_impression_share_adds_up(self):
        parts = ("search_impression_share", "search_lost_is_budget", "search_lost_is_rank")
        for r in read(self.dir, "delivery_weekly.csv"):
            if r["search_impression_share"]:
                self.assertAlmostEqual(sum(float(r[c]) for c in parts), 1, delta=0.002)
                self.assertEqual(r["frequency_7d"], "")
            elif self.campaigns[r["campaign_id"]]["channel"] == "google_pmax":
                self.assertEqual(r["frequency_7d"], "")
            else:
                self.assertTrue(r["frequency_7d"] and r["audience_reached_share"])

    def test_one_search_campaign_loses_to_rank_and_not_to_budget(self):
        planted = self.truth["planted_for_budget"]["room_to_grow"]["rank_limited"]["campaign_id"]
        self.assertGreater(self._recent(planted, "search_lost_is_rank"), 0.5)
        self.assertLess(self._recent(planted, "search_lost_is_budget"), 0.1)
        self.assertGreater(self._recent("de_google_search_generic", "search_lost_is_budget"), 0.2)

    def test_one_meta_campaign_has_used_up_its_audience(self):
        planted = self.truth["planted_for_budget"]["room_to_grow"]["audience_exhausted"]
        self.assertGreater(self._recent(planted["campaign_id"], "audience_reached_share"), 0.75)
        self.assertGreater(self._recent(planted["campaign_id"], "frequency_7d"), 3.5)
        self.assertLess(self._recent("de_meta", "audience_reached_share"), 0.6)

    def test_brand_and_retargeting_never_reach_their_budget(self):
        spend = {}
        for r in self.performance:
            if "2026-04-06" <= r["date"] <= "2026-06-28":
                spend[r["campaign_id"]] = spend.get(r["campaign_id"], 0) + float(r["cost_eur"]) / 84
        for campaign, row in self.campaigns.items():
            use = spend[campaign] / self._recent(campaign, "daily_budget_eur")
            if row["channel"] in generate.COLLECTS_DEMAND:
                self.assertLess(use, 0.9, campaign)
            else:
                self.assertGreater(use, 0.9, campaign)

    def test_retargeting_only_runs_in_the_larger_markets(self):
        markets = {
            row["market"] for row in self.campaigns.values() if row["channel"] == "meta_retargeting"
        }
        self.assertEqual(markets, {"DE", "FR", "ES", "IT"})
        self.assertEqual(len(self.campaigns), 37)

    def test_a_ceiling_is_where_leads_stop_growing(self):
        curves = self.truth["response_curves"]["campaigns"]
        self.assertIsNone(curves["de_google_pmax"]["spend_ceiling_eur"])
        self.assertTrue(curves["de_meta_retargeting"]["spend_set_by_demand"])
        tight, loose = curves["es_meta"], curves["de_meta"]
        self.assertAlmostEqual(
            tight["spend_ceiling_eur"] / tight["reference_daily_spend_eur"], 1.05, places=2
        )
        self.assertGreater(loose["spend_ceiling_eur"] / loose["reference_daily_spend_eur"], 1.9)

    def test_ground_truth_matches_the_files(self):
        realised = self.truth["realised"]
        won = [d for d in self.deals if d["status"] == "won"]
        self.assertEqual(realised["leads"], len(self.leads))
        self.assertEqual(realised["won_deals"], len(won))
        self.assertEqual(realised["won_acv_eur"], sum(int(d["acv_eur"]) for d in won))
        cost = sum(float(r["cost_eur"]) for r in self.performance)
        self.assertAlmostEqual(realised["cost_eur"], cost, places=1)

    # --- planted for the day-to-day reviews --------------------------------

    def _weekly(self):
        out = {}
        for r in self.performance:
            day = date.fromisoformat(r["date"])
            key = ((day - timedelta(days=day.weekday())).isoformat(), r["campaign_id"])
            cell = out.setdefault(key, [0, 0, 0.0])
            cell[0] += int(r["impressions"])
            cell[1] += int(r["clicks"])
            cell[2] += float(r["cost_eur"])
        return out

    def test_search_terms_stay_inside_their_campaign(self):
        terms = read(self.dir, "search_terms.csv")
        weekly, listed = self._weekly(), {}
        for r in terms:
            self.assertIn("search", self.campaigns[r["campaign_id"]]["channel"])
            self.assertLessEqual(int(r["leads"]), int(r["clicks"]))
            self.assertLessEqual(int(r["clicks"]), int(r["impressions"]))
            cell = listed.setdefault((r["week_start"], r["campaign_id"]), [0, 0, 0.0])
            cell[0] += int(r["impressions"])
            cell[1] += int(r["clicks"])
            cell[2] += float(r["cost_eur"])
        share = self.truth["search_terms"]["listed_share_of_clicks"]
        for key, (_, clicks, cost) in listed.items():
            self.assertLessEqual(clicks, weekly[key][1])
            self.assertLessEqual(cost, weekly[key][2] + 0.01)
        total = sum(c[1] for c in listed.values())
        of = sum(weekly[k][1] for k in listed)
        self.assertAlmostEqual(total / of, share, delta=0.01)

    def test_search_terms_carry_the_planted_waste(self):
        terms = read(self.dir, "search_terms.csv")
        truth = self.truth["search_terms"]
        known = truth["terms"]
        self.assertEqual({r["search_term"] for r in terms} - set(known), set())
        self.assertEqual(
            {t["language"] for t in known.values()}, {"de", "fr", "es", "it", "nl", "any"}
        )
        clicks = {"generic": [0, 0], "brand": [0, 0]}
        for r in terms:
            kind = "brand" if r["campaign_id"].endswith("brand") else "generic"
            clicks[kind][0] += int(r["clicks"])
            clicks[kind][1] += int(r["clicks"]) * known[r["search_term"]]["waste"]
        self.assertAlmostEqual(clicks["generic"][1] / clicks["generic"][0], 0.16, delta=0.03)
        self.assertAlmostEqual(clicks["brand"][1] / clicks["brand"][0], 0.27, delta=0.04)
        # Searches that are easy to block by mistake are never waste, and they convert.
        traps = [t for t, v in known.items() if v["easy_to_block_by_mistake"]]
        self.assertGreaterEqual(len(traps), 30)
        self.assertFalse(any(known[t]["waste"] for t in traps))
        # The new waste in France: template searches triple from the planted week.
        new = truth["new_waste"]
        share = {}
        for after in (False, True):
            rows = [
                r
                for r in terms
                if r["campaign_id"] == new["campaign_id"]
                and (r["week_start"] >= new["start"]) == after
            ]
            mine = sum(
                int(r["clicks"]) for r in rows if known[r["search_term"]]["category"] == "template"
            )
            share[after] = mine / sum(int(r["clicks"]) for r in rows)
        self.assertGreater(share[True], 2.2 * share[False])

    def test_meta_ads_add_up_to_their_campaign_every_day(self):
        ads = {r["ad_id"]: r for r in read(self.dir, "meta_ads.csv")}
        total = {}
        for r in read(self.dir, "meta_ads_daily.csv"):
            ad = ads[r["ad_id"]]
            self.assertGreaterEqual(r["date"], ad["launched_on"])
            if ad["paused_on"]:
                self.assertLess(r["date"], ad["paused_on"])
            cell = total.setdefault((r["date"], ad["campaign_id"]), [0, 0, 0.0])
            cell[0] += int(r["impressions"])
            cell[1] += int(r["clicks"])
            cell[2] += float(r["cost_eur"])
        campaigns = {ad["campaign_id"] for ad in ads.values()}
        for r in self.performance:
            if r["campaign_id"] in campaigns and float(r["cost_eur"]) > 0:
                got = total[(r["date"], r["campaign_id"])]
                self.assertEqual(got[1], int(r["clicks"]))
                self.assertAlmostEqual(got[2], float(r["cost_eur"]), places=2)

    def test_a_fatigued_ad_loses_click_through(self):
        truth = self.truth["meta_ads"]["ads"]
        fatigued = {k for k, v in truth.items() if v["planted"] == "fatigued"}
        self.assertEqual(len(fatigued), 3)
        rate = {k: {"before": [0, 0], "after": [0, 0]} for k in fatigued}
        for r in read(self.dir, "meta_ads_daily.csv"):
            if r["ad_id"] in fatigued:
                cell = rate[r["ad_id"]]["after" if r["date"] >= "2026-06-01" else "before"]
                if r["date"] < "2026-04-01" or r["date"] >= "2026-06-01":
                    cell[0] += int(r["clicks"])
                    cell[1] += int(r["impressions"])
        for cells in rate.values():
            before = cells["before"][0] / cells["before"][1]
            after = cells["after"][0] / cells["after"][1]
            self.assertLess(after, 0.8 * before)

    def test_targets_are_the_plan_without_the_accidents(self):
        targets = read(self.dir, "targets_monthly.csv")
        self.assertEqual(len(targets), 18 * 6)
        spend, leads = {}, {}
        for r in self.performance:
            key = (r["date"][:7], self.campaigns[r["campaign_id"]]["market"])
            spend[key] = spend.get(key, 0.0) + float(r["cost_eur"])
        for lead in self.leads:
            key = (lead["created_at"][:7], lead["market"])
            leads[key] = leads.get(key, 0) + 1
        ratio = sum(leads.values()) / sum(int(r["target_leads"]) for r in targets)
        self.assertAlmostEqual(ratio, 1 / self.truth["targets"]["stretch"], delta=0.04)
        for r in targets:
            key = (r["month"], r["market"])
            holdout = key in (("2026-02", "FR"), ("2026-03", "FR"))
            if not holdout:
                self.assertAlmostEqual(spend[key] / float(r["budget_eur"]), 1.0, delta=0.03)
        # The brand test in France shows as spend under budget.
        self.assertLess(spend[("2026-02", "FR")] / 14300, 0.97)


if __name__ == "__main__":
    unittest.main()
