"""pandas aggregation, budget warnings, the recursive 50/30/20 report and Matplotlib charts."""
import base64
import os
import unittest

import analytics
import db
from tests.helpers import DBTestCase, make_tx

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class AggregationTests(DBTestCase):
    def sample_df(self):
        uid = self.user_id
        db.add_transaction(self.conn, uid, make_tx(date="2026-11-10", amount=200, category="Food"))
        db.add_transaction(self.conn, uid, make_tx(date="2026-12-01", type="income",
                                                   category="Salary/Allowance", amount=10000))
        db.add_transaction(self.conn, uid, make_tx(date="2026-12-02", amount=300, category="Food"))
        db.add_transaction(self.conn, uid, make_tx(date="2026-12-03", amount=700, category="Food"))
        db.add_transaction(self.conn, uid, make_tx(date="2026-12-04", amount=1500, category="Rent"))
        return analytics.transactions_to_dataframe(db.list_transactions(self.conn, uid))

    def test_month_totals(self):
        totals = analytics.month_totals(self.sample_df(), "2026-12")
        self.assertEqual((totals["income"], totals["expense"], totals["net"]), (10000, 2500, 7500))
        self.assertEqual((totals["savings_rate"], totals["count"]), (75.0, 4))

    def test_savings_rate_handles_zero_income(self):
        self.assertIsNone(analytics.month_totals(self.sample_df(), "2026-11")["savings_rate"])

    def test_category_breakdown_sorted(self):
        breakdown = analytics.category_breakdown(self.sample_df(), "2026-12")
        self.assertEqual(breakdown, {"Rent": 1500.0, "Food": 1000.0})
        self.assertEqual(list(breakdown), ["Rent", "Food"])

    def test_monthly_summary_zero_fills(self):
        months = analytics.last_n_months("2026-12", 3)
        self.assertEqual(months, ["2026-10", "2026-11", "2026-12"])
        summary = analytics.monthly_summary(self.sample_df(), months)
        self.assertEqual(summary["2026-10"], {"income": 0.0, "expense": 0.0, "net": 0.0})
        self.assertEqual(summary["2026-11"]["expense"], 200)
        self.assertEqual(summary["2026-12"]["net"], 7500)

    def test_category_month_table(self):
        table = analytics.category_month_table(self.sample_df())
        self.assertEqual(list(table), ["2026-12", "2026-11"])
        self.assertEqual(table["2026-12"]["Food"], 1000)

    def test_trend_chart_returns_png(self):
        summary = analytics.monthly_summary(self.sample_df(), analytics.last_n_months("2026-12", 6))
        self.assertTrue(analytics.trend_chart(summary).startswith(PNG_SIGNATURE))


class PureFunctionTests(unittest.TestCase):
    def test_empty_dataframe_has_columns(self):
        df = analytics.transactions_to_dataframe([])
        self.assertTrue("month" in df.columns and df.empty)
        self.assertEqual(analytics.month_totals(df, "2026-12")["income"], 0)
        self.assertEqual(analytics.category_breakdown(df), {})
        self.assertEqual(analytics.monthly_summary(df), {})

    def test_safe_percent(self):
        self.assertEqual(analytics.safe_percent(50, 200), 25.0)
        self.assertIsNone(analytics.safe_percent(5, 0))

    def test_last_n_months_crosses_year(self):
        self.assertEqual(analytics.last_n_months("2027-02", 4), ["2026-11", "2026-12", "2027-01", "2027-02"])

    def test_classify_usage_thresholds(self):
        cases = [(0, "ok"), (79.9, "ok"), (80, "warning"), (99.9, "warning"), (100, "over"),
                 (250, "over"), (None, "ok")]
        for percent, expected in cases:
            with self.subTest(percent=percent):
                self.assertEqual(analytics.classify_usage(percent), expected)

    def test_budget_status_per_category_and_overall(self):
        spending = {"Food": 850, "Rent": 4000, "Transport": 100}
        limits = {"Overall": 5000, "Food": 1000, "Transport": 500, "Entertainment": 300}
        statuses = {s["category"]: s for s in analytics.budget_status(spending, limits)}
        self.assertEqual((statuses["Food"]["status"], statuses["Food"]["percent"]), ("warning", 85.0))
        self.assertEqual((statuses["Overall"]["spent"], statuses["Overall"]["status"]), (4950, "warning"))
        self.assertEqual(statuses["Transport"]["status"], "ok")
        self.assertEqual((statuses["Entertainment"]["spent"], statuses["Entertainment"]["remaining"]), (0, 300))

    def test_budget_status_over_limit_caps_bar(self):
        [status] = analytics.budget_status({"Food": 1500}, {"Food": 1000})
        self.assertEqual((status["status"], status["percent"], status["bar_width"], status["remaining"]),
                         ("over", 150.0, 100.0, -500))

    def test_budget_alerts_worst_first(self):
        statuses = analytics.budget_status({"Food": 900, "Rent": 5000, "Transport": 10},
                                           {"Food": 1000, "Rent": 4000, "Transport": 1000})
        self.assertEqual([a["category"] for a in analytics.budget_alerts(statuses)], ["Rent", "Food"])


class RecursionTests(unittest.TestCase):
    SPENDING = {"Rent": 4000, "Utilities": 600, "Food": 3000, "Transport": 400, "Entertainment": 500}

    def test_base_case_leaf(self):
        self.assertEqual(analytics.group_totals("Food", self.SPENDING),
                         {"name": "Food", "total": 3000, "depth": 0, "children": []})
        self.assertEqual(analytics.group_totals("Other", self.SPENDING)["total"], 0)

    def test_nested_groups_add_up(self):
        tree = {"Needs": {"Housing": ["Rent", "Utilities"], "Daily": ["Food", "Transport"]},
                "Wants": ["Entertainment", "Other"]}
        root = analytics.group_totals(tree, self.SPENDING)
        self.assertEqual(root["total"], 8500)
        needs = root["children"][0]
        self.assertEqual((needs["name"], needs["total"]), ("Needs", 8000))
        self.assertEqual(needs["children"][0]["children"][0]["depth"], 3)   # Rent is 3 levels down
        rows = analytics.flatten_groups(root)
        self.assertEqual([r["name"] for r in rows][:4], ["All spending", "Needs", "Housing", "Rent"])
        self.assertEqual(len(rows), 11)

    def test_needs_wants_report(self):
        report = analytics.needs_wants_report(self.SPENDING, income=10000)
        shares = {s["name"]: s for s in report["shares"]}
        self.assertEqual(shares["Needs"]["share"], 80.0)
        self.assertEqual(shares["Wants"]["share"], 5.0)
        self.assertEqual(shares["Savings"]["total"], 1500)
        self.assertIsNone(analytics.needs_wants_report({}, income=0)["shares"][0]["share"])


class ChartTests(DBTestCase):
    def test_category_chart_returns_png(self):
        png = analytics.category_chart({"Food": 1200, "Rent": 4500, "Transport": 300})
        self.assertTrue(png.startswith(PNG_SIGNATURE) and len(png) > 1000)

    def test_charts_return_none_without_data(self):
        self.assertIsNone(analytics.category_chart({}))
        self.assertIsNone(analytics.trend_chart({}))
        self.assertIsNone(analytics.trend_chart({"2026-12": {"income": 0, "expense": 0, "net": 0}}))

    def test_png_to_data_uri_and_save(self):
        png = analytics.category_chart({"Food": 10})
        uri = analytics.png_to_data_uri(png)
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(uri.split(",", 1)[1]), png)
        path = analytics.save_png(png, os.path.join(self.tmp, "out", "chart.png"))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(8), PNG_SIGNATURE)


if __name__ == "__main__":
    unittest.main()
