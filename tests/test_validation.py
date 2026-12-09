"""Input parsing and validation (exceptions turned into friendly messages)."""
import unittest

from tests.helpers import PASSWORD  # noqa: F401  (also sets sys.path)
from validation import (check_username, parse_amount, parse_category, parse_currency, parse_date,
                        parse_month, password_problems, validate_registration, validate_transaction)


class ParseAmountTests(unittest.TestCase):
    def test_valid_amounts(self):
        cases = [("100", 100.0), ("1,250.50", 1250.5), ("₱300", 300.0), (" 9.999 ", 10.0), (42, 42.0)]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(parse_amount(raw), expected)

    def test_invalid_amounts_raise_value_error(self):
        for raw in ["", None, "abc", "0", "-5", "nan", "inf", "99999999999"]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_amount(raw)

    def test_boundary_smallest_and_largest(self):
        self.assertEqual(parse_amount("0.01"), 0.01)
        self.assertEqual(parse_amount("10000000"), 10_000_000)
        with self.assertRaises(ValueError):
            parse_amount("10000000.01")


class ParseOtherFieldsTests(unittest.TestCase):
    def test_parse_date_and_month(self):
        self.assertEqual(parse_date("2026-02-28").day, 28)
        for bad in ["2026-02-30", "12/01/2026", ""]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_date(bad)
        self.assertEqual(parse_month("2026-12"), (2026, 12))
        with self.assertRaises(ValueError):
            parse_month("2026-13")

    def test_parse_category_is_case_insensitive(self):
        self.assertEqual(parse_category("food"), "Food")
        self.assertEqual(parse_category(" salary/allowance "), "Salary/Allowance")
        with self.assertRaises(ValueError):
            parse_category("Crypto")
        with self.assertRaisesRegex(ValueError, "required"):
            parse_category("")

    def test_parse_currency(self):
        self.assertEqual(parse_currency("usd"), "USD")
        self.assertEqual(parse_currency(""), "PHP")
        self.assertEqual(parse_currency(None), "PHP")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            parse_currency("XYZ")


class ValidateTransactionTests(unittest.TestCase):
    def test_collects_all_errors(self):
        _, errors = validate_transaction({"date": "bad", "amount": "-1", "type": "gift", "category": "",
                                          "note": "x" * 300, "currency": "ABC"})
        self.assertEqual(set(errors), {"date", "amount", "type", "category", "note", "currency"})

    def test_ok_and_cleaned(self):
        clean, errors = validate_transaction({"date": "2026-12-01", "amount": "50", "type": "Expense",
                                              "category": "food", "note": "  snack   time "})
        self.assertEqual(errors, {})
        self.assertEqual(clean, {"date": "2026-12-01", "amount": 50.0, "type": "expense", "category": "Food",
                                 "currency": "PHP", "note": "snack time"})

    def test_note_length_boundary(self):
        _, errors = validate_transaction({"date": "2026-12-01", "amount": "5", "type": "expense",
                                          "category": "Food", "note": "x" * 200})
        self.assertNotIn("note", errors)


class AccountValidationTests(unittest.TestCase):
    def test_username_rules(self):
        self.assertEqual(check_username("  juan.dela-cruz_1 "), "juan.dela-cruz_1")
        self.assertEqual(check_username("abc"), "abc")            # boundary: 3 characters
        for bad in ["ab", "x" * 31, "has space", "émile", "semi;colon"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_username(bad)

    def test_password_problems(self):
        self.assertEqual(password_problems("abcdefg1"), [])       # boundary: 8 characters
        self.assertIn("at least 8 characters", password_problems("abc1"))
        self.assertIn("a number", password_problems("abcdefgh"))
        self.assertIn("a letter", password_problems("12345678"))

    def test_validate_registration(self):
        clean, errors = validate_registration({"username": "maria", "full_name": "  maria   SANTOS ",
                                               "password": "secret123", "confirm": "secret123"})
        self.assertEqual(errors, {})
        self.assertEqual(clean["full_name"], "Maria Santos")
        _, errors = validate_registration({"username": "m", "full_name": "", "password": "short",
                                           "confirm": "other"})
        self.assertEqual(set(errors), {"username", "full_name", "password"})
        _, errors = validate_registration({"username": "maria", "full_name": "M", "password": "secret123",
                                           "confirm": "secret124"})
        self.assertEqual(set(errors), {"confirm"})


if __name__ == "__main__":
    unittest.main()
