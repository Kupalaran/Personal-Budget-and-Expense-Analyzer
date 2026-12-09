"""Transactions: ``Income`` and ``Expense`` share one base class.

Syllabus topics: CLASSES, CONSTRUCTORS, ACCESS MODIFIERS, INHERITANCE,
POLYMORPHISM, TUPLES
``signed_amount()`` is overridden: income counts as +amount, an expense as
-amount, so ``sum(t.signed_amount() for t in items)`` is the net change in money
without any ``if`` on the type.
"""
from config import HOME_CURRENCY


class Transaction:
    """One movement of money. Use ``Transaction.create()`` to get a subclass."""

    kind = None  # "income" or "expense", set by each subclass

    def __init__(self, date, category, amount, note="", currency=HOME_CURRENCY,
                 original_amount=None, transaction_id=None, user_id=None, recurring_id=None):
        self.id = transaction_id
        self.user_id = user_id
        self.date = date
        self.category = category
        self.amount = amount          # goes through the property setter below
        self.note = note or ""
        self.currency = currency or HOME_CURRENCY
        self.original_amount = original_amount
        self.recurring_id = recurring_id

    # __private storage with a validating property
    @property
    def amount(self):
        return self.__amount

    @amount.setter
    def amount(self, value):
        value = round(float(value), 2)
        if value <= 0:
            raise ValueError("Amount must be greater than zero.")
        self.__amount = value

    @property
    def month(self):
        return self.date[:7]

    def is_foreign(self):
        return self.currency != HOME_CURRENCY

    def signed_amount(self):
        """Effect on the balance. Each subclass overrides this."""
        raise NotImplementedError

    def fingerprint(self):
        """Tuple used for duplicate detection (tuples are hashable, so they fit in a set)."""
        return (self.date, self.kind, self.category, self.amount, self.note)

    def to_dict(self):
        return {
            "id": self.id,
            "date": self.date,
            "type": self.kind,
            "category": self.category,
            "amount": self.amount,
            "note": self.note,
            "currency": self.currency,
            "original_amount": self.original_amount,
            "recurring_id": self.recurring_id,
        }

    @staticmethod
    def create(kind, **fields):
        """Factory: 'income' -> Income(...), 'expense' -> Expense(...)."""
        try:
            transaction_class = TRANSACTION_CLASSES[kind]
        except KeyError:
            raise ValueError(f"Unknown transaction type '{kind}'.") from None
        return transaction_class(**fields)

    @classmethod
    def from_dict(cls, data):
        return cls.create(
            data["type"], date=data["date"], category=data["category"], amount=data["amount"],
            note=data.get("note", ""), currency=data.get("currency") or HOME_CURRENCY,
            original_amount=data.get("original_amount"), transaction_id=data.get("id"),
            user_id=data.get("user_id"), recurring_id=data.get("recurring_id"),
        )

    def __repr__(self):
        return f"<{type(self).__name__} {self.date} {self.category} {self.amount:.2f}>"


class Income(Transaction):
    kind = "income"

    def signed_amount(self):
        return self.amount


class Expense(Transaction):
    kind = "expense"

    def signed_amount(self):
        return -self.amount


TRANSACTION_CLASSES = {"income": Income, "expense": Expense}
