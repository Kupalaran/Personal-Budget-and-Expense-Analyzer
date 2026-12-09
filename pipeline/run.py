"""Run the import pipeline from the command line.

    python -m pipeline.run                                  # sample file, asks for a username
    python -m pipeline.run --user member01                  # data/raw/sample_transactions.csv
    python -m pipeline.run --user member01 --file data/raw/malformed_transactions.csv
    python -m pipeline.run --user member01 --offline        # fixed sample rates, no internet

Syllabus topics: INPUT (input()), FUNCTIONS, MODULES, EXCEPTIONS
"""
import argparse
import os
import sys

# Allow "python pipeline/run.py" as well as "python -m pipeline.run".
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import db  # noqa: E402
from config import DATABASE_PATH, SAMPLE_CSV_PATH  # noqa: E402
from errors import BudgetAppError  # noqa: E402
from pipeline.runner import run_import  # noqa: E402
from services.currency import FixedRateProvider  # noqa: E402


def ask_username():
    """Ask on the terminal when --user was not given (basic INPUT)."""
    if not sys.stdin.isatty():
        raise SystemExit("Give --user USERNAME (no terminal to ask on).")
    username = input("Import into which user account? ").strip()
    if not username:
        raise SystemExit("No username given.")
    return username


def print_result(result):
    print(f"\nRun #{result['id']} on {result['source']}: {result['status'].upper()} - {result['message']}")
    print(f"{'Stage':<10}{'Status':<9}{'In':>5}{'Out':>5}{'Err':>5}{'ms':>9}  Message")
    for stage in result["stages"]:
        print(f"{stage['stage']:<10}{stage['status']:<9}{stage['records_in']:>5}{stage['records_out']:>5}"
              f"{stage['errors']:>5}{stage['duration_ms']:>9.1f}  {stage['message']}")
    if result["rejects"]:
        print("\nRejected rows:")
        for reject in result["rejects"]:
            print(f"  line {reject['line']}: [{reject['stage']}] {reject['reason']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import a transactions CSV through the processing pipeline.")
    parser.add_argument("--file", default=SAMPLE_CSV_PATH, help="CSV file to import (default: sample file)")
    parser.add_argument("--user", help="username that will own the imported rows")
    parser.add_argument("--db", default=DATABASE_PATH, help="SQLite database path")
    parser.add_argument("--offline", action="store_true", help="use fixed sample exchange rates")
    parser.add_argument("--no-report", action="store_true", help="do not write a JSON report file")
    args = parser.parse_args(argv)

    username = args.user or ask_username()
    conn = db.connect(args.db)
    try:
        db.init_db(conn)
        user = db.get_user_by_username(conn, username)
        if user is None:
            print(f"No user called '{username}'. Run 'python -m scripts.seed' or register first.")
            return 1
        result = run_import(conn, user["id"], os.path.basename(args.file), path=args.file,
                            rate_provider=FixedRateProvider() if args.offline else None,
                            write_report=not args.no_report)
    except BudgetAppError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        conn.close()
    print_result(result)
    return 0 if result["status"] != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
