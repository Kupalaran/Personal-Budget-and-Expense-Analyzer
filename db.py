"""SQLite data-access layer.

Syllabus topics: FUNCTIONS, DICTIONARIES, LISTS, EXCEPTIONS, FILE I/O
Every function receives an open ``sqlite3.Connection`` so the module has no
hidden global state and is easy to test with a temporary database file.
Every query uses ``?`` placeholders (never string joining) so user input can
never change the SQL (no SQL injection). Budget data is always filtered by
``user_id`` so one user can never read or change another user's records.
Low-level ``sqlite3.Error`` exceptions are converted to ``DatabaseError`` with a
message that is safe to show to the user.
"""
import os
import sqlite3

from config import OVERALL_BUDGET_KEY
from errors import DatabaseError, DuplicateUserError

__all__ = ["DatabaseError"]  # re-exported so callers can write db.DatabaseError

# Bump when the schema changes in a way old databases cannot be upgraded to.
SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    full_name      TEXT    NOT NULL DEFAULT '',
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin')),
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recurring (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT    NOT NULL,
    amount       REAL    NOT NULL CHECK (amount > 0),
    category     TEXT    NOT NULL,
    frequency    TEXT    NOT NULL CHECK (frequency IN ('monthly', 'weekly')),
    billing_day  INTEGER NOT NULL,
    start_date   TEXT    NOT NULL,
    active       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_recurring_user ON recurring(user_id);

CREATE TABLE IF NOT EXISTS transactions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date             TEXT    NOT NULL,
    type             TEXT    NOT NULL CHECK (type IN ('income', 'expense')),
    category         TEXT    NOT NULL,
    amount           REAL    NOT NULL CHECK (amount > 0),
    note             TEXT    NOT NULL DEFAULT '',
    currency         TEXT    NOT NULL DEFAULT 'PHP',
    original_amount  REAL,
    recurring_id     INTEGER REFERENCES recurring(id) ON DELETE SET NULL,
    created_at       TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_transactions_user_date ON transactions(user_id, date);
-- A recurring rule can only be logged once per due date: prevents duplicates.
CREATE UNIQUE INDEX IF NOT EXISTS ux_transactions_recurring_date
    ON transactions(recurring_id, date) WHERE recurring_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS budgets (
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category       TEXT    NOT NULL,
    monthly_limit  REAL    NOT NULL CHECK (monthly_limit > 0),
    PRIMARY KEY (user_id, category)
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER REFERENCES users(id) ON DELETE CASCADE,
    source       TEXT    NOT NULL,
    status       TEXT    NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    records_in   INTEGER NOT NULL DEFAULT 0,
    records_out  INTEGER NOT NULL DEFAULT 0,
    rejected     INTEGER NOT NULL DEFAULT 0,
    duration_ms  REAL    NOT NULL DEFAULT 0,
    message      TEXT    NOT NULL DEFAULT '',
    report_path  TEXT,
    started_at   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_pipeline_runs_user ON pipeline_runs(user_id);

CREATE TABLE IF NOT EXISTS pipeline_stage_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       INTEGER NOT NULL REFERENCES pipeline_runs(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    stage        TEXT    NOT NULL,
    status       TEXT    NOT NULL CHECK (status IN ('done', 'failed', 'skipped')),
    records_in   INTEGER NOT NULL DEFAULT 0,
    records_out  INTEGER NOT NULL DEFAULT 0,
    errors       INTEGER NOT NULL DEFAULT 0,
    duration_ms  REAL    NOT NULL DEFAULT 0,
    message      TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS pipeline_rejects (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER NOT NULL REFERENCES pipeline_runs(id) ON DELETE CASCADE,
    line    INTEGER,
    stage   TEXT    NOT NULL,
    reason  TEXT    NOT NULL
);
"""

# Tables from version 1 (single-user) that cannot be upgraded in place.
_OLD_TABLES = ("transactions", "recurring", "budgets")


# ---------------------------------------------------------------------------
# Connection & schema
# ---------------------------------------------------------------------------
def connect(path):
    """Open a connection, creating the parent folder if needed (file I/O)."""
    folder = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(folder, exist_ok=True)
        conn = sqlite3.connect(path)
    except (OSError, sqlite3.Error) as exc:
        raise DatabaseError(f"Could not open database at {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        # Write-ahead log: readers don't block the writer, and NORMAL sync makes
        # each commit cheap while staying safe against app crashes.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.Error:
        pass  # e.g. a read-only or network file system: keep SQLite's defaults
    return conn


def init_db(conn):
    """Create tables and indexes if they do not exist yet (safe to run every startup).

    A version-1 database (from before user accounts existed) has no ``user_id``
    columns, so its tables are dropped and recreated. Only demo data lived there.
    """
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < SCHEMA_VERSION:
            existing = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "users" not in existing:
                for table in _OLD_TABLES:
                    conn.execute(f"DROP TABLE IF EXISTS {table}")  # fixed names, not user input
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not initialise database schema: {exc}") from exc


def clear_all(conn):
    """Delete every row in every table (used by the full sample-data seed)."""
    try:
        conn.executescript(
            "DELETE FROM pipeline_rejects; DELETE FROM pipeline_stage_logs; DELETE FROM pipeline_runs;"
            "DELETE FROM transactions; DELETE FROM recurring; DELETE FROM budgets; DELETE FROM users;"
        )
        conn.commit()
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not clear data: {exc}") from exc


def clear_user_data(conn, user_id):
    """Delete one user's transactions, budgets and recurring rules (the account stays)."""
    try:
        for table in ("transactions", "recurring", "budgets"):
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        conn.commit()
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not clear data: {exc}") from exc


def _rows_to_dicts(rows):
    return [dict(row) for row in rows]


def table_counts(conn):
    """{table: number of rows} for the admin page and the README check."""
    tables = ("users", "transactions", "budgets", "recurring", "pipeline_runs", "pipeline_stage_logs")
    return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
def add_user(conn, username, full_name, password_hash, role="member", active=True, commit=True):
    try:
        cur = conn.execute(
            "INSERT INTO users (username, full_name, password_hash, role, active) VALUES (?, ?, ?, ?, ?)",
            (username, full_name, password_hash, role, 1 if active else 0),
        )
        if commit:
            conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc):
            raise DuplicateUserError(f"The username '{username}' is already taken.") from exc
        raise DatabaseError(f"User rejected by the database: {exc}") from exc
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not save user: {exc}") from exc


def get_user(conn, user_id):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_username(conn, username):
    row = conn.execute("SELECT * FROM users WHERE username = ?", ((username or "").strip(),)).fetchone()
    return dict(row) if row else None


def _user_filter_clause(role=None, search=None):
    clauses, params = [], []
    if role:
        clauses.append("u.role = ?")
        params.append(role)
    if search:
        clauses.append("(u.username LIKE ? OR u.full_name LIKE ?)")
        params.extend([f"%{search}%", f"%{search}%"])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def list_users(conn, role=None, search=None, limit=None, offset=None):
    """Users with how many transactions each has (no password hashes)."""
    where, params = _user_filter_clause(role=role, search=search)
    sql = ("SELECT u.id, u.username, u.full_name, u.role, u.active, u.created_at, "
           "(SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.id) AS transaction_count "
           "FROM users u" + where + " ORDER BY u.role, u.username COLLATE NOCASE")
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
        if offset:
            sql += " OFFSET ?"
            params.append(int(offset))
    return _rows_to_dicts(conn.execute(sql, params).fetchall())


def count_filtered_users(conn, role=None, search=None):
    """Count users matching optional role/search filters (for Admin pagination)."""
    where, params = _user_filter_clause(role=role, search=search)
    return conn.execute("SELECT COUNT(*) FROM users u" + where, params).fetchone()[0]


def count_users(conn, role=None):
    if role:
        return conn.execute("SELECT COUNT(*) FROM users WHERE role = ?", (role,)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def set_user_active(conn, user_id, active):
    try:
        cur = conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not update user: {exc}") from exc


def delete_user(conn, user_id):
    """Delete a user; their transactions, budgets and rules go with them (ON DELETE CASCADE)."""
    try:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not delete user: {exc}") from exc


# ---------------------------------------------------------------------------
# Transactions (always scoped to one user)
# ---------------------------------------------------------------------------
def add_transaction(conn, user_id, data, recurring_id=None, commit=True):
    """Insert one validated transaction dict for ``user_id`` and return its new id."""
    try:
        cur = conn.execute(
            "INSERT INTO transactions (user_id, date, type, category, amount, note, currency, "
            "original_amount, recurring_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, data["date"], data["type"], data["category"], float(data["amount"]),
             data.get("note", ""), data.get("currency") or "PHP", data.get("original_amount"),
             recurring_id),
        )
        if commit:
            conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError as exc:
        raise DatabaseError(f"Transaction rejected by the database: {exc}") from exc
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not save transaction: {exc}") from exc


def get_transaction(conn, user_id, transaction_id):
    row = conn.execute("SELECT * FROM transactions WHERE id = ? AND user_id = ?",
                       (transaction_id, user_id)).fetchone()
    return dict(row) if row else None


def update_transaction(conn, user_id, transaction_id, data):
    """Update one of the user's transactions. Returns True if a row was changed."""
    try:
        cur = conn.execute(
            "UPDATE transactions SET date = ?, type = ?, category = ?, amount = ?, note = ?, "
            "currency = ?, original_amount = ? WHERE id = ? AND user_id = ?",
            (data["date"], data["type"], data["category"], float(data["amount"]),
             data.get("note", ""), data.get("currency") or "PHP", data.get("original_amount"),
             transaction_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.IntegrityError as exc:
        # e.g. editing a recurring entry onto a date where that rule already has an entry
        raise DatabaseError(f"Update rejected by the database: {exc}") from exc
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not update transaction: {exc}") from exc


def delete_transaction(conn, user_id, transaction_id):
    try:
        cur = conn.execute("DELETE FROM transactions WHERE id = ? AND user_id = ?", (transaction_id, user_id))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not delete transaction: {exc}") from exc


def list_transactions(conn, user_id, month=None, category=None, type_=None, limit=None, offset=None):
    """Return the user's transactions (newest first) filtered by optional month
    'YYYY-MM', category and type. Filters are built from a list so only used ones apply."""
    clauses = ["user_id = ?"]
    params = [user_id]
    if month:
        clauses.append("substr(date, 1, 7) = ?")
        params.append(month)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if type_:
        clauses.append("type = ?")
        params.append(type_)

    sql = "SELECT * FROM transactions WHERE " + " AND ".join(clauses) + " ORDER BY date DESC, id DESC"
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
        if offset:
            sql += " OFFSET ?"
            params.append(int(offset))
    return _rows_to_dicts(conn.execute(sql, params).fetchall())


def list_months(conn, user_id):
    """Distinct months that have transactions, newest first."""
    rows = conn.execute(
        "SELECT DISTINCT substr(date, 1, 7) AS month FROM transactions WHERE user_id = ? ORDER BY month DESC",
        (user_id,),
    ).fetchall()
    return [row["month"] for row in rows]


def count_transactions(conn, user_id=None):
    if user_id is None:
        return conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM transactions WHERE user_id = ?", (user_id,)).fetchone()[0]


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------
def set_budget(conn, user_id, category, monthly_limit):
    """Insert or replace the user's monthly limit for a category (or 'Overall')."""
    try:
        conn.execute(
            "INSERT INTO budgets (user_id, category, monthly_limit) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id, category) DO UPDATE SET monthly_limit = excluded.monthly_limit",
            (user_id, category, float(monthly_limit)),
        )
        conn.commit()
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not save budget: {exc}") from exc


def delete_budget(conn, user_id, category):
    try:
        cur = conn.execute("DELETE FROM budgets WHERE user_id = ? AND category = ?", (user_id, category))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not delete budget: {exc}") from exc


def get_budgets(conn, user_id):
    """Return a dictionary {category: limit}. 'Overall' is sorted first."""
    rows = conn.execute("SELECT category, monthly_limit FROM budgets WHERE user_id = ?", (user_id,)).fetchall()
    budgets = {row["category"]: row["monthly_limit"] for row in rows}
    ordered = {}
    if OVERALL_BUDGET_KEY in budgets:
        ordered[OVERALL_BUDGET_KEY] = budgets.pop(OVERALL_BUDGET_KEY)
    for category in sorted(budgets):
        ordered[category] = budgets[category]
    return ordered


# ---------------------------------------------------------------------------
# Recurring rules
# ---------------------------------------------------------------------------
def add_recurring(conn, user_id, rule):
    try:
        cur = conn.execute(
            "INSERT INTO recurring (user_id, name, amount, category, frequency, billing_day, start_date, active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, rule["name"], float(rule["amount"]), rule["category"], rule["frequency"],
             int(rule["billing_day"]), rule["start_date"], int(rule.get("active", 1))),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not save recurring expense: {exc}") from exc


def get_recurring(conn, user_id, rule_id):
    row = conn.execute("SELECT * FROM recurring WHERE id = ? AND user_id = ?", (rule_id, user_id)).fetchone()
    return dict(row) if row else None


def list_recurring(conn, user_id, active_only=False):
    sql = "SELECT * FROM recurring WHERE user_id = ?"
    if active_only:
        sql += " AND active = 1"
    sql += " ORDER BY name COLLATE NOCASE"
    return _rows_to_dicts(conn.execute(sql, (user_id,)).fetchall())


def set_recurring_active(conn, user_id, rule_id, active):
    try:
        cur = conn.execute("UPDATE recurring SET active = ? WHERE id = ? AND user_id = ?",
                           (1 if active else 0, rule_id, user_id))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not update recurring expense: {exc}") from exc


def delete_recurring(conn, user_id, rule_id):
    try:
        cur = conn.execute("DELETE FROM recurring WHERE id = ? AND user_id = ?", (rule_id, user_id))
        conn.commit()
        return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not delete recurring expense: {exc}") from exc


def logged_recurring_dates(conn, rule_id, month):
    """Set of dates already logged for a rule within a month 'YYYY-MM'."""
    rows = conn.execute(
        "SELECT date FROM transactions WHERE recurring_id = ? AND substr(date, 1, 7) = ?",
        (rule_id, month),
    ).fetchall()
    return {row["date"] for row in rows}


# ---------------------------------------------------------------------------
# Pipeline run log
# ---------------------------------------------------------------------------
def save_pipeline_run(conn, user_id, summary, stages, rejects):
    """Store one pipeline run, its per-stage log and its rejected rows. Returns the run id."""
    try:
        cur = conn.execute(
            "INSERT INTO pipeline_runs (user_id, source, status, records_in, records_out, rejected, "
            "duration_ms, message, report_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, summary["source"], summary["status"], summary["records_in"], summary["records_out"],
             summary["rejected"], summary["duration_ms"], summary.get("message", ""), summary.get("report_path")),
        )
        run_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO pipeline_stage_logs (run_id, position, stage, status, records_in, records_out, "
            "errors, duration_ms, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(run_id, position, s["stage"], s["status"], s["records_in"], s["records_out"], s["errors"],
              s["duration_ms"], s.get("message", "")) for position, s in enumerate(stages, start=1)],
        )
        conn.executemany(
            "INSERT INTO pipeline_rejects (run_id, line, stage, reason) VALUES (?, ?, ?, ?)",
            [(run_id, r.get("line"), r["stage"], r["reason"]) for r in rejects],
        )
        conn.commit()
        return run_id
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Could not save the pipeline log: {exc}") from exc


def set_pipeline_report_path(conn, run_id, path):
    conn.execute("UPDATE pipeline_runs SET report_path = ? WHERE id = ?", (path, run_id))
    conn.commit()


def list_pipeline_runs(conn, user_id=None, limit=20):
    """Newest runs first. ``user_id=None`` lists everyone's runs (admins)."""
    sql = ("SELECT r.*, u.username FROM pipeline_runs r LEFT JOIN users u ON u.id = r.user_id")
    params = []
    if user_id is not None:
        sql += " WHERE r.user_id = ?"
        params.append(user_id)
    sql += " ORDER BY r.id DESC LIMIT ?"
    params.append(int(limit))
    return _rows_to_dicts(conn.execute(sql, params).fetchall())


def get_pipeline_run(conn, run_id, user_id=None):
    """A run with its 'stages' and 'rejects'. ``user_id`` limits it to that user's runs."""
    sql = "SELECT r.*, u.username FROM pipeline_runs r LEFT JOIN users u ON u.id = r.user_id WHERE r.id = ?"
    params = [run_id]
    if user_id is not None:
        sql += " AND r.user_id = ?"
        params.append(user_id)
    row = conn.execute(sql, params).fetchone()
    if row is None:
        return None
    run = dict(row)
    run["stages"] = _rows_to_dicts(conn.execute(
        "SELECT stage, status, records_in, records_out, errors, duration_ms, message "
        "FROM pipeline_stage_logs WHERE run_id = ? ORDER BY position", (run_id,)).fetchall())
    run["rejects"] = _rows_to_dicts(conn.execute(
        "SELECT line, stage, reason FROM pipeline_rejects WHERE run_id = ? ORDER BY line, id",
        (run_id,)).fetchall())
    return run
