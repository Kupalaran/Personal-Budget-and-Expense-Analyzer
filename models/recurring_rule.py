"""Recurring bills: monthly and weekly rules share one interface.

Syllabus topics: CLASSES, INHERITANCE, POLYMORPHISM, LOOPS
``due_dates()`` lives in the base class (template method). Each subclass only
overrides ``_candidate_dates()`` and ``describe()``.
"""
import calendar
from datetime import date

from config import DATE_FORMAT, WEEKDAY_NAMES


class RecurringRule:
    frequency = None

    def __init__(self, name, amount, category, billing_day, start_date=None,
                 rule_id=None, active=True, user_id=None):
        self.id = rule_id
        self.user_id = user_id
        self.name = name
        self.amount = float(amount)
        self.category = category
        self.billing_day = int(billing_day)
        self.start_date = start_date or "0000-01-01"
        self.active = bool(active)

    def _candidate_dates(self, year, month):
        raise NotImplementedError

    def describe(self):
        raise NotImplementedError

    def due_dates(self, year, month):
        """'YYYY-MM-DD' dates this rule falls due in the month, from its start date on."""
        dates = [d.strftime(DATE_FORMAT) for d in self._candidate_dates(year, month)]
        return [d for d in dates if d >= self.start_date]

    @staticmethod
    def from_dict(rule):
        rule_class = FREQUENCY_CLASSES.get(rule["frequency"])
        if rule_class is None:
            raise ValueError(f"Unknown frequency '{rule['frequency']}'.")
        return rule_class(rule.get("name", ""), rule.get("amount", 1), rule.get("category", ""),
                          rule["billing_day"], rule.get("start_date"), rule.get("id"),
                          rule.get("active", 1), rule.get("user_id"))

    def __repr__(self):
        return f"<{type(self).__name__} {self.name!r} {self.describe()}>"


class MonthlyRule(RecurringRule):
    frequency = "monthly"

    def _candidate_dates(self, year, month):
        days_in_month = calendar.monthrange(year, month)[1]
        return [date(year, month, min(self.billing_day, days_in_month))]  # Feb 31 -> Feb 28/29

    def describe(self):
        return f"Monthly, day {self.billing_day}"


class WeeklyRule(RecurringRule):
    frequency = "weekly"

    def _candidate_dates(self, year, month):
        days_in_month = calendar.monthrange(year, month)[1]
        found = []
        for day in range(1, days_in_month + 1):
            current = date(year, month, day)
            if current.weekday() != self.billing_day:
                continue
            found.append(current)
        return found

    def describe(self):
        return f"Every {WEEKDAY_NAMES[self.billing_day]}"


FREQUENCY_CLASSES = {"monthly": MonthlyRule, "weekly": WeeklyRule}
