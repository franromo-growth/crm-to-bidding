"""The data contract describes the committed data, and catches broken files."""

import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from crm_to_bidding import contract

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"


class ContractTest(unittest.TestCase):
    def broken_copy(self, file: str, change) -> list[str]:
        """Copy the data, change one file's rows, and return the errors found."""
        with tempfile.TemporaryDirectory() as tmp:
            for path in DATA.glob("*.csv"):
                shutil.copy(path, tmp)
            target = Path(tmp) / file
            with target.open(encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))
            change(rows)
            with target.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(rows)
            return contract.validate(Path(tmp))

    def test_committed_data_meets_the_contract(self):
        self.assertEqual(contract.validate(DATA), [])

    def test_committed_markdown_is_up_to_date(self):
        self.assertEqual(contract.CONTRACT_MD.read_text("utf-8"), contract.render_markdown())

    def test_contract_covers_every_csv(self):
        described = {t["file"] for t in contract.load_contract()["tables"].values()}
        self.assertEqual(described, {p.name for p in DATA.glob("*.csv")})

    def test_missing_column_is_reported(self):
        def drop_column(rows):
            for row in rows:
                del row[1]

        errors = self.broken_copy("deals.csv", drop_column)
        self.assertEqual(errors, ["deals.csv: missing columns: lead_id"])

    def test_bad_value_names_file_line_and_column(self):
        def break_value(rows):
            rows[1][4] = "sold"

        errors = self.broken_copy("deals.csv", break_value)
        self.assertEqual(errors, ["deals.csv line 2, status: 'sold' is not one of open, won, lost"])

    def test_empty_required_value_is_reported(self):
        def empty_value(rows):
            rows[3][1] = ""

        errors = self.broken_copy("leads.csv", empty_value)
        self.assertEqual(errors, ["leads.csv line 4, created_at: value is required but empty"])

    def test_unknown_reference_is_reported(self):
        def unknown_campaign(rows):
            rows[1][3] = "xx_unknown"

        errors = self.broken_copy("leads.csv", unknown_campaign)
        self.assertEqual(len(errors), 1)
        self.assertIn("not found in campaigns.campaign_id", errors[0])

    def test_duplicate_key_is_reported(self):
        def duplicate(rows):
            rows.append(list(rows[1]))

        errors = self.broken_copy("daily_performance.csv", duplicate)
        self.assertEqual(len(errors), 1)
        self.assertIn("duplicate key (date, campaign_id)", errors[0])

    def test_missing_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            errors = contract.validate(Path(tmp))
        required = [t for t in contract.load_contract()["tables"].values() if not t.get("optional")]
        self.assertEqual(len(errors), len(required))
        self.assertTrue(all(e.endswith("file is missing") for e in errors))


if __name__ == "__main__":
    unittest.main()
