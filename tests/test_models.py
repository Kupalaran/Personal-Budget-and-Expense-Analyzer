"""Domain classes: constructors, private attributes, inherited and overridden methods."""
import unittest

from tests.helpers import PASSWORD, PASSWORD_HASH
from models import (Admin, Budget, Expense, Income, Member, MonthlyRule, OverallBudget, RecurringRule,
                    Transaction, User, WeeklyRule)


class UserTests(unittest.TestCase):
    def setUp(self):
        self.member = Member(1, "alice", "Alice Reyes", PASSWORD_HASH)
        self.admin = Admin(2, "boss", "Bea Boss", PASSWORD_HASH)

    def test_check_password(self):
        self.assertTrue(self.member.check_password(PASSWORD))
        self.assertFalse(self.member.check_password("wrong"))
        self.assertFalse(self.member.check_password(""))

    def test_password_hash_is_private(self):
        with self.assertRaises(AttributeError):
            getattr(self.member, "__password_hash")   # name mangling hides it
        self.assertTrue(hasattr(self.member, "_User__password_hash"))  # ...under the mangled name
        self.assertNotIn("password_hash", self.member.to_dict())

    def test_overridden_permissions(self):
        self.assertFalse(self.member.can("manage_users"))
        self.assertTrue(self.admin.can("manage_users"))
        self.assertTrue(self.admin.can("manage_own_budget"))  # inherited from User via super()
        self.assertEqual(self.member.role_label(), "Member")
        self.assertEqual(self.admin.role_label(), "Administrator")

    def test_from_row_picks_subclass(self):
        row = {"id": 3, "username": "x", "full_name": "", "password_hash": PASSWORD_HASH, "role": "admin",
               "active": 0, "created_at": None}
        user = User.from_row(row)
        self.assertIsInstance(user, Admin)
        self.assertFalse(user.is_active)
        self.assertEqual(user.display_name(), "x")    # falls back to username
        self.assertIsNone(User.from_row(None))
        self.assertIsInstance(User.from_row({**row, "role": "member"}), Member)


class TransactionTests(unittest.TestCase):
    def test_signed_amount_is_polymorphic(self):
        items = [Transaction.create("income", date="2026-12-01", category="Salary/Allowance", amount=1000),
                 Transaction.create("expense", date="2026-12-02", category="Food", amount=250.5)]
        self.assertIsInstance(items[0], Income)
        self.assertIsInstance(items[1], Expense)
        self.assertEqual(sum(t.signed_amount() for t in items), 749.5)

    def test_amount_setter_validates(self):
        expense = Expense("2026-12-01", "Food", "10.005")
        self.assertEqual(expense.amount, 10.01)
        with self.assertRaises(ValueError):
            expense.amount = 0
        with self.assertRaises(ValueError):
            Expense("2026-12-01", "Food", -1)

    def test_base_class_cannot_compute_sign(self):
        with self.assertRaises(NotImplementedError):
            Transaction("2026-12-01", "Food", 5).signed_amount()

    def test_unknown_type_and_round_trip(self):
        with self.assertRaises(ValueError):
            Transaction.create("refund", date="2026-12-01", category="Food", amount=1)
        data = {"id": 7, "date": "2026-12-01", "type": "expense", "category": "Food", "amount": 641.0,
                "note": "x", "currency": "USD", "original_amount": 10.0, "recurring_id": None}
        tx = Transaction.from_dict(data)
        self.assertTrue(tx.is_foreign())
        self.assertEqual(tx.month, "2026-12")
        self.assertEqual(tx.to_dict(), data)
        self.assertEqual(tx.fingerprint(), ("2026-12-01", "expense", "Food", 641.0, "x"))


class BudgetTests(unittest.TestCase):
    def test_category_budget_vs_overall(self):
        spending = {"Food": 850, "Rent": 4000}
        food = Budget.for_category("Food", 1000)
        overall = Budget.for_category("Overall", 5000)
        self.assertIsInstance(overall, OverallBudget)
        self.assertEqual(food.spent_from(spending), 850)
        self.assertEqual(overall.spent_from(spending), 4850)   # overridden method
        self.assertEqual(food.evaluate(spending)["status"], "warning")
        self.assertEqual(Budget("Transport", 100).evaluate(spending)["spent"], 0)

    def test_zero_limit_does_not_divide_by_zero(self):
        result = Budget("Food", 0).evaluate({"Food": 10})
        self.assertEqual((result["percent"], result["status"]), (0.0, "ok"))


class RecurringRuleTests(unittest.TestCase):
    def test_from_dict_picks_subclass(self):
        monthly = RecurringRule.from_dict({"frequency": "monthly", "billing_day": 31})
        weekly = RecurringRule.from_dict({"frequency": "weekly", "billing_day": 0})
        self.assertIsInstance(monthly, MonthlyRule)
        self.assertIsInstance(weekly, WeeklyRule)
        self.assertEqual(monthly.describe(), "Monthly, day 31")
        self.assertEqual(weekly.describe(), "Every Monday")
        with self.assertRaises(ValueError):
            RecurringRule.from_dict({"frequency": "daily", "billing_day": 1})

    def test_base_class_is_abstract(self):
        with self.assertRaises(NotImplementedError):
            RecurringRule("x", 1, "Rent", 1).due_dates(2026, 12)


if __name__ == "__main__":
    unittest.main()
