"""Domain model classes.

Syllabus topics: OOP (classes, objects, constructors, instance variables,
methods, _protected and __private attributes), INHERITANCE, POLYMORPHISM.

* ``User``            -> ``Member`` / ``Admin``            (permissions differ)
* ``Transaction``     -> ``Income`` / ``Expense``          (signed_amount differs)
* ``Budget``          -> ``OverallBudget``                 (spent_from differs)
* ``RecurringRule``   -> ``MonthlyRule`` / ``WeeklyRule``  (due dates differ)
"""
from models.budget import Budget, OverallBudget, classify_usage, safe_percent
from models.recurring_rule import MonthlyRule, RecurringRule, WeeklyRule
from models.transaction import Expense, Income, Transaction
from models.user import Admin, Member, User

__all__ = [
    "Admin", "Budget", "Expense", "Income", "Member", "MonthlyRule", "OverallBudget",
    "RecurringRule", "Transaction", "User", "WeeklyRule", "classify_usage", "safe_percent",
]
