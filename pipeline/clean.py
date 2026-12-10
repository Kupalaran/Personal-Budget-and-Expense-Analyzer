"""Stage 3 - Clean: fill blanks and remove duplicates.

Input: valid rows. Output: rows that are not already in the file or the database.
Duplicates are found with a set of fingerprint tuples:
(date, type, category, currency, amount in that currency, note).
"""
import db
from pipeline.base import PipelineStage


def fingerprint(row):
    """Tuple that identifies a transaction. Works for new rows and stored rows."""
    currency = row.get("currency") or "PHP"
    if currency != "PHP" and row.get("original_amount") is not None:
        amount = row["original_amount"]      # stored foreign row: compare the original amount
    else:
        amount = row["amount"]
    return (row["date"], row["type"], row["category"], currency, round(float(amount), 2),
            (row.get("note") or "").strip().lower())


class CleanStage(PipelineStage):
    name = "Clean"
    description = "Fill missing notes, drop duplicate rows (sets of fingerprints)."

    def run(self, context):
        existing = {fingerprint(row) for row in db.list_transactions(context.conn, context.user_id)}
        seen = set()
        kept = []
        for record in context.records:
            data = record["data"]
            if not data["note"]:
                data["note"] = f"Imported {data['category'].lower()}"   # fill missing value
            key = fingerprint(data)
            if key in existing:
                self.reject(context, record["line"], "Duplicate: this transaction is already saved.")
                continue
            if key in seen:
                self.reject(context, record["line"], "Duplicate: the same row appears earlier in the file.")
                continue
            seen.add(key)
            kept.append(record)
        context.records = kept
        return f"{len(kept)} unique row(s)."
