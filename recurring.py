"""Recurring expenses (rent, subscriptions, phone bill...).

Syllabus topics: LOOPS, FUNCTIONS, DICTIONARIES, SETS, EXCEPTIONS, POLYMORPHISM
A rule is either (see models/recurring_rule.py):
  * monthly - billing_day is the day of the month (1-31; clamped to short months)
  * weekly  - billing_day is the weekday (0 = Monday ... 6 = Sunday)

``apply_recurring`` logs every due occurrence for a month exactly once. Duplicates
are prevented twice: we skip dates already logged, and the database has a UNIQUE
index on (recurring_id, date) as a safety net.
"""
from datetime import date

import db
from config import DATE_FORMAT, RECURRING_FREQUENCIES
from models import RecurringRule
from validation import parse_amount, parse_category, parse_date


def validate_recurring(form):
    """Validate the 'add recurring expense' form. Returns (clean, errors)."""
    clean = {}
    errors = {}

    name = (form.get("name") or "").strip()
    if not name:
        errors["name"] = "Name is required."
    elif len(name) > 80:
        errors["name"] = "Name must be at most 80 characters."
    clean["name"] = name

    try:
        clean["amount"] = parse_amount(form.get("amount"))
    except ValueError as exc:
        errors["amount"] = str(exc)

    try:
        clean["category"] = parse_category(form.get("category"))
    except ValueError as exc:
        errors["category"] = str(exc)

    frequency = (form.get("frequency") or "monthly").strip().lower()
    if frequency not in RECURRING_FREQUENCIES:
        errors["frequency"] = "Frequency must be monthly or weekly."
    clean["frequency"] = frequency

    billing_date_raw = (form.get("billing_date") or "").strip()
    if "billing_date" in form and "billing_day" not in form:
        try:
            parsed_billing = parse_date(billing_date_raw)
        except ValueError as exc:
            errors["billing_date"] = str(exc)
        else:
            clean["start_date"] = parsed_billing.strftime(DATE_FORMAT)
            clean["billing_day"] = parsed_billing.day if frequency == "monthly" else parsed_billing.weekday()
    else:
        try:
            day = int(form.get("billing_day", ""))
            valid_range = range(1, 32) if frequency == "monthly" else range(0, 7)
            if day not in valid_range:
                raise ValueError
            clean["billing_day"] = day
        except (TypeError, ValueError):
            errors["billing_day"] = ("Billing day must be 1-31." if frequency == "monthly"
                                     else "Choose a weekday.")

        start_raw = form.get("start_date") or date.today().strftime(DATE_FORMAT)
        try:
            clean["start_date"] = parse_date(start_raw).strftime(DATE_FORMAT)
        except ValueError as exc:
            errors["start_date"] = str(exc)

    clean["active"] = 1
    return clean, errors


def due_dates(rule, year, month):
    """List the 'YYYY-MM-DD' dates a rule (dict) falls due in the given month.

    The dict becomes a MonthlyRule or WeeklyRule object; each class computes its
    own dates (polymorphism), so there is no if/else on the frequency here.
    """
    return RecurringRule.from_dict(rule).due_dates(year, month)


def pending_recurring(conn, user_id, year, month, today=None):
    """Occurrences in the month that have not been logged yet.

    Each item is a dict with the rule, the date and whether it is already due
    (date <= today) or still upcoming.
    """
    today_str = (today or date.today()).strftime(DATE_FORMAT)
    month_key = f"{year:04d}-{month:02d}"
    pending = []
    for rule in db.list_recurring(conn, user_id, active_only=True):
        already_logged = db.logged_recurring_dates(conn, rule["id"], month_key)
        for due in due_dates(rule, year, month):
            if due not in already_logged:
                pending.append({"rule": rule, "date": due, "is_due": due <= today_str})
    pending.sort(key=lambda item: item["date"])
    return pending


def apply_recurring(conn, user_id, year, month, today=None, include_upcoming=False, rule_id=None):
    """Log pending occurrences as expense transactions.

    By default only occurrences that are already due are logged. Returns the
    number of transactions created. Running it twice creates nothing new.
    """
    created = 0
    for item in pending_recurring(conn, user_id, year, month, today):
        if rule_id is not None and item["rule"]["id"] != rule_id:
            continue
        if not item["is_due"] and not include_upcoming:
            continue
        rule = item["rule"]
        data = {
            "date": item["date"],
            "type": "expense",
            "category": rule["category"],
            "amount": rule["amount"],
            "note": f"{rule['name']} (recurring)",
        }
        try:
            db.add_transaction(conn, user_id, data, recurring_id=rule["id"], commit=False)
            created += 1
        except db.DatabaseError:
            # UNIQUE (recurring_id, date) hit: it was logged meanwhile -> skip.
            continue
    conn.commit()
    return created
