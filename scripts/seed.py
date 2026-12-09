"""Sample data: 20 members, 20 admins and six months of made-up budget data each.

    python -m scripts.seed                 # replace everything in the database
    python -m scripts.seed --users 5       # fewer users (faster, for testing)

Every sample account uses the test password in config.DEMO_PASSWORD
(default "Budget2026!"). Names are invented; no real personal data is used.
Passwords are stored hashed. The random generator is seeded, so the data looks
the same every time. One pipeline run per user imports data/raw/sample_transactions.csv
with fixed sample exchange rates, so seeding never needs the internet.

Syllabus topics: LOOPS, LISTS, TUPLES, DICTIONARIES, ARITHMETIC (% //), FILE I/O
"""
import argparse
import os
import random
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import db  # noqa: E402
import recurring  # noqa: E402
from analytics import last_n_months  # noqa: E402
from config import (DATABASE_PATH, DEMO_PASSWORD, OVERALL_BUDGET_KEY, SAMPLE_CSV_PATH,  # noqa: E402
                    SAMPLE_USERS_PER_ROLE)
from models import User  # noqa: E402
from pipeline.runner import run_import  # noqa: E402
from services.currency import FixedRateProvider  # noqa: E402

FIRST_NAMES = ["Andrea", "Benjo", "Carla", "Dindo", "Elisa", "Ferdie", "Gwen", "Hector", "Isay", "Jomar",
               "Kristel", "Lito", "Maricel", "Nonoy", "Ofelia", "Paolo", "Queenie", "Rommel", "Sheila", "Tonyo"]
LAST_NAMES = ["Abella", "Bautista", "Cabrera", "Dimaculangan", "Estrella", "Florendo", "Galvez", "Hernandez",
              "Ilagan", "Jacinto", "Lacson", "Macaraeg", "Nepomuceno", "Ocampo", "Pangilinan", "Quiambao",
              "Rosales", "Sison", "Tolentino", "Villareal"]

DEMO_BUDGETS = {
    OVERALL_BUDGET_KEY: 14000,
    "Food": 4500,
    "Transport": 1500,
    "Entertainment": 1200,
    "Utilities": 1800,
}

DEMO_RECURRING = [
    {"name": "Boarding house rent", "amount": 4500, "category": "Rent", "frequency": "monthly", "billing_day": 5},
    {"name": "Phone & data plan", "amount": 599, "category": "Utilities", "frequency": "monthly", "billing_day": 18},
    {"name": "Music streaming", "amount": 169, "category": "Entertainment", "frequency": "monthly", "billing_day": 25},
    {"name": "Transit card top-up", "amount": 200, "category": "Transport", "frequency": "weekly", "billing_day": 0},
]

# (category, note, low, high, times per month)
DEMO_SPENDING = [
    ("Food", "Groceries", 350, 900, 4),
    ("Food", "Lunch / snacks", 80, 220, 12),
    ("Transport", "Jeepney / tricycle", 20, 80, 8),
    ("Entertainment", "Movies / games", 150, 450, 2),
    ("Utilities", "Electricity share", 400, 700, 1),
    ("Other", "School supplies", 100, 400, 1),
]

# Spending/income multipliers so sample users differ (tuple: fixed lookup table).
LIFESTYLE_SCALES = (1.0, 1.05, 0.9, 1.1, 0.95, 1.15, 0.85)

# Months already covered by data/raw/sample_transactions.csv (imported by the pipeline).
CSV_MONTHS = {"2026-11"}


def sample_people(count, offset=0):
    """Made-up full names; each role gets a different mix of first and last names."""
    people = []
    for index in range(count):
        first = FIRST_NAMES[(index + offset) % len(FIRST_NAMES)]
        last = LAST_NAMES[(index * 7 + offset) % len(LAST_NAMES)]
        people.append(f"{first} {last}")
    return people


def seed_user_data(conn, user_id, today=None, months=6, rng_seed=42, skip_months=()):
    """Replace one user's budgets, recurring bills and transactions with sample data.

    ``rng_seed`` makes each user's numbers different but repeatable. Months in
    ``skip_months`` get only their recurring bills (the CSV import fills them).
    Returns the user's transaction count.
    """
    today = today or date.today()
    rng = random.Random(rng_seed)
    db.clear_user_data(conn, user_id)
    scale = LIFESTYLE_SCALES[(rng_seed - 42) % len(LIFESTYLE_SCALES)]   # seed 42 -> 1.0

    for category, limit in DEMO_BUDGETS.items():
        db.set_budget(conn, user_id, category, round(limit * scale, -1))

    month_keys = last_n_months(today.strftime("%Y-%m"), months)
    first_month = month_keys[0] + "-01"
    for rule in DEMO_RECURRING:
        db.add_recurring(conn, user_id, {**rule, "start_date": first_month})

    for index, month_key in enumerate(month_keys):
        year, month = int(month_key[:4]), int(month_key[5:])
        is_current = month_key == today.strftime("%Y-%m")
        last_day = today.day if is_current else 28

        if month_key not in skip_months:
            # Income: allowance/salary twice a month
            for day in (1, 15):
                if day <= last_day:
                    db.add_transaction(conn, user_id, {
                        "date": f"{month_key}-{day:02d}", "type": "income",
                        "category": "Salary/Allowance", "amount": round((7500 + 250 * (index % 3)) * scale, 2),
                        "note": "Allowance / part-time pay"}, commit=False)

            # Variable spending; the current month runs "hot" to show budget warnings
            multiplier = 1.25 if is_current else 1.0
            for category, note, low, high, times in DEMO_SPENDING:
                for _ in range(times):
                    day = rng.randint(1, max(1, last_day))
                    amount = round(rng.uniform(low, high) * multiplier * scale, 2)
                    db.add_transaction(conn, user_id, {"date": f"{month_key}-{day:02d}", "type": "expense",
                                                       "category": category, "amount": amount, "note": note},
                                       commit=False)
            conn.commit()

        # Past months: recurring bills were all logged. Current month is left
        # pending so the "log recurring expenses" prompt is visible.
        if not is_current:
            recurring.apply_recurring(conn, user_id, year, month, today=today, include_upcoming=True)

    return db.count_transactions(conn, user_id)


def seed_demo_data(conn, user_id, today=None):
    """The "Load demo data" button: sample data for the signed-in user only."""
    return seed_user_data(conn, user_id, today=today, rng_seed=42)


def seed_all(conn, users_per_role=SAMPLE_USERS_PER_ROLE, today=None, password=DEMO_PASSWORD,
             run_pipeline=True, report_dir=None):
    """Wipe the database and create sample users of every role with data.

    Returns {"users": n, "transactions": n, "pipeline_runs": n}.
    """
    db.clear_all(conn)
    password_hash = User.hash_password(password)   # hashing is slow on purpose: do it once
    users = []
    for role, prefix, offset in (("member", "member", 0), ("admin", "admin", 3)):
        for number, full_name in enumerate(sample_people(users_per_role, offset), start=1):
            username = f"{prefix}{number:02d}"
            user_id = db.add_user(conn, username, full_name, password_hash, role=role, commit=False)
            users.append((user_id, username))
    conn.commit()

    runs = 0
    rates = FixedRateProvider()
    for position, (user_id, username) in enumerate(users):
        seed_user_data(conn, user_id, today=today, rng_seed=42 + position,
                       skip_months=CSV_MONTHS if run_pipeline else ())
        if run_pipeline:
            run_import(conn, user_id, os.path.basename(SAMPLE_CSV_PATH), path=SAMPLE_CSV_PATH,
                       rate_provider=rates, write_report=False, report_dir=report_dir)
            runs += 1
    return {"users": len(users), "transactions": db.count_transactions(conn), "pipeline_runs": runs}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fill the database with sample users and data.")
    parser.add_argument("--db", default=DATABASE_PATH, help="SQLite database path")
    parser.add_argument("--users", type=int, default=SAMPLE_USERS_PER_ROLE, help="users per role (default 20)")
    args = parser.parse_args(argv)

    conn = db.connect(args.db)
    try:
        db.init_db(conn)
        result = seed_all(conn, users_per_role=args.users)
        counts = db.table_counts(conn)
    finally:
        conn.close()
    print(f"Seeded {args.db}")
    for table, count in counts.items():
        print(f"  {table:<20} {count:>6}")
    print(f"Sample logins: member01 / admin01 (password: {DEMO_PASSWORD}) - test accounts only.")
    return result


if __name__ == "__main__":
    main()
