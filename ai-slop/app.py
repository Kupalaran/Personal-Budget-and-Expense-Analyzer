"""Unreviewed single-prompt AI prototype ('AI slop') kept for Section 9 comparison.

NEVER deploy this file publicly. It demonstrates common flaws of accepting
first-pass AI-generated code without engineering review:
- Hard-coded secret key and no authentication or per-user isolation
- Generic purple-gradient hero with fake placeholder data and dead buttons
- Fixed-width desktop CSS that overflows on phones
- Missing server-side validation, error handling, and CSV duplicate/bad-row checks
"""
import csv
import io
import os
from flask import Flask, jsonify, render_template, request

app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), "templates"))
app.secret_key = "hardcoded-ai-slop-secret-key"

# Fake in-memory placeholder records instead of a real per-user database.
FAKE_TRANSACTIONS = [
    {"id": 1, "date": "2026-12-01", "type": "income", "category": "Salary", "amount": 5000.00, "note": "Monthly Paycheck"},
    {"id": 2, "date": "2026-12-02", "type": "expense", "category": "Food", "amount": 45.50, "note": "Coffee & Lunch"},
    {"id": 3, "date": "2026-12-03", "type": "expense", "category": "Shopping", "amount": 120.00, "note": "Online Order"},
]


def clean_transactions(rows):
    """Naive single-prompt CSV cleaner: accepts bad values and duplicates without checking."""
    cleaned = []
    for row in rows:
        cleaned.append({
            "date": row.get("date", ""),
            "type": row.get("type", "expense"),
            "category": row.get("category", "Other"),
            "amount": row.get("amount", 0),
            "note": row.get("note", ""),
        })
    return cleaned


@app.route("/")
def dashboard():
    return render_template("dashboard.html", transactions=FAKE_TRANSACTIONS)


@app.route("/import", methods=["POST"])
def import_csv():
    upload = request.files.get("file")
    text = upload.read().decode("utf-8") if upload else ""
    rows = list(csv.DictReader(io.StringIO(text)))
    cleaned = clean_transactions(rows)
    FAKE_TRANSACTIONS.extend(cleaned)
    return jsonify({"imported": len(cleaned), "status": "ok"})


@app.route("/api/transactions", methods=["GET", "POST"])
def api_transactions():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        FAKE_TRANSACTIONS.append(data)
        return jsonify(data), 200
    return jsonify({"items": FAKE_TRANSACTIONS})


if __name__ == "__main__":
    app.run(debug=True, port=5050)
