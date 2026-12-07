"""A small HubSpot export goes in, files that meet the data contract come out."""

import csv
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path

from crm_to_bidding import contract
from crm_to_bidding.adapters import hubspot

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "hubspot"
SYNTHETIC = ROOT / "data" / "synthetic"


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class HubSpotAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp())
        for name in ("markets", "campaigns", "daily_performance", "platform_conversions"):
            shutil.copy(SYNTHETIC / f"{name}.csv", cls.out)
        cls.summary = hubspot.convert(FIXTURE / "contacts.csv", FIXTURE / "deals.csv", cls.out)
        cls.leads = {r["lead_id"]: r for r in rows(cls.out / "leads.csv")}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out)

    def test_output_meets_the_contract(self):
        self.assertEqual(contract.validate(self.out), [])

    def test_counts_and_reasons_for_leaving_rows_out(self):
        self.assertEqual(self.summary["leads"], 6)
        self.assertEqual(
            self.summary["skipped_contacts"],
            {
                "no email": 1,
                "country not in [markets]": 1,
                "company size outside the bands": 1,
                "no campaign": 0,
                "duplicate email": 1,
            },
        )
        self.assertEqual(self.summary["deals"], 3)
        self.assertEqual(self.summary["skipped_deals"]["second deal of the same contact"], 1)
        self.assertEqual(self.summary["skipped_deals"]["contact not among the converted leads"], 1)

    def test_no_plain_email_is_written(self):
        for name in ("leads.csv", "funnel_events.csv", "deals.csv"):
            self.assertNotIn("@", (self.out / name).read_text("utf-8"))

    def test_email_is_formatted_before_hashing(self):
        # "J.Martin+demo@gmail.com" and "j.martin@gmail.com" are the same mailbox.
        self.assertEqual(
            hubspot.hash_email("J.Martin+demo@gmail.com"), hubspot.hash_email("jmartin@gmail.com")
        )
        self.assertEqual(self.leads["1002"]["email_type"], "free")
        self.assertEqual(self.leads["1001"]["email_type"], "business")

    def test_click_ids(self):
        got = {k: (v["click_id_type"], v["click_id"]) for k, v in self.leads.items()}
        self.assertEqual(got["1001"], ("gclid", "Cj0KCQexample1"))
        self.assertEqual(got["1002"], ("fbclid", "IwAR2example2"))
        self.assertEqual(got["1004"], ("li_fat_id", "AQEexample4"))
        self.assertEqual(got["1010"], ("msclkid", "5f1cexample10"))
        self.assertEqual(got["1005"], ("", ""))

    def test_skipped_stage_takes_the_date_of_the_next_one(self):
        events = [r for r in rows(self.out / "funnel_events.csv") if r["lead_id"] == "1003"]
        self.assertEqual([e["stage"] for e in events], ["lead", "mql", "demo", "opportunity"])
        self.assertEqual(events[2]["occurred_at"], events[3]["occurred_at"])
        self.assertEqual(self.summary["stages_filled_in"], 1)

    def test_deal_status_and_tier(self):
        deals = {r["deal_id"]: r for r in rows(self.out / "deals.csv")}
        self.assertEqual(deals["9001"]["status"], "won")
        self.assertEqual(deals["9002"]["status"], "lost")
        self.assertEqual(deals["9003"]["status"], "open")
        self.assertEqual(deals["9003"]["closed_at"], "")
        self.assertEqual(deals["9003"]["lead_id"], "1010")
        self.assertEqual(deals["9002"]["acv_tier"], "large")

    def test_missing_column_is_explained(self):
        mapping = tomllib.loads(hubspot.MAPPING.read_text("utf-8"))
        mapping["contacts"]["campaign"] = "Campaign ID"
        with self.assertRaises(hubspot.ExportError) as caught:
            hubspot.convert(FIXTURE / "contacts.csv", FIXTURE / "deals.csv", self.out, mapping)
        self.assertIn("'Campaign ID'", str(caught.exception))

    def test_dates_in_several_formats(self):
        for text in ("2026-03-02 09:15", "2026-03-02T09:15:00Z", "2026-03-02", "1772442900000"):
            self.assertEqual(hubspot.parse_date(text).date().isoformat(), "2026-03-02")
        self.assertIsNone(hubspot.parse_date(" "))


if __name__ == "__main__":
    unittest.main()
