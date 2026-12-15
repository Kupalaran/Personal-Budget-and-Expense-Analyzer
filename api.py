"""RESTful JSON API under /api.

Syllabus topics: FUNCTIONS, DICTIONARIES, LISTS, EXCEPTIONS
* Resource URLs: /api/transactions, /api/transactions/<id>, /api/budgets/<category> ...
* JSON in, JSON out. Errors always look like {"error": "message"}; validation
  errors add {"fields": {field: message}}.
* Status codes: 200 OK, 201 Created, 204 No Content, 400 bad input, 401 not
  signed in, 403 not allowed, 404 not found, 409 conflict, 503 external API down.
* Sign in with POST /api/auth/login; the session cookie then works for every
  other endpoint (the same cookie the web pages use).
The full endpoint table is in README.md.
"""
from datetime import date

from flask import Blueprint, current_app, request, session, url_for

import config
import csv_utils
import db
import recurring
from app import build_monthly_report, current_user, dashboard_data, get_db, uid
from errors import AuthError, BudgetAppError, CurrencyServiceError, EmailServiceError
from pipeline import run_import
from services import auth, currency, report_email
from services.ledger import prepare_transaction
from validation import parse_amount, parse_currency, parse_email, parse_month

api_bp = Blueprint("api", __name__, url_prefix="/api")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def error(message, status=400, fields=None):
    body = {"error": message}
    if fields:
        body["fields"] = fields
    return body, status


def json_body():
    """The request's JSON object with every value as text (forms and JSON share validators)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    return {key: ("" if value is None else str(value)) for key, value in data.items()}


def validation_failed(errors):
    first = next(iter(errors.values()))
    return error(first, 400, errors)


def require_admin():
    if not current_user().can("manage_users"):
        return error("Administrators only.", 403)
    return None


def month_arg():
    """?month=YYYY-MM (default: this month). Returns (month, error_response)."""
    raw = request.args.get("month", "").strip() or date.today().strftime("%Y-%m")
    try:
        year, month_num = parse_month(raw)
    except ValueError as exc:
        return None, error(str(exc))
    return f"{year:04d}-{month_num:02d}", None


def transaction_json(row):
    return {key: row[key] for key in ("id", "date", "type", "category", "amount", "note", "currency",
                                      "original_amount", "recurring_id")}


# ---------------------------------------------------------------------------
# Health & auth
# ---------------------------------------------------------------------------
@api_bp.get("/health")
def health():
    return {"status": "ok"}


@api_bp.post("/auth/register")
def register():
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    user, errors = auth.register(get_db(), body)
    if errors:
        status = 409 if "already taken" in errors.get("username", "") else 400
        return error(next(iter(errors.values())), status, errors)
    session.clear()
    session["user_id"] = user.id
    return user.to_dict(), 201


@api_bp.post("/auth/login")
def login():
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    try:
        user = auth.authenticate(get_db(), body.get("username", ""), body.get("password", ""))
    except AuthError as exc:
        return error(str(exc), 401)
    session.clear()
    session["user_id"] = user.id
    return user.to_dict()


@api_bp.post("/auth/logout")
def logout():
    session.clear()
    return "", 204


@api_bp.get("/auth/me")
def me():
    return {**current_user().to_dict(), "permissions": sorted(current_user().permissions())}


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------
@api_bp.get("/transactions")
def list_transactions():
    month = request.args.get("month", "").strip()
    if month:
        try:
            year, month_num = parse_month(month)
        except ValueError as exc:
            return error(str(exc))
        month = f"{year:04d}-{month_num:02d}"
    category = request.args.get("category") or None
    type_ = request.args.get("type") or None
    if category and category not in config.CATEGORIES:
        return error(f"Unknown category '{category}'.")
    if type_ and type_ not in config.TRANSACTION_TYPES:
        return error("Type must be 'income' or 'expense'.")
    limit = request.args.get("limit", type=int) or 100
    offset = request.args.get("offset", type=int) or 0
    if not 1 <= limit <= 500 or offset < 0:
        return error("limit must be 1-500 and offset 0 or more.")
    rows = db.list_transactions(get_db(), uid(), month=month or None, category=category, type_=type_,
                                limit=limit, offset=offset)
    return {"items": [transaction_json(r) for r in rows], "count": len(rows), "limit": limit, "offset": offset}


@api_bp.post("/transactions")
def create_transaction():
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    clean, errors = prepare_transaction(body)
    if errors:
        return validation_failed(errors)
    conn = get_db()
    new_id = db.add_transaction(conn, uid(), clean)
    location = url_for("api.get_transaction", transaction_id=new_id)
    return transaction_json(db.get_transaction(conn, uid(), new_id)), 201, {"Location": location}


@api_bp.get("/transactions/<int:transaction_id>")
def get_transaction(transaction_id):
    row = db.get_transaction(get_db(), uid(), transaction_id)
    if row is None:
        return error("Transaction not found.", 404)
    return transaction_json(row)


@api_bp.put("/transactions/<int:transaction_id>")
def update_transaction(transaction_id):
    conn = get_db()
    if db.get_transaction(conn, uid(), transaction_id) is None:
        return error("Transaction not found.", 404)
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    clean, errors = prepare_transaction(body)
    if errors:
        return validation_failed(errors)
    db.update_transaction(conn, uid(), transaction_id, clean)
    return transaction_json(db.get_transaction(conn, uid(), transaction_id))


@api_bp.delete("/transactions/<int:transaction_id>")
def delete_transaction(transaction_id):
    if not db.delete_transaction(get_db(), uid(), transaction_id):
        return error("Transaction not found.", 404)
    return "", 204


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------
@api_bp.get("/budgets")
def list_budgets():
    month, problem = month_arg()
    if problem:
        return problem
    data = dashboard_data(get_db(), uid(), month)
    return {"month": month, "items": data["statuses"]}


@api_bp.put("/budgets/<path:category>")
def set_budget(category):
    allowed = [config.OVERALL_BUDGET_KEY] + config.EXPENSE_CATEGORIES
    if category not in allowed:
        return error(f"Budgets can be set for: {', '.join(allowed)}.", 400, {"category": "Unknown category."})
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    try:
        limit = parse_amount(body.get("limit"))
    except ValueError as exc:
        return error(str(exc), 400, {"limit": str(exc)})
    db.set_budget(get_db(), uid(), category, limit)
    return {"category": category, "limit": limit}


@api_bp.delete("/budgets/<path:category>")
def delete_budget(category):
    if not db.delete_budget(get_db(), uid(), category):
        return error("No budget for that category.", 404)
    return "", 204


# ---------------------------------------------------------------------------
# Recurring expenses
# ---------------------------------------------------------------------------
@api_bp.get("/recurring")
def list_recurring():
    return {"items": db.list_recurring(get_db(), uid())}


@api_bp.post("/recurring")
def create_recurring():
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    clean, errors = recurring.validate_recurring(body)
    if errors:
        return validation_failed(errors)
    conn = get_db()
    rule_id = db.add_recurring(conn, uid(), clean)
    return db.get_recurring(conn, uid(), rule_id), 201


@api_bp.delete("/recurring/<int:rule_id>")
def delete_recurring(rule_id):
    if not db.delete_recurring(get_db(), uid(), rule_id):
        return error("Recurring expense not found.", 404)
    return "", 204


@api_bp.post("/recurring/apply")
def apply_recurring():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return error("Send a JSON object body.")
    month = str(body.get("month") or date.today().strftime("%Y-%m"))
    try:
        year, month_num = parse_month(month)
    except ValueError as exc:
        return error(str(exc))
    created = recurring.apply_recurring(get_db(), uid(), year, month_num,
                                        include_upcoming=bool(body.get("include_upcoming")))
    return {"month": f"{year:04d}-{month_num:02d}", "created": created}


# ---------------------------------------------------------------------------
# Summary (what the dashboard shows)
# ---------------------------------------------------------------------------
@api_bp.get("/summary")
def summary():
    month, problem = month_arg()
    if problem:
        return problem
    data = dashboard_data(get_db(), uid(), month)
    return {
        "month": month,
        "totals": data["totals"],
        "by_category": data["breakdown"],
        "budgets": data["statuses"],
        "alerts": data["alerts"],
        "needs_wants": data["groups"]["shares"],
        "trend": data["summary"],
    }


@api_bp.get("/report/preview")
def report_preview():
    month, problem = month_arg()
    if problem:
        return problem
    report = build_monthly_report(get_db(), current_user(), month, currency_symbol=current_app.config["CURRENCY"])
    return {
        "month": report["month"],
        "month_name": report["month_name"],
        "chart_url": report["chart_url"],
        "chart_error": report["chart_error"],
        "subject": report["email"]["subject"],
        "html": report["email"]["html"],
        "text": report["email"]["text"],
        "delivery_mode": report["delivery_mode"],
    }


@api_bp.post("/report/email")
def send_report_email_api():
    body = json_body()
    if body is None:
        return error("Send a JSON object body.")
    raw_month = body.get("month", "").strip() or date.today().strftime("%Y-%m")
    try:
        year, month_num = parse_month(raw_month)
        month = f"{year:04d}-{month_num:02d}"
    except ValueError as exc:
        return error(str(exc), 400, {"month": str(exc)})
    try:
        recipient = parse_email(body.get("email"))
    except ValueError as exc:
        return error(str(exc), 400, {"email": str(exc)})

    report = build_monthly_report(get_db(), current_user(), month, currency_symbol=current_app.config["CURRENCY"])
    try:
        delivery = report_email.send_report_email(
            recipient, report["email"]["subject"], report["email"]["html"], report["email"]["text"],
            outbox_dir=current_app.config["REPORT_DIR"],
        )
    except EmailServiceError as exc:
        return error(str(exc), 503)
    return {
        "month": report["month"],
        "chart_url": report["chart_url"],
        "chart_error": report["chart_error"],
        "subject": report["email"]["subject"],
        "delivery": delivery,
    }


# ---------------------------------------------------------------------------
# Exchange rates (external API: Frankfurter, called from the server)
# ---------------------------------------------------------------------------
@api_bp.get("/rates")
def rates():
    try:
        base = parse_currency(request.args.get("base", "USD"))
    except ValueError as exc:
        return error(str(exc))
    try:
        data = currency.get_provider().get_rates(base)
    except CurrencyServiceError as exc:
        return error(str(exc), 503)
    wanted = sorted(config.SUPPORTED_CURRENCIES - {base})
    return {"base": base, "date": data["date"], "stale": data.get("stale", False),
            "rates": {code: data["rates"][code] for code in wanted if code in data["rates"]}}


@api_bp.get("/convert")
def convert():
    try:
        amount = parse_amount(request.args.get("amount"))
        source = parse_currency(request.args.get("from"))
        target = parse_currency(request.args.get("to", config.HOME_CURRENCY))
    except ValueError as exc:
        return error(str(exc))
    try:
        return currency.get_provider().convert(amount, source, target)
    except CurrencyServiceError as exc:
        return error(str(exc), 503)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
def _run_scope():
    """Admins may pass ?scope=all to see every user's runs."""
    if request.args.get("scope") == "all" and current_user().can("view_all_pipeline_runs"):
        return None
    return uid()


@api_bp.get("/pipeline/runs")
def list_pipeline_runs():
    limit = request.args.get("limit", type=int) or 20
    if not 1 <= limit <= 100:
        return error("limit must be 1-100.")
    return {"items": db.list_pipeline_runs(get_db(), user_id=_run_scope(), limit=limit)}


@api_bp.get("/pipeline/runs/<int:run_id>")
def get_pipeline_run(run_id):
    run = db.get_pipeline_run(get_db(), run_id, user_id=_run_scope())
    if run is None:
        return error("Pipeline run not found.", 404)
    return run


@api_bp.post("/pipeline/runs")
def create_pipeline_run():
    """Upload a CSV (multipart field 'file') or send {"sample": true} to import the sample file."""
    upload = request.files.get("file")
    if upload is not None and upload.filename:
        if not upload.filename.lower().endswith(".csv"):
            return error("Only .csv files are supported.")
        try:
            text = csv_utils.decode_upload(upload.read())
        except BudgetAppError as exc:
            return error(str(exc))
        result = run_import(get_db(), uid(), upload.filename, text=text,
                            report_dir=current_app.config["REPORT_DIR"])
    elif (request.get_json(silent=True) or {}).get("sample"):
        result = run_import(get_db(), uid(), "sample_transactions.csv", path=config.SAMPLE_CSV_PATH,
                            report_dir=current_app.config["REPORT_DIR"])
    else:
        return error("Upload a CSV in the 'file' field, or send {\"sample\": true}.")
    if result["status"] == "failed":
        return {"error": result["message"], "run": result}, 400
    return result, 201


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
@api_bp.get("/admin/users")
def admin_list_users():
    denied = require_admin()
    if denied:
        return denied
    role = request.args.get("role") or None
    if role and role not in config.ROLES:
        return error(f"role must be one of: {', '.join(config.ROLES)}.")
    limit = request.args.get("limit", type=int)
    offset = request.args.get("offset", type=int)
    limit = 50 if limit is None else limit
    offset = 0 if offset is None else offset
    if not 1 <= limit <= 100 or offset < 0:
        return error("limit must be 1-100 and offset 0 or more.")
    search = request.args.get("q") or None
    conn = get_db()
    total = db.count_filtered_users(conn, role=role, search=search)
    users = db.list_users(conn, role=role, search=search, limit=limit, offset=offset)
    return {"items": users, "count": len(users), "total": total, "limit": limit, "offset": offset}


@api_bp.put("/admin/users/<int:user_id>")
def admin_update_user(user_id):
    denied = require_admin()
    if denied:
        return denied
    conn = get_db()
    if db.get_user(conn, user_id) is None:
        return error("User not found.", 404)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("active"), bool):
        return error('Send {"active": true} or {"active": false}.', 400, {"active": "Must be true or false."})
    if user_id == uid() and not body["active"]:
        return error("You cannot disable your own account.", 409)
    db.set_user_active(conn, user_id, body["active"])
    return {k: v for k, v in db.get_user(conn, user_id).items() if k != "password_hash"}


@api_bp.delete("/admin/users/<int:user_id>")
def admin_delete_user(user_id):
    denied = require_admin()
    if denied:
        return denied
    if user_id == uid():
        return error("You cannot delete your own account.", 409)
    if not db.delete_user(get_db(), user_id):
        return error("User not found.", 404)
    return "", 204
