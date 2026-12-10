"""Application configuration.

Syllabus topics: VARIABLES, DATA TYPES, TUPLES, DICTIONARIES, SETS
All tunable values live here as module-level variables so they are easy to find
and explain. Secrets and paths are read from environment variables (loaded from a
``.env`` file when python-dotenv is installed) so the same code runs locally and
on Render without edits.
"""
import os

try:  # python-dotenv is optional at runtime: Render sets real environment variables.
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
if load_dotenv is not None:
    load_dotenv(os.path.join(BASE_DIR, ".env"))



def env(name, default):
    """Read an environment variable; a blank value (e.g. 'SECRET_KEY=' in .env) means 'use the default'."""
    value = os.environ.get(name, "").strip()
    return value if value else default


# --- Environment-driven settings (str / bool / int data types) --------------
SECRET_KEY = env("SECRET_KEY", "dev-only-change-me")
DATABASE_PATH = env("DATABASE_PATH", os.path.join(BASE_DIR, "instance", "budget.db"))
CURRENCY_SYMBOL = env("CURRENCY_SYMBOL", "₱")
# When "1", the database is filled with sample users and data on startup if it is empty.
SEED_DEMO_ON_START = env("SEED_DEMO", "0") == "1"
# Password given to every seeded sample account (test accounts only, never real users).
DEMO_PASSWORD = env("DEMO_PASSWORD", "Budget2026!")
# Largest CSV upload we accept: 2 MiB written with the ** (power) operator.
MAX_UPLOAD_BYTES = 2 * 1024 ** 2

# --- Folders used by the processing pipeline (file I/O) ----------------------
DATA_RAW_DIR = os.path.join(BASE_DIR, "data", "raw")
DATA_PROCESSED_DIR = env("DATA_PROCESSED_DIR", os.path.join(BASE_DIR, "data", "processed"))
LOG_DIR = env("LOG_DIR", os.path.join(BASE_DIR, "logs"))
SAMPLE_CSV_PATH = os.path.join(DATA_RAW_DIR, "sample_transactions.csv")

# --- Users -------------------------------------------------------------------
ROLES = ("member", "admin")          # tuple: fixed, never changes at runtime
DEFAULT_ROLE = "member"
SAMPLE_USERS_PER_ROLE = 20

# --- Domain constants --------------------------------------------------------
TRANSACTION_TYPES = ("income", "expense")

# Dictionary: category -> the transaction type it normally belongs to.
CATEGORIES = {
    "Salary/Allowance": "income",
    "Food": "expense",
    "Rent": "expense",
    "Transport": "expense",
    "Utilities": "expense",
    "Entertainment": "expense",
    "Other": "expense",
}
EXPENSE_CATEGORIES = [name for name, kind in CATEGORIES.items() if kind == "expense"]

# Nested dictionary (a tree) used for the 50/30/20 "needs vs wants" report.
# Leaves are category names; inner nodes are groups. analytics.group_totals()
# walks it recursively, so groups can be nested to any depth.
CATEGORY_TREE = {
    "All spending": {
        "Needs": {
            "Housing & bills": ["Rent", "Utilities"],
            "Daily living": ["Food", "Transport"],
        },
        "Wants": ["Entertainment", "Other"],
    },
}
# Recommended share of income for each top-level group (the 50/30/20 rule).
GROUP_TARGETS = {"Needs": 50, "Wants": 30}

# Special budget key used for the overall monthly spending limit.
OVERALL_BUDGET_KEY = "Overall"

# Budget warning thresholds (fractions of the limit).
WARNING_THRESHOLD = 0.80   # >= 80% spent  -> "warning"
OVER_THRESHOLD = 1.00      # >= 100% spent -> "over"

RECURRING_FREQUENCIES = ("monthly", "weekly")
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# --- Currencies (Frankfurter / European Central Bank list) --------------------
HOME_CURRENCY = "PHP"
# A set gives fast membership checks when validating a currency code.
SUPPORTED_CURRENCIES = {
    "PHP", "USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "CNY", "HKD", "IDR",
    "INR", "KRW", "MYR", "NZD", "SGD", "THB", "SEK", "NOK", "DKK",
}
FRANKFURTER_URL = env("FRANKFURTER_URL", "https://api.frankfurter.dev/v1")
QUICKCHART_URL = env("QUICKCHART_URL", "https://quickchart.io")
RATE_CACHE_SECONDS = 6 * 60 * 60     # rates change once a day; cache for 6 hours
API_TIMEOUT_SECONDS = 5
API_MAX_ATTEMPTS = 2

# --- Monthly report email (optional: Resend API or SMTP; falls back to HTML preview) ---
RESEND_API_KEY = env("RESEND_API_KEY", "")
REPORT_EMAIL_FROM = env("REPORT_EMAIL_FROM", "Budget Analyzer <onboarding@resend.dev>")
SMTP_HOST = env("SMTP_HOST", "")
SMTP_PORT = int(env("SMTP_PORT", "587"))
SMTP_USER = env("SMTP_USER", "")
SMTP_PASSWORD = env("SMTP_PASSWORD", "")

# CSV format shared by import and export.
CSV_COLUMNS = ["date", "type", "category", "amount", "note", "currency"]
CSV_REQUIRED_COLUMNS = ["date", "type", "category", "amount"]
DATE_FORMAT = "%Y-%m-%d"
