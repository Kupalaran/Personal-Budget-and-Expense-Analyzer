"""CSV reading and writing.

Syllabus topics: FILE I/O, EXCEPTIONS, LOOPS, DICTIONARIES, TUPLES, FUNCTIONS
Format (header row required, column order does not matter, extra columns ignored):

    date,type,category,amount,note,currency
    2026-12-01,income,Salary/Allowance,15000,December allowance,PHP
    2026-12-02,expense,Food,12.50,Lunch in Singapore,SGD

``note`` and ``currency`` are optional (blank currency means pesos).
Whole-file problems (empty file, wrong encoding, missing columns) raise
``CSVImportError``. Field-level checks happen in the pipeline's Validate stage.
"""
import csv
import io

from config import CSV_COLUMNS, CSV_REQUIRED_COLUMNS
from errors import CSVImportError

__all__ = ["CSVImportError", "decode_upload", "read_csv_rows", "read_text_file",
           "transactions_to_csv_string", "write_transactions_csv"]

MAX_REPORTED_ERRORS = 50


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def _write_rows(handle, rows):
    writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({
            "date": row["date"],
            "type": row["type"],
            "category": row["category"],
            "amount": f"{float(row['amount']):.2f}",   # always pesos: what was stored
            "note": row.get("note") or "",
            "currency": "PHP",
        })


def transactions_to_csv_string(rows):
    """Serialise transaction dicts to CSV text (for HTTP downloads)."""
    buffer = io.StringIO(newline="")
    _write_rows(buffer, rows)
    return buffer.getvalue()


def write_transactions_csv(rows, path):
    """Write transactions to a CSV file on disk. Returns the number of rows written."""
    try:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            _write_rows(handle, rows)
    except OSError as exc:
        raise CSVImportError(f"Could not write CSV file '{path}': {exc}") from exc
    return len(rows)


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
def decode_upload(raw_bytes):
    """Decode uploaded bytes as UTF-8 (with or without Excel's BOM)."""
    if not raw_bytes:
        raise CSVImportError("The file is empty.")
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CSVImportError("The file is not valid UTF-8 text. Save it as 'CSV UTF-8' and try again.") from None


def read_text_file(path):
    """Read a CSV file from disk as text."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        raise CSVImportError(f"File not found: {path}") from None
    except OSError as exc:
        raise CSVImportError(f"Could not read '{path}': {exc}") from exc
    return decode_upload(raw)


def read_csv_rows(text):
    """Split CSV text into raw rows.

    Returns ``{"rows": [(line, {column: text})], "errors": [{"line", "message"}],
    "total_rows": n}``. Rows with too many or too few values go to ``errors``.
    Values are not checked here; the Validate stage does that.
    """
    if not text or not text.strip():
        raise CSVImportError("The file is empty.")

    reader = csv.DictReader(io.StringIO(text, newline=""))
    try:
        header = reader.fieldnames
    except csv.Error as exc:
        raise CSVImportError(f"Could not read the CSV header: {exc}") from exc
    if not header:
        raise CSVImportError("The file has no header row.")

    # Normalise headers: ' Amount ' -> 'amount'
    normalised = [(name or "").strip().lower() for name in header]
    missing = [col for col in CSV_REQUIRED_COLUMNS if col not in normalised]
    if missing:
        raise CSVImportError(
            "Missing required column(s): " + ", ".join(missing)
            + ". Expected header: " + ",".join(CSV_COLUMNS)
        )
    reader.fieldnames = normalised

    rows, errors = [], []
    total = 0
    try:
        for row in reader:
            total += 1
            line = reader.line_num  # physical line number in the file
            if None in row:  # more values than header columns
                errors.append({"line": line, "message": "Too many values in this row."})
                continue
            if any(row.get(col) is None for col in CSV_REQUIRED_COLUMNS):
                errors.append({"line": line, "message": "Row is missing values."})
                continue
            rows.append((line, row))
    except csv.Error as exc:
        raise CSVImportError(f"Malformed CSV near line {reader.line_num}: {exc}") from exc

    if total == 0:
        raise CSVImportError("The file has a header but no data rows.")
    return {"rows": rows, "errors": errors, "total_rows": total}
