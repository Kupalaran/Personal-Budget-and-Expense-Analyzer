"""Input validation shared by the web forms, the REST API and the pipeline.

Syllabus topics: STRINGS & STRING METHODS, SELECTION, LOOPS (for, break,
continue), DICTIONARIES, SETS, FUNCTIONS, EXCEPTIONS
Each parser raises ValueError with a friendly message; ``validate_transaction``
catches those and collects them into an ``errors`` dictionary keyed by field.
"""
import string
from datetime import date, datetime

from config import (CATEGORIES, DATE_FORMAT, HOME_CURRENCY, SUPPORTED_CURRENCIES,
                    TRANSACTION_TYPES)

MAX_AMOUNT = 10_000_000  # sanity cap to catch typos like 1e12
MAX_NOTE_LENGTH = 200
USERNAME_MIN, USERNAME_MAX = 3, 30
PASSWORD_MIN = 8
USERNAME_ALLOWED = set(string.ascii_letters + string.digits + "._-")


def parse_amount(raw):
    """Turn user text like '1,250.50' or '₱300' into a positive float."""
    if raw is None or str(raw).strip() == "":
        raise ValueError("Amount is required.")
    cleaned = str(raw).strip().replace(",", "").lstrip("₱$").strip()
    try:
        amount = float(cleaned)
    except ValueError:
        raise ValueError(f"'{raw}' is not a valid number.") from None
    if amount != amount or amount in (float("inf"), float("-inf")):  # NaN / inf
        raise ValueError("Amount must be a real number.")
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    if amount > MAX_AMOUNT:
        raise ValueError("Amount is unrealistically large.")
    return round(amount, 2)


def parse_date(raw):
    """Parse a YYYY-MM-DD string into a ``date``."""
    if raw is None or str(raw).strip() == "":
        raise ValueError("Date is required.")
    try:
        return datetime.strptime(str(raw).strip(), DATE_FORMAT).date()
    except ValueError:
        raise ValueError(f"'{raw}' is not a valid date (use YYYY-MM-DD).") from None


def parse_month(raw):
    """Parse 'YYYY-MM' into (year, month). Raises ValueError when invalid."""
    try:
        parsed = datetime.strptime(str(raw).strip(), "%Y-%m")
    except (ValueError, TypeError):
        raise ValueError(f"'{raw}' is not a valid month (use YYYY-MM).") from None
    return parsed.year, parsed.month


def parse_type(raw):
    value = (raw or "").strip().lower()
    if value not in TRANSACTION_TYPES:
        raise ValueError("Type must be 'income' or 'expense'.")
    return value


def parse_category(raw):
    """Match a category case-insensitively against the known list."""
    value = (raw or "").strip()
    if not value:
        raise ValueError("Category is required.")
    lookup = {name.lower(): name for name in CATEGORIES}  # dict comprehension
    if value.lower() not in lookup:
        raise ValueError(f"Unknown category '{value}'. Choose one of: {', '.join(CATEGORIES)}.")
    return lookup[value.lower()]


def parse_currency(raw):
    """Three-letter currency code such as 'usd' -> 'USD'. Blank means pesos."""
    value = (raw or "").strip().upper()
    if value == "":
        return HOME_CURRENCY
    if value not in SUPPORTED_CURRENCIES:  # set membership check
        raise ValueError(f"Unsupported currency '{value}'. Use one of: {', '.join(sorted(SUPPORTED_CURRENCIES))}.")
    return value


def parse_email(raw):
    """Validate a basic email address for report delivery."""
    value = (raw or "").strip()
    if not value:
        raise ValueError("Email address is required.")
    if len(value) > 254 or any(ch.isspace() for ch in value):
        raise ValueError("Enter a valid email address.")
    local, sep, domain = value.partition("@")
    if not sep or not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Enter a valid email address (for example name@example.com).")
    return value


def validate_transaction(form):
    """Validate a dict-like of raw strings.

    Returns ``(clean_data, errors)``. ``errors`` is a dict of field -> message and
    is empty when the input is valid.
    """
    clean = {}
    errors = {}
    # Dictionary of field name -> parser function: loop instead of repeating code.
    parsers = {
        "date": parse_date,
        "amount": parse_amount,
        "type": parse_type,
        "category": parse_category,
        "currency": parse_currency,
    }
    for field, parser in parsers.items():
        try:
            clean[field] = parser(form.get(field))
        except ValueError as exc:
            errors[field] = str(exc)

    note = " ".join(str(form.get("note") or "").split())  # trim + collapse inner spaces
    if len(note) > MAX_NOTE_LENGTH:
        errors["note"] = f"Note must be at most {MAX_NOTE_LENGTH} characters."
    clean["note"] = note

    if isinstance(clean.get("date"), date):
        clean["date"] = clean["date"].strftime(DATE_FORMAT)
    return clean, errors


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
def check_username(raw):
    """3-30 characters: letters, digits, dot, underscore, dash. Returns the trimmed name."""
    username = (raw or "").strip()
    if not USERNAME_MIN <= len(username) <= USERNAME_MAX:
        raise ValueError(f"Username must be {USERNAME_MIN} to {USERNAME_MAX} characters long.")
    for char in username:
        if char not in USERNAME_ALLOWED:
            raise ValueError(f"Username cannot contain '{char}'. Use letters, digits, '.', '_' or '-'.")
    return username


def password_problems(password):
    """List of reasons a password is too weak (empty list = strong enough)."""
    password = password or ""
    problems = []
    if len(password) < PASSWORD_MIN:
        problems.append(f"at least {PASSWORD_MIN} characters")
    has_letter = has_digit = False
    for char in password:
        if char.isspace():
            continue
        if char.isalpha():
            has_letter = True
        elif char.isdigit():
            has_digit = True
        if has_letter and has_digit:
            break  # nothing more to learn from the rest of the string
    if not has_letter:
        problems.append("a letter")
    if not has_digit:
        problems.append("a number")
    return problems


def validate_registration(form):
    """Validate the sign-up form. Returns (clean, errors) like validate_transaction."""
    clean, errors = {}, {}
    try:
        clean["username"] = check_username(form.get("username"))
    except ValueError as exc:
        errors["username"] = str(exc)

    full_name = " ".join(str(form.get("full_name") or "").split()).title()
    if not full_name:
        errors["full_name"] = "Full name is required."
    elif len(full_name) > 80:
        errors["full_name"] = "Full name must be at most 80 characters."
    clean["full_name"] = full_name

    password = form.get("password") or ""
    problems = password_problems(password)
    if problems:
        errors["password"] = "Password needs " + ", ".join(problems) + "."
    elif form.get("confirm") is not None and form.get("confirm") != password:
        errors["confirm"] = "Passwords do not match."
    clean["password"] = password
    return clean, errors
