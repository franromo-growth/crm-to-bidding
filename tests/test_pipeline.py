"""The pipeline against the planted truth. Nothing in the package reads ground_truth.json
except the last section of the report; these tests do, to hold the results to it."""

import contextlib
import copy
import csv
import importlib.util
import io
import json
import random
import re
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from crm_to_bidding import VALUE_STAGES, bid_stage, history, reconcile, upload, values
from crm_to_bidding.__main__ import main, run
from crm_to_bidding.data import DATA_DIR, load, load_config
from crm_to_bidding.history import apply_change_rule, read_sent_values
from crm_to_bidding.rates import (
    Estimate,
    NotEnoughHistory,
    blend_with_average,
    observation,
    win_probability,
)
from crm_to_bidding.report import write_values_csv

CONFIG = load_config()
RESULTS = run(DATA_DIR, None, CONFIG)
TRUTH = json.loads((DATA_DIR / "ground_truth.json").read_text("utf-8"))
EXPECTED = TRUTH["expected_value_per_stage_eur"]


def _write(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class Values(unittest.TestCase):
    def test_market_values_contain_the_truth(self):
        found = RESULTS["values"].markets
        inside = sum(
            m["low"] <= EXPECTED[market][stage]["all"] <= m["high"]
            for (stage, market), m in found.items()
        )
        self.assertGreaterEqual(inside, 20)  # of 24, with 80% ranges

    def test_market_values_are_close(self):
        for (stage, market), m in RESULTS["values"].markets.items():
            real = EXPECTED[market][stage]["all"]
            self.assertLess(abs(m["value"] / real - 1), 0.20, (stage, market))

    def test_value_grows_with_the_funnel(self):
        for market in EXPECTED:
            series = [RESULTS["values"].markets[(s, market)]["value"] for s in VALUE_STAGES]
            self.assertEqual(series, sorted(series))

    def test_free_email_and_small_companies_are_worth_less(self):
        v = RESULTS["values"]
        self.assertLess(
            v.cell("lead", "DE", "mid", "free")["value"],
            0.6 * v.cell("lead", "DE", "mid", "business")["value"],
        )
        self.assertLess(
            v.cell("lead", "DE", "small", "business")["value"],
            v.cell("lead", "DE", "large", "business")["value"],
        )

    def test_small_market_is_pulled_towards_the_average(self):
        step = RESULTS["values"].steps["opportunity"]
        raw = step.raw["market"]["NL"].probability
        a, b = step.blended["market"]["NL"]
        self.assertLess(abs(a / (a + b) - step.base.probability), abs(raw - step.base.probability))

    def test_model_agrees_with_old_records_counted_by_hand(self):
        for stage, check in RESULTS["values"].checks.items():
            self.assertLess(abs(check["model"] / check["mature"] - 1), 0.10, stage)

    def test_same_input_gives_same_values(self):
        again = values.compute(load(DATA_DIR), CONFIG)
        self.assertEqual(again.cells, RESULTS["values"].cells)


class Rates(unittest.TestCase):
    def test_undecided_records_are_not_failures(self):
        # 10 records: 2 won early, 8 still open after 10 days of a 90-day horizon.
        observations = [(5.0, True), (8.0, True)] + [(10.0, False)] * 8
        estimate = win_probability(observations, 90)
        self.assertGreaterEqual(estimate.probability, 0.2)

    def test_lost_deal_counts_only_while_its_cohort_is_watched(self):
        # Losses are recorded fast and wins come late. Every record is 30 days
        # old: 3 lost already, 7 open. None has had time to win, so nothing can
        # be said yet; the 3 losses must not read as "3 of 10 failed for good".
        as_of = datetime(2026, 1, 31)
        reached = datetime(2026, 1, 1)
        lost = SimpleNamespace(stages={"opportunity": reached}, lost_at=datetime(2026, 1, 5))
        days, won = observation(lost, "opportunity", "won", as_of, 90)
        self.assertEqual((days, won), (30.0, False))
        old = SimpleNamespace(stages={"opportunity": datetime(2025, 9, 1)}, lost_at=reached)
        self.assertEqual(observation(old, "opportunity", "won", as_of, 90)[0], float("inf"))

    def test_everything_decided_equals_plain_division(self):
        observations = [(5.0, True)] * 3 + [(float("inf"), False)] * 7
        self.assertAlmostEqual(win_probability(observations, 90).probability, 0.3)

    def test_blending_moves_small_groups_more(self):
        groups = {
            "big": Estimate(0.40, 1000, 1000, 400),
            "mid": Estimate(0.25, 300, 300, 75),
            "tiny": Estimate(0.40, 10, 10, 4),
        }
        blended, _ = blend_with_average(groups, 20, 200)
        rate = {k: a / (a + b) for k, (a, b) in blended.items()}
        self.assertLess(0.40 - rate["big"], 0.40 - rate["tiny"])


class Tracking(unittest.TestCase):
    def test_italy_is_found_in_the_right_week(self):
        planted = TRUTH["planted_problems"]["italy_click_id_loss"]
        found = RESULTS["capture"]["IT"]
        self.assertEqual(str(found["drop_start"]), planted["start"])
        self.assertLessEqual(found["weeks_to_alarm"], 3)
        self.assertLess(found["missing_share_low"], planted["rate"] + 0.04)
        self.assertGreater(found["missing_share_high"], planted["rate"])

    def test_no_alarm_in_healthy_markets(self):
        for market, result in RESULTS["capture"].items():
            if market != "IT":
                self.assertIsNone(result["alarm_week"], market)

    def test_no_alarm_before_the_fault(self):
        early = run(DATA_DIR, date(2025, 10, 31), CONFIG)
        self.assertTrue(all(r["alarm_week"] is None for r in early["capture"].values()))

    def test_only_meta_claims_more_than_the_crm(self):
        flagged = {t["platform"] for t in RESULTS["tags"] if t["flagged"]}
        self.assertEqual(flagged, {"meta_ads"})
        for row in RESULTS["tags"]:
            if row["platform"] == "meta_ads":
                self.assertLess(row["ratio_clicks_only"], 1.05)

    def test_missing_click_ids_cost_italy_the_floor_in_google(self):
        italy = RESULTS["bid_stage"]["google_ads"]["markets"]["IT"]
        self.assertEqual(italy["primary"], "lead")
        self.assertEqual(italy["floor"], "lead")
        self.assertEqual(italy["floor_if_all_tracked"], "mql")

    def test_euros_count_only_platforms_that_bid_on_value(self):
        self.assertEqual(
            RESULTS["euros"]["platforms"], ["google_ads", "linkedin_ads", "microsoft_ads"]
        )
        google_mqls = sum(
            x.market == "IT" and x.platform == "google_ads" and "mql" in x.stages
            for x in RESULTS["data"].leads
        )
        self.assertLess(RESULTS["euros"]["not_received"]["IT"]["mql"]["events"], google_mqls)

    def test_euros_are_never_more_than_what_is_missing(self):
        for stage in RESULTS["euros"]["not_received"]["IT"].values():
            self.assertLessEqual(stage["excess_value"], stage["missing_value"])
            self.assertLessEqual(stage["sendable_by_email_value"], stage["missing_value"])

    def test_meta_is_the_channel_that_closes_below_its_values(self):
        below = {c["channel"] for c in RESULTS["channels"] if c["outside"] and c["ratio"] < 1}
        self.assertEqual(below, {"meta"})


class Upload(unittest.TestCase):
    def test_generated_requests_are_valid(self):
        for request in RESULTS["upload"]["requests"]:
            self.assertEqual(upload.validate_request(request), [])
            self.assertIs(request["validateOnly"], True)

    def test_no_lead_stage_and_no_plain_email(self):
        text = json.dumps(RESULTS["upload"]["requests"])
        self.assertNotIn("@", text)
        ids = [e["transactionId"] for r in RESULTS["upload"]["requests"] for e in r["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertFalse([i for i in ids if i.endswith("-lead")])

    def test_only_google_leads_are_uploaded(self):
        google = {x.lead_id for x in RESULTS["data"].leads if x.platform == "google_ads"}
        for request in RESULTS["upload"]["requests"]:
            for event in request["events"]:
                self.assertIn(event["transactionId"].rsplit("-", 1)[0], google)

    def test_validator_catches_broken_requests(self):
        good = RESULTS["upload"]["requests"][0]
        cases = {
            "eventTimestamp": lambda e: e.update(eventTimestamp="2026-06-24 07:55"),
            "click ID or user data": lambda e: (e.pop("adIdentifiers", 0), e.pop("userData", 0)),
            "SHA-256": lambda e: e.update(
                userData={"userIdentifiers": [{"emailAddress": "ana@example.com"}]}
            ),
            "currency": lambda e: e.update(currency="euro"),
            "negative": lambda e: e.update(conversionValue=-1),
            "transactionId": lambda e: e.pop("transactionId"),
        }
        for expected, damage in cases.items():
            broken = copy.deepcopy(good)
            damage(broken["events"][0])
            errors = upload.validate_request(broken)
            self.assertTrue(any(expected in e for e in errors), (expected, errors))
        no_consent = copy.deepcopy(good)
        no_consent["consent"]["adUserData"] = "yes"
        self.assertTrue(any("consent" in e for e in upload.validate_request(no_consent)))
        too_many = copy.deepcopy(good)
        too_many["events"] = too_many["events"][:1] * 2001
        self.assertTrue(any("exceeds" in e for e in upload.validate_request(too_many)))


class Readme(unittest.TestCase):
    def test_readme_quotes_the_committed_report(self):
        root = DATA_DIR.parents[1]
        report = (root / "reports" / "report.md").read_text("utf-8")
        readme = (root / "README.md").read_text("utf-8")
        result = readme.split("## Result")[1].split("## Run it")[0]
        rows = [x for x in result.splitlines() if x.startswith("| ") and "---" not in x]
        self.assertGreaterEqual(len(rows), 8)
        for row in rows:
            self.assertIn(row, report)
        for figure in re.findall(r"€[\d,]+ of", result):
            self.assertIn(figure, report)
        self.assertIn(f"{len(RESULTS['data'].leads):,} leads", readme)
        for quoted, source in (
            ("15.7 a month against 15", "(15.7 conversions against the 15 of the minimum"),
            ("only 3 of 18 Google campaigns", "3 of 18 campaigns have leads with room"),
            ("71 of 72 inside their range", "| 71 of 72 |"),
            ("46% too high on average", "| +46% |"),
            ("only 11 free-email", "only 11 free-email"),
        ):
            self.assertIn(quoted, " ".join(readme.split()))
            self.assertIn(source, report)


class Decisions(unittest.TestCase):
    """docs/decisions.md quotes the committed report. These figures must match it."""

    def test_decisions_quote_the_committed_report(self):
        root = DATA_DIR.parents[1]
        report = (root / "reports" / "report.md").read_text("utf-8")
        text = " ".join((root / "docs" / "decisions.md").read_text("utf-8").split())
        readme = (root / "README.md").read_text("utf-8")

        def cells(start: str) -> list[str]:
            row = next(x for x in report.splitlines() if x.startswith(start))
            return [c.strip() for c in row.strip("|").split("|")]

        won = re.search(r"and (\d+) won deals", report).group(1)
        self.assertIn(f"({won} in eighteen months)", text)
        self.assertIn(f"closed at {cells('| Meta | Meta |')[6]} of", text)
        self.assertIn(f"reads {cells('| Google Ads | Search, brand |')[6]} in the committed", text)
        italy, belgium = cells("| IT | 87 ")[2:], cells("| BE | 73 ")[2:]
        self.assertIn(f"close at {italy[0]} counted directly and Belgium's at {belgium[0]}", text)
        self.assertIn(f"read {italy[1]} and {belgium[1]}", text)
        truth, blended, unblended = re.search(
            r"truly worth €([\d,]+) \| €([\d,]+) .*Without blending it would be €([\d,]+)",
            report,
        ).groups()
        self.assertIn(f"{unblended} euros unblended, {blended} blended, and {truth} in truth", text)
        weeks = next(x for x in report.splitlines() if x.startswith("| NL | 5 |")).split("|")[3]
        self.assertIn(f"about {weeks.strip()} weeks to show", text)
        tests = sum(
            len(re.findall(r"^    def test_", p.read_text("utf-8"), re.M))
            for p in (root / "tests").glob("test_*.py")
        )
        self.assertEqual(readme.count(f"{tests} tests"), 2)


class OtherData(unittest.TestCase):
    """The pipeline on data that is not Tallybrook's default run."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("generate", DATA_DIR / "generate.py")
        cls.generate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.generate)

    def test_other_random_versions_of_the_data(self):
        false_alarms = 0
        for seed in (1, 2, 3):
            with tempfile.TemporaryDirectory() as folder:
                self.generate.generate(Path(folder), seed)
                results = run(Path(folder), None, CONFIG)
            found = results["capture"]["IT"]
            self.assertIsNotNone(found["alarm_week"], seed)
            self.assertIn(str(found["drop_start"]), ("2025-11-03", "2025-11-10"), seed)
            false_alarms += sum(
                r["alarm_week"] is not None for m, r in results["capture"].items() if m != "IT"
            )
            self.assertEqual({t["platform"] for t in results["tags"] if t["flagged"]}, {"meta_ads"})
        self.assertLessEqual(false_alarms, 1)

    def test_runs_without_google_and_writes_a_report(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            keep = set()
            for name in ("markets", "campaigns", "daily_performance", "platform_conversions"):
                with (DATA_DIR / f"{name}.csv").open(newline="", encoding="utf-8") as f:
                    rows = list(csv.DictReader(f))
                if name == "campaigns":
                    rows = [r for r in rows if r["platform"] != "google_ads"]
                    keep = {r["campaign_id"] for r in rows}
                elif name != "markets":
                    rows = [r for r in rows if r["campaign_id"] in keep]
                _write(folder / f"{name}.csv", rows)
            with (DATA_DIR / "leads.csv").open(newline="", encoding="utf-8") as f:
                leads = [r for r in csv.DictReader(f) if r["campaign_id"] in keep]
            ids = {r["lead_id"] for r in leads}
            _write(folder / "leads.csv", leads)
            for name in ("funnel_events", "deals"):
                with (DATA_DIR / f"{name}.csv").open(newline="", encoding="utf-8") as f:
                    rows = [r for r in csv.DictReader(f) if r["lead_id"] in ids]
                _write(folder / f"{name}.csv", rows)
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["--data", str(folder), "--out", str(folder / "out")])
            self.assertEqual(code, 0)
            text = (folder / "out" / "report.md").read_text("utf-8")
            self.assertNotIn("Google Ads |", text)
            self.assertNotIn("known truth", text)

    def test_very_busy_weeks_do_not_overflow(self):
        rng = random.Random(1)
        for n, p in ((5000, 0.96), (1030, 0.5), (40, 0.97), (3, 0.5)):
            draws = [reconcile._binomial(rng, n, p) for _ in range(300)]
            self.assertTrue(all(0 <= d <= n for d in draws))
            self.assertLess(abs(sum(draws) / len(draws) / n - p), 0.05)

    def test_too_little_history_is_explained(self):
        with self.assertRaises(NotEnoughHistory):
            run(DATA_DIR, date(2025, 1, 20), CONFIG)
        early = run(DATA_DIR, date(2025, 3, 15), CONFIG)
        self.assertIsNone(early["backtest"])


class History(unittest.TestCase):
    def test_upload_sends_what_the_change_rule_kept(self):
        kept = {
            (r["stage"], r["market"], r["tier"], r["email_type"]): r["send"]
            for r in RESULTS["changes"]["rows"]
        }
        leads = {x.lead_id: x for x in RESULTS["data"].leads}
        checked = 0
        for request in RESULTS["upload"]["requests"]:
            for event in request["events"]:
                lead_id, stage = event["transactionId"].rsplit("-", 1)
                if stage == "won":
                    continue
                lead = leads[lead_id]
                expected = kept[(stage, lead.market, lead.tier, lead.email_type)]
                self.assertEqual(event["conversionValue"], round(expected, 2))
                checked += 1
        self.assertGreater(checked, 20)

    def test_values_in_the_platform_can_come_from_an_earlier_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "values.csv"
            write_values_csv(path, RESULTS["changes"])
            sent = read_sent_values(path)
        cell = RESULTS["values"].cells[0]
        key = (cell["stage"], cell["market"], cell["tier"], cell["email_type"])
        sent[key] = cell["high"] * 2  # far outside the range: must be replaced
        changes = apply_change_rule(RESULTS["values"], sent, CONFIG)
        row = next(r for r in changes["rows"] if r["previous"] == sent[key])
        self.assertEqual(row["action"], "change")
        self.assertEqual(row["send"], cell["value"])

    def test_as_of_hides_the_future(self):
        cut = date(2026, 3, 31)
        early = load(DATA_DIR, cut)
        self.assertTrue(all(lead.created.date() <= cut for lead in early.leads))
        for lead in early.leads:
            self.assertTrue(all(when.date() <= cut for when in lead.stages.values()))

    def test_change_rule_keeps_values_inside_their_range(self):
        current = RESULTS["values"]
        in_platform = {
            (c["stage"], c["market"], c["tier"], c["email_type"]): c["value"] * 1.05
            for c in current.cells
        }
        for row in history.apply_change_rule(current, in_platform, CONFIG)["rows"]:
            self.assertEqual(row["action"], "keep")
            self.assertEqual(row["send"], row["previous"])
        for row in RESULTS["changes"]["rows"]:
            if row["action"] == "change":
                self.assertGreater(abs(row["move"]), CONFIG["change_rule"]["min_relative_change"])

    def test_a_first_run_sends_todays_values(self):
        self.assertEqual(RESULTS["compared_with"], "recomputed")
        for row in RESULTS["changes"]["rows"]:
            self.assertEqual(row["send"], row["value"])

    def test_campaigns_alone_have_less_volume_than_their_market(self):
        google = RESULTS["bid_stage"]["google_ads"]["markets"]
        for market in google.values():
            for stage, total in enumerate(market["stages"]):
                parts = sum(c["stages"][stage]["per_period"] for c in market["campaigns"].values())
                self.assertAlmostEqual(parts, total["per_period"])
        self.assertEqual(google["DE"]["primary"], "mql")
        self.assertTrue(all(c["primary"] != "mql" for c in google["DE"]["campaigns"].values()))

    def test_pooling_markets_reaches_a_deeper_stage_than_any_campaign_alone(self):
        google = RESULTS["bid_stage"]["google_ads"]
        alone = {c["floor"] for m in google["markets"].values() for c in m["campaigns"].values()}
        self.assertLessEqual(alone, {None, "lead"})
        groupings = {g["name"]: g for g in google["groupings"]}
        self.assertEqual(len(groupings), 2)
        for g in groupings.values():
            self.assertEqual(g["campaigns"], 6)
            self.assertNotIn(g["floor"], (None, "lead"))
        # Brand search is in neither grouping, and Performance Max is never in a portfolio.
        channels = [
            g["channels"] for g in CONFIG["bid_stage"]["platforms"]["google_ads"]["groupings"]
        ]
        self.assertEqual(channels, [["google_search_generic"], ["google_pmax"]])

    def test_a_first_run_says_so_in_the_values_file(self):
        self.assertEqual({r["action"] for r in RESULTS["changes"]["rows"]}, {"first send"})

    def test_segment_values_are_checked_against_the_truth(self):
        report = (DATA_DIR.parents[1] / "reports" / "report.md").read_text("utf-8")
        self.assertIn("| Free email |", report)
        self.assertIn("| Business email |", report)

    def test_backtest_total_is_close(self):
        total = RESULTS["backtest"]["total"]
        self.assertLess(abs(total["predicted"] / total["actual"] - 1), 0.25)

    def test_bid_stage_only_picks_stages_with_volume(self):
        plan = bid_stage.recommend(RESULTS["data"], CONFIG)
        self.assertEqual(set(plan), {"google_ads", "meta_ads", "linkedin_ads", "microsoft_ads"})
        for platform in plan.values():
            for market in platform["markets"].values():
                chosen = [r for r in market["stages"] if r["stage"] == market["primary"]]
                for row in chosen:
                    self.assertGreaterEqual(
                        row["per_period"],
                        platform["rule"]["min_conversions"] * CONFIG["bid_stage"]["comfort"],
                    )
        self.assertEqual(plan["google_ads"]["markets"]["DE"]["primary"], "mql")
        self.assertIn(plan["google_ads"]["markets"]["NL"]["primary"], (None, "lead"))
        self.assertTrue(any(m["primary"] is None for m in plan["linkedin_ads"]["markets"].values()))
        self.assertEqual({m["primary"] for m in plan["meta_ads"]["markets"].values()}, {"lead"})
        self.assertEqual(set(plan["microsoft_ads"]["markets"]), {"DE"})


if __name__ == "__main__":
    unittest.main()
