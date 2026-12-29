import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_irs  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "irs_table_2026-12-12.html")
TODAY = "2026-12-20"


def page() -> str:
    with open(FIXTURE, encoding="utf-8") as f:
        return f.read()


def add_row(html: str, period: str, business: str, source: str) -> str:
    row = f"<tr><td>{period}</td><td>{business}</td><td>14</td><td>21</td><td>{source}</td></tr>"
    marker = "<tbody>" if "<tbody>" in html else "</tr>"
    return html.replace(marker, marker + row, 1)


class CheckIrsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.rates = os.path.join(self.tmp, "rates.json")
        shutil.copy(os.path.join(ROOT, "rates.json"), self.rates)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_with(self, html: str, today: str = TODAY) -> int:
        p = os.path.join(self.tmp, "page.html")
        with open(p, "w", encoding="utf-8") as f:
            f.write(html)
        return check_irs.main(["--html", p, "--rates", self.rates, "--today", today,
                               "--summary", os.path.join(self.tmp, "summary.md")])

    def rows(self):
        with open(self.rates, encoding="utf-8") as f:
            return {r["effectiveFrom"]: r for r in json.load(f)["rates"]}

    def test_published_file_matches_fixture(self):
        self.assertEqual(self.run_with(page()), 0)

    def test_period_formats(self):
        self.assertEqual(check_irs.period_start("2025"), dt.date(2025, 1, 1))
        self.assertEqual(check_irs.period_start("2026 (July 1 – Dec. 31)"), dt.date(2026, 7, 1))
        self.assertEqual(check_irs.period_start("2026 (Jan. 1 – June 30)"), dt.date(2026, 1, 1))
        self.assertEqual(check_irs.period_start("7/1/2022-12/31/2022"), dt.date(2022, 7, 1))
        with self.assertRaises(check_irs.FormatError):
            check_irs.period_start("Q1 2027")

    def test_new_year_row_is_added(self):
        # Use the year after the newest published row so this keeps working as rates.json grows.
        before = self.rows()
        year = max(int(d[:4]) for d in before) + 1
        cite = f"IR-{year - 1}-140"
        self.assertEqual(self.run_with(add_row(page(), str(year), "74", cite), today=f"{year - 1}-12-20"), 10)
        rows = self.rows()
        self.assertEqual(rows[f"{year}-01-01"], {"effectiveFrom": f"{year}-01-01", "millsPerMile": 740, "citation": cite})
        self.assertEqual(len(rows), len(before) + 1)  # nothing deleted
        with open(os.path.join(self.tmp, "summary.md"), encoding="utf-8") as f:
            self.assertIn(f"ADD {year}-01-01: 74¢/mi ({cite})", f.read())

    def test_changed_value_is_proposed(self):
        html = page().replace(">70<", ">70.5<", 1)
        self.assertEqual(self.run_with(html), 10)
        self.assertEqual(self.rows()["2025-01-01"]["millsPerMile"], 705)

    def test_unknown_period_format_fails_without_writing(self):
        before = open(self.rates, encoding="utf-8").read()
        self.assertEqual(self.run_with(add_row(page(), "Q1 2027", "74", "IR-2026-140")), 1)
        self.assertEqual(open(self.rates, encoding="utf-8").read(), before)

    def test_out_of_range_rate_fails_without_writing(self):
        before = open(self.rates, encoding="utf-8").read()
        self.assertEqual(self.run_with(add_row(page(), "2027", "7.4", "IR-2026-140")), 1)
        self.assertEqual(open(self.rates, encoding="utf-8").read(), before)

    def test_missing_table_fails(self):
        self.assertEqual(self.run_with("<html><body>maintenance</body></html>"), 1)

    def test_validate_rejects_dropped_year(self):
        doc = {"schemaVersion": 1, "rates": [{"effectiveFrom": "2025-01-01", "millsPerMile": 700, "citation": "IR-2024-312"}]}
        with self.assertRaises(ValueError):
            check_irs.validate(doc, dt.date(2026, 12, 20), {2024, 2025})

    def test_render_matches_published_layout(self):
        with open(os.path.join(ROOT, "rates.json"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(check_irs.render(json.loads(text)), text)


if __name__ == "__main__":
    unittest.main()
