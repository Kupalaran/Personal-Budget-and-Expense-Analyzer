"""Recurring expense schedule and duplicate-free logging."""
import unittest
from datetime import date

import db
import recurring
from errors import DatabaseError
from tests.helpers import DBTestCase


class DueDateTests(unittest.TestCase):
    def test_monthly_due_date_clamped_to_month_end(self):
        rule = {"frequency": "monthly", "billing_day": 31, "start_date": "2026-01-01"}
        self.assertEqual(recurring.due_dates(rule, 2026, 2), ["2026-02-28"])
        self.assertEqual(recurring.due_dates(rule, 2028, 2), ["2028-02-29"])  # leap year
        self.assertEqual(recurring.due_dates(rule, 2026, 12), ["2026-12-31"])

    def test_weekly_due_dates(self):
        rule = {"frequency": "weekly", "billing_day": 0, "start_date": "2026-01-01"}  # Mondays
        dates = recurring.due_dates(rule, 2026, 12)
        self.assertEqual(dates, ["2026-12-07", "2026-12-14", "2026-12-21", "2026-12-28"])
        self.assertTrue(all(date.fromisoformat(d).weekday() == 0 for d in dates))

    def test_due_dates_respect_start_date(self):
        rule = {"frequency": "weekly", "billing_day": 0, "start_date": "2026-12-15"}
        self.assertEqual(recurring.due_dates(rule, 2026, 12), ["2026-12-21", "2026-12-28"])
        later = {"frequency": "monthly", "billing_day": 5, "start_date": "2027-01-01"}
        self.assertEqual(recurring.due_dates(later, 2026, 12), [])

    def test_validate_recurring(self):
        clean, errors = recurring.validate_recurring({"name": "Netflix", "amount": "549", "category": "Entertainment",
                                                      "frequency": "monthly", "billing_day": "15",
                                                      "start_date": "2026-12-01"})
        self.assertEqual((errors, clean["billing_day"]), ({}, 15))
        _, errors = recurring.validate_recurring({"name": "", "amount": "x", "category": "Nope",
                                                  "frequency": "daily", "billing_day": "40"})
        self.assertLessEqual({"name", "amount", "category", "frequency", "billing_day"}, set(errors))
        _, errors = recurring.validate_recurring({"name": "Gym", "amount": "100", "category": "Other",
                                                  "frequency": "weekly", "billing_day": "7"})
        self.assertIn("billing_day", errors)

    def test_validate_recurring_with_calendar_billing_date(self):
        clean, errors = recurring.validate_recurring({"name": "Internet", "amount": "1499", "category": "Utilities",
                                                      "frequency": "monthly", "billing_date": "2026-12-15"})
        self.assertEqual(errors, {})
        self.assertEqual((clean["billing_day"], clean["start_date"]), (15, "2026-12-15"))

        weekly, errors = recurring.validate_recurring({"name": "Transit", "amount": "200", "category": "Transport",
                                                       "frequency": "weekly", "billing_date": "2026-12-15"})
        self.assertEqual(errors, {})
        self.assertEqual((weekly["billing_day"], weekly["start_date"]), (1, "2026-12-15"))  # Tuesday

        _, bad_errors = recurring.validate_recurring({"name": "Rent", "amount": "4000", "category": "Rent",
                                                      "frequency": "monthly", "billing_date": ""})
        self.assertIn("billing_date", bad_errors)


class ApplyTests(DBTestCase):
    def add_rule(self, **overrides):
        rule = {"name": "Rent", "amount": 4000, "category": "Rent", "frequency": "monthly",
                "billing_day": 5, "start_date": "2026-01-01"}
        rule.update(overrides)
        return db.add_recurring(self.conn, self.user_id, rule)

    def test_pending_marks_due_and_upcoming(self):
        self.add_rule(billing_day=5)
        self.add_rule(name="Phone", amount=599, category="Utilities", billing_day=20)
        pending = recurring.pending_recurring(self.conn, self.user_id, 2026, 12, today=date(2026, 12, 10))
        self.assertEqual([(p["rule"]["name"], p["is_due"]) for p in pending], [("Rent", True), ("Phone", False)])

    def test_apply_only_due_then_no_duplicates(self):
        self.add_rule(billing_day=5)
        self.add_rule(name="Phone", amount=599, category="Utilities", billing_day=20)
        today, uid = date(2026, 12, 10), self.user_id
        self.assertEqual(recurring.apply_recurring(self.conn, uid, 2026, 12, today=today), 1)
        self.assertEqual(recurring.apply_recurring(self.conn, uid, 2026, 12, today=today), 0)
        self.assertEqual(recurring.apply_recurring(self.conn, uid, 2026, 12, today=today, include_upcoming=True), 1)
        self.assertEqual(recurring.apply_recurring(self.conn, uid, 2026, 12, today=today, include_upcoming=True), 0)
        rows = db.list_transactions(self.conn, uid, month="2026-12")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["type"] == "expense" and r["recurring_id"] for r in rows))
        self.assertEqual(recurring.pending_recurring(self.conn, uid, 2026, 12, today=today), [])

    def test_apply_single_rule(self):
        rent = self.add_rule()
        self.add_rule(name="Phone", billing_day=6)
        created = recurring.apply_recurring(self.conn, self.user_id, 2026, 12, today=date(2026, 12, 31), rule_id=rent)
        self.assertEqual(created, 1)
        self.assertEqual(db.list_transactions(self.conn, self.user_id)[0]["recurring_id"], rent)

    def test_paused_rules_and_other_users_are_ignored(self):
        rule_id = self.add_rule()
        db.set_recurring_active(self.conn, self.user_id, rule_id, False)
        self.assertEqual(recurring.apply_recurring(self.conn, self.user_id, 2026, 12, today=date(2026, 12, 31)), 0)
        bob = self.add_user("bob")
        self.add_rule()  # active rule for alice
        self.assertEqual(recurring.apply_recurring(self.conn, bob, 2026, 12, today=date(2026, 12, 31)), 0)

    def test_unique_index_blocks_duplicate_insert(self):
        rule_id = self.add_rule()
        data = {"date": "2026-12-05", "type": "expense", "category": "Rent", "amount": 4000, "note": ""}
        db.add_transaction(self.conn, self.user_id, data, recurring_id=rule_id)
        with self.assertRaises(DatabaseError):
            db.add_transaction(self.conn, self.user_id, data, recurring_id=rule_id)

    def test_weekly_apply_whole_month(self):
        self.add_rule(name="Transit", amount=200, category="Transport", frequency="weekly", billing_day=0)
        created = recurring.apply_recurring(self.conn, self.user_id, 2026, 12, today=date(2026, 12, 1),
                                            include_upcoming=True)
        self.assertEqual(created, 4)


if __name__ == "__main__":
    unittest.main()
