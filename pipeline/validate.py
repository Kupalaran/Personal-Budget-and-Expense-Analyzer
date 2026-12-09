"""Stage 2 - Validate: reject rows with wrong types, missing fields or out-of-range values.

Input: raw row dicts. Output: clean dicts (amount is a float, date is 'YYYY-MM-DD').
Each bad row raises ``RowValidationError``; the stage catches it, records the
reason with the line number and moves on to the next row.
"""
from datetime import date, timedelta

from errors import RowValidationError
from pipeline.base import PipelineStage
from validation import validate_transaction

EARLIEST_DATE = "2000-01-01"
MAX_DAYS_AHEAD = 366


def validate_record(line, raw, today=None):
    """Return the clean row or raise RowValidationError listing every problem."""
    clean, errors = validate_transaction(raw)
    if "date" not in errors:
        latest = ((today or date.today()) + timedelta(days=MAX_DAYS_AHEAD)).isoformat()
        if not EARLIEST_DATE <= clean["date"] <= latest:
            errors["date"] = f"Date {clean['date']} is out of range ({EARLIEST_DATE} to {latest})."
    if errors:
        raise RowValidationError(line, errors)
    return clean


class ValidateStage(PipelineStage):
    name = "Validate"
    description = "Check types, required fields and ranges; reject bad rows with a reason."

    def __init__(self, today=None):
        self.today = today

    def run(self, context):
        valid = []
        for record in context.records:
            try:
                clean = validate_record(record["line"], record["raw"], self.today)
            except RowValidationError as exc:
                reason = "; ".join(f"{field}: {msg}" for field, msg in exc.reasons.items())
                self.reject(context, exc.line, reason)
                continue
            valid.append({"line": record["line"], "data": clean})
        context.records = valid
        return f"{len(valid)} valid row(s)."
