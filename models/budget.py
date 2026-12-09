"""Monthly budget limits.

Syllabus topics: CLASSES, INHERITANCE, POLYMORPHISM, SELECTION (if-elif-else),
ARITHMETIC OPERATORS, EXCEPTIONS (ZeroDivisionError)
``Budget.spent_from()`` reads one category's spending; ``OverallBudget``
overrides it to add up every category. ``analytics.budget_status()`` calls
``evaluate()`` on each budget without caring which kind it is.
"""
from config import OVER_THRESHOLD, OVERALL_BUDGET_KEY, WARNING_THRESHOLD


def safe_percent(part, whole):
    """part / whole * 100, or None when whole is zero (division by zero handled)."""
    try:
        return round(part / whole * 100, 1)
    except ZeroDivisionError:
        return None


def classify_usage(percent):
    """Map a percentage of the limit to 'ok' / 'warning' / 'over'."""
    if percent is None:
        return "ok"
    if percent >= OVER_THRESHOLD * 100:
        return "over"
    elif percent >= WARNING_THRESHOLD * 100:
        return "warning"
    else:
        return "ok"


class Budget:
    """A monthly spending limit for one category."""

    def __init__(self, category, limit):
        self.category = category
        self._limit = float(limit)

    @property
    def limit(self):
        return self._limit

    def spent_from(self, spending):
        """How much of ``spending`` ({category: amount}) counts against this budget."""
        return spending.get(self.category, 0.0)

    def evaluate(self, spending):
        """Status dict used by the progress bars, the API and the alerts."""
        spent = float(self.spent_from(spending))
        percent = safe_percent(spent, self._limit)
        return {
            "category": self.category,
            "limit": round(self._limit, 2),
            "spent": round(spent, 2),
            "remaining": round(self._limit - spent, 2),
            "percent": percent if percent is not None else 0.0,
            "bar_width": min(percent or 0.0, 100.0),
            "status": classify_usage(percent),
        }

    @staticmethod
    def for_category(category, limit):
        """Factory: the 'Overall' key gets an OverallBudget, anything else a Budget."""
        if category == OVERALL_BUDGET_KEY:
            return OverallBudget(category, limit)
        return Budget(category, limit)

    def __repr__(self):
        return f"<{type(self).__name__} {self.category} {self._limit:.2f}>"


class OverallBudget(Budget):
    """Limit on total spending across all categories."""

    def spent_from(self, spending):
        return sum(spending.values())
