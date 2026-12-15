"""Personal Budget and Expense Analyzer - Flask web application.

Run locally:   flask --app app run --debug        (or: python app.py)
Production:    gunicorn "app:create_app()"

Pages live in this file; the JSON REST API is the blueprint in api.py.
Every page except sign-in, sign-up, /healthz and /architecture needs a signed-in
user, and every query is limited to that user's own records.
"""
import os
from datetime import date
from functools import wraps

import click
from flask import (Flask, Response, abort, flash, g, redirect, render_template, request,
                   session, url_for)

import analytics
import config
import csv_utils
import db
import recurring
from errors import AuthError, BudgetAppError, DatabaseError, EmailServiceError, QuickChartServiceError
from pipeline import run_import
from pipeline.diagram import PIPELINE_MERMAID, STAGES
from scripts import seed
from services import auth, quickchart, report_email
from services.ledger import prepare_transaction
from validation import parse_amount, parse_email, parse_month

# Endpoints anyone can open without signing in.
PUBLIC_ENDPOINTS = {"login", "register", "healthz", "static", "architecture", "compare",
                    "api.login", "api.register", "api.health"}


def create_app(test_config=None):
    """Application factory: tests pass their own config (e.g. a temp database)."""
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=config.SECRET_KEY,
        DATABASE=config.DATABASE_PATH,
        MAX_CONTENT_LENGTH=config.MAX_UPLOAD_BYTES,
        SEED_DEMO=config.SEED_DEMO_ON_START,
        CURRENCY=config.CURRENCY_SYMBOL,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        REPORT_DIR=config.DATA_PROCESSED_DIR,
    )
    if test_config:
        app.config.update(test_config)

    # Create schema on startup (and fill an empty database with sample data if asked).
    conn = db.connect(app.config["DATABASE"])
    try:
        db.init_db(conn)
        if app.config["SEED_DEMO"] and db.count_users(conn) == 0:
            seed.seed_all(conn, users_per_role=app.config.get("SEED_USERS_PER_ROLE", config.SAMPLE_USERS_PER_ROLE))
    finally:
        conn.close()

    register_helpers(app)
    register_routes(app)
    register_cli(app)

    from api import api_bp  # imported here: api.py imports helpers from this module
    app.register_blueprint(api_bp)
    return app


# ---------------------------------------------------------------------------
# Request-scoped database connection, signed-in user & template helpers
# ---------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        from flask import current_app
        g.db = db.connect(current_app.config["DATABASE"])
    return g.db


def current_user():
    return g.get("user")


def uid():
    """Id of the signed-in user (every data query is filtered by it)."""
    return g.user.id


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user().can("manage_users"):
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def register_helpers(app):
    @app.before_request
    def load_signed_in_user():
        g.user = None
        user_id = session.get("user_id")
        if user_id:
            user = auth.load_user(get_db(), user_id)
            if user is not None and user.is_active:
                g.user = user
            else:
                session.clear()  # deleted or disabled while signed in
        if g.user is None and request.endpoint not in PUBLIC_ENDPOINTS and request.endpoint is not None:
            if request.path.startswith("/api/"):
                return {"error": "Sign in first."}, 401
            return redirect(url_for("login", next=request.full_path if request.method == "GET" else None))
        return None

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.template_filter("money")
    def money(value):
        try:
            amount = float(value)
        except (TypeError, ValueError):
            return value
        sign = "-" if amount < 0 else ""
        return f"{sign}{app.config['CURRENCY']}{abs(amount):,.2f}"

    @app.template_filter("month_label")
    def month_label(value):
        try:
            year, month = parse_month(value)
        except ValueError:
            return value
        return date(year, month, 1).strftime("%B %Y")

    @app.context_processor
    def inject_globals():
        return {
            "CATEGORIES": list(config.CATEGORIES),
            "EXPENSE_CATEGORIES": config.EXPENSE_CATEGORIES,
            "TRANSACTION_TYPES": config.TRANSACTION_TYPES,
            "OVERALL_BUDGET_KEY": config.OVERALL_BUDGET_KEY,
            "WEEKDAY_NAMES": config.WEEKDAY_NAMES,
            "CURRENCIES": [config.HOME_CURRENCY] + sorted(config.SUPPORTED_CURRENCIES - {config.HOME_CURRENCY}),
            "today": date.today().isoformat(),
            "current_month": date.today().strftime("%Y-%m"),
            "user": current_user(),
        }

    @app.errorhandler(DatabaseError)
    def database_error(exc):
        if request.path.startswith("/api/"):
            return {"error": f"Database problem: {exc}"}, 500
        flash(f"Database problem: {exc}", "error")
        return redirect(request.referrer or url_for("dashboard"))

    @app.errorhandler(413)
    def too_large(_exc):
        message = f"File too large. The limit is {config.MAX_UPLOAD_BYTES // 1024 ** 2} MB."
        if request.path.startswith("/api/"):
            return {"error": message}, 413
        flash(message, "error")
        return redirect(url_for("import_csv"))

    @app.errorhandler(403)
    def forbidden(_exc):
        if request.path.startswith("/api/"):
            return {"error": "You do not have permission to do that."}, 403
        return render_template("error.html", message="You do not have permission to open that page."), 403

    @app.errorhandler(404)
    def not_found(_exc):
        if request.path.startswith("/api/"):
            return {"error": "Not found."}, 404
        return render_template("error.html", message="That page or item does not exist."), 404

    @app.errorhandler(405)
    def method_not_allowed(_exc):
        if request.path.startswith("/api/"):
            return {"error": f"Method {request.method} is not allowed here."}, 405
        return render_template("error.html", message="That action is not allowed here."), 405

    @app.errorhandler(500)
    def server_error(_exc):
        if request.path.startswith("/api/"):
            return {"error": "Something went wrong on the server."}, 500
        return render_template("error.html", message="Something went wrong on our side. Please try again."), 500


def selected_month(default_today=True):
    """Read ?month=YYYY-MM from the query string; fall back to the current month."""
    raw = request.args.get("month", "").strip()
    if raw:
        try:
            year, month = parse_month(raw)
            return f"{year:04d}-{month:02d}"
        except ValueError:
            flash(f"Ignored invalid month '{raw}'.", "error")
    return date.today().strftime("%Y-%m") if default_today else ""


def transaction_filters():
    """Validated filters for the list and export pages."""
    month = selected_month(default_today=False)
    category = request.args.get("category", "").strip()
    type_ = request.args.get("type", "").strip()
    if category not in config.CATEGORIES:
        category = ""
    if type_ not in config.TRANSACTION_TYPES:
        type_ = ""
    return {"month": month, "category": category, "type": type_}


def safe_next(target):
    """Only follow local redirect targets (blocks open redirects to other sites)."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("dashboard")


def dashboard_data(conn, user_id, month):
    """Everything the dashboard and GET /api/summary show for one month."""
    df = analytics.transactions_to_dataframe(db.list_transactions(conn, user_id))
    totals = analytics.month_totals(df, month)
    breakdown = analytics.category_breakdown(df, month)
    statuses = analytics.budget_status(breakdown, db.get_budgets(conn, user_id))
    summary = analytics.monthly_summary(df, analytics.last_n_months(month, 6))
    return {
        "df": df, "totals": totals, "breakdown": breakdown, "statuses": statuses,
        "alerts": analytics.budget_alerts(statuses), "summary": summary,
        "groups": analytics.needs_wants_report(breakdown, totals["income"]),
    }


def build_monthly_report(conn, user, month, currency_symbol=None):
    """Build a monthly summary + QuickChart URL + rendered email payload."""
    currency = currency_symbol or config.CURRENCY_SYMBOL
    year, month_num = parse_month(month)
    month_name = date(year, month_num, 1).strftime("%B %Y")
    data = dashboard_data(conn, user.id, month)
    chart_url, chart_error = None, None
    try:
        chart_url = quickchart.create_spending_chart_url(data["breakdown"], month_name, currency=currency)
    except QuickChartServiceError as exc:
        chart_error = str(exc)
    email = report_email.render_monthly_report_email(
        user, month, month_name, data, chart_url=chart_url, chart_error=chart_error, currency=currency,
    )
    return {
        "month": month,
        "month_name": month_name,
        "data": data,
        "chart_url": chart_url,
        "chart_error": chart_error,
        "email": email,
        "delivery_mode": report_email.delivery_mode(),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def register_routes(app):
    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    # ----- Accounts ---------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user():
            return redirect(url_for("dashboard"))
        username = ""
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            try:
                user = auth.authenticate(get_db(), username, request.form.get("password", ""))
            except AuthError as exc:
                flash(str(exc), "error")
                return render_template("login.html", username=username), 401
            session.clear()
            session["user_id"] = user.id
            flash(f"Welcome back, {user.display_name()}!", "success")
            return redirect(safe_next(request.args.get("next")))
        return render_template("login.html", username=username)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user():
            return redirect(url_for("dashboard"))
        form, errors = {"username": "", "full_name": ""}, {}
        if request.method == "POST":
            form = request.form.to_dict()
            user, errors = auth.register(get_db(), form)
            if user:
                session.clear()
                session["user_id"] = user.id
                flash("Account created. Add your first transaction or load demo data to explore.", "success")
                return redirect(url_for("dashboard"))
            flash("Please fix the highlighted fields.", "error")
        return render_template("register.html", form=form, errors=errors), (400 if errors else 200)

    @app.post("/logout")
    def logout():
        session.clear()
        flash("You are signed out.", "info")
        return redirect(url_for("login"))

    # ----- Dashboard -------------------------------------------------------
    @app.get("/")
    def dashboard():
        conn = get_db()
        month = selected_month()
        year, month_num = parse_month(month)
        currency = app.config["CURRENCY"]
        data = dashboard_data(conn, uid(), month)

        charts = {}
        for name, png in (("category", analytics.category_chart(data["breakdown"], currency)),
                          ("trend", analytics.trend_chart(data["summary"], currency))):
            charts[name] = analytics.png_to_data_uri(png) if png else None

        months = db.list_months(conn, uid())
        if month not in months:
            months = sorted(set(months) | {month}, reverse=True)

        return render_template(
            "dashboard.html",
            month=month, months=months, totals=data["totals"], breakdown=data["breakdown"],
            statuses=data["statuses"], alerts=data["alerts"], charts=charts, summary=data["summary"],
            groups=data["groups"],
            pending=recurring.pending_recurring(conn, uid(), year, month_num),
            recent=db.list_transactions(conn, uid(), month=month, limit=6),
            has_data=db.count_transactions(conn, uid()) > 0,
        )

    # ----- Transactions CRUD ------------------------------------------------
    @app.get("/transactions")
    def transactions():
        conn = get_db()
        filters = transaction_filters()
        rows = db.list_transactions(conn, uid(), month=filters["month"] or None,
                                    category=filters["category"] or None, type_=filters["type"] or None)
        df = analytics.transactions_to_dataframe(rows)
        income = float(df.loc[df["type"] == "income", "amount"].sum())
        expense = float(df.loc[df["type"] == "expense", "amount"].sum())
        return render_template(
            "transactions.html", rows=rows, filters=filters, months=db.list_months(conn, uid()),
            income=income, expense=expense,
            by_category=analytics.category_breakdown(df),
            by_category_income=analytics.category_breakdown(df, type_="income"),
            category_table=analytics.category_month_table(df),
        )

    @app.route("/transactions/new", methods=["GET", "POST"])
    def new_transaction():
        form = {"date": date.today().isoformat(), "type": request.args.get("type", "expense"),
                "category": "", "amount": "", "note": "", "currency": config.HOME_CURRENCY}
        errors = {}
        if request.method == "POST":
            form = request.form.to_dict()
            clean, errors = prepare_transaction(form)
            if not errors:
                db.add_transaction(get_db(), uid(), clean)
                flash("Transaction added.", "success")
                if request.form.get("add_another"):
                    return redirect(url_for("new_transaction", type=clean["type"]))
                return redirect(url_for("dashboard", month=clean["date"][:7]))
            flash("Please fix the highlighted fields.", "error")
        return render_template("transaction_form.html", form=form, errors=errors, editing=False), \
            (400 if errors else 200)

    @app.route("/transactions/<int:transaction_id>/edit", methods=["GET", "POST"])
    def edit_transaction(transaction_id):
        conn = get_db()
        existing = db.get_transaction(conn, uid(), transaction_id)
        if existing is None:
            abort(404)
        form = {key: existing[key] for key in ("date", "type", "category", "amount", "note", "currency")}
        if existing["original_amount"] is not None:
            form["amount"] = existing["original_amount"]   # edit in the currency it was entered in
        errors = {}
        if request.method == "POST":
            form = request.form.to_dict()
            clean, errors = prepare_transaction(form)
            if not errors:
                db.update_transaction(conn, uid(), transaction_id, clean)
                flash("Transaction updated.", "success")
                return redirect(url_for("transactions", month=clean["date"][:7]))
            flash("Please fix the highlighted fields.", "error")
        return render_template("transaction_form.html", form=form, errors=errors, editing=True,
                               transaction_id=transaction_id), (400 if errors else 200)

    @app.post("/transactions/<int:transaction_id>/delete")
    def delete_transaction(transaction_id):
        if not db.delete_transaction(get_db(), uid(), transaction_id):
            abort(404)
        flash("Transaction deleted.", "success")
        return redirect(request.referrer or url_for("transactions"))

    # ----- Budgets ----------------------------------------------------------
    @app.route("/budgets", methods=["GET", "POST"])
    def budgets():
        conn = get_db()
        if request.method == "POST":
            category = request.form.get("category", "")
            allowed = [config.OVERALL_BUDGET_KEY] + config.EXPENSE_CATEGORIES
            try:
                if category not in allowed:
                    raise ValueError("Choose a valid category.")
                limit = parse_amount(request.form.get("limit"))
            except ValueError as exc:
                flash(str(exc), "error")
            else:
                db.set_budget(conn, uid(), category, limit)
                flash(f"Budget for {category} set to {app.jinja_env.filters['money'](limit)}.", "success")
            return redirect(url_for("budgets"))

        month = date.today().strftime("%Y-%m")
        df = analytics.transactions_to_dataframe(db.list_transactions(conn, uid(), month=month))
        statuses = analytics.budget_status(analytics.category_breakdown(df, month), db.get_budgets(conn, uid()))
        return render_template("budgets.html", statuses=statuses, month=month,
                               warning_pct=int(config.WARNING_THRESHOLD * 100))

    @app.post("/budgets/<path:category>/delete")
    def delete_budget(category):
        db.delete_budget(get_db(), uid(), category)
        flash(f"Budget for {category} removed.", "success")
        return redirect(url_for("budgets"))

    # ----- Recurring expenses -----------------------------------------------
    @app.route("/recurring", methods=["GET", "POST"])
    def recurring_page():
        conn = get_db()
        form = {"name": "", "amount": "", "category": "Rent", "frequency": "monthly",
                "billing_date": date.today().isoformat()}
        errors = {}
        if request.method == "POST":
            form = request.form.to_dict()
            clean, errors = recurring.validate_recurring(form)
            if not errors:
                db.add_recurring(conn, uid(), clean)
                flash(f"Recurring expense '{clean['name']}' saved.", "success")
                return redirect(url_for("recurring_page"))
            flash("Please fix the highlighted fields.", "error")
        today = date.today()
        return render_template("recurring.html", rules=db.list_recurring(conn, uid()), form=form, errors=errors,
                               pending=recurring.pending_recurring(conn, uid(), today.year, today.month)), \
            (400 if errors else 200)

    @app.post("/recurring/apply")
    def apply_recurring():
        month = request.form.get("month") or date.today().strftime("%Y-%m")
        try:
            year, month_num = parse_month(month)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("dashboard"))
        rule_id = request.form.get("rule_id", type=int)
        include_upcoming = request.form.get("include_upcoming") == "1"
        created = recurring.apply_recurring(get_db(), uid(), year, month_num, include_upcoming=include_upcoming,
                                            rule_id=rule_id)
        if created:
            flash(f"Logged {created} recurring expense{'s' if created != 1 else ''}.", "success")
        else:
            flash("Nothing new to log - recurring expenses are up to date.", "info")
        return redirect(request.referrer or url_for("dashboard", month=month))

    @app.post("/recurring/<int:rule_id>/toggle")
    def toggle_recurring(rule_id):
        conn = get_db()
        rule = db.get_recurring(conn, uid(), rule_id)
        if rule is None:
            abort(404)
        db.set_recurring_active(conn, uid(), rule_id, not rule["active"])
        flash(f"'{rule['name']}' {'paused' if rule['active'] else 'resumed'}.", "success")
        return redirect(url_for("recurring_page"))

    @app.post("/recurring/<int:rule_id>/delete")
    def delete_recurring(rule_id):
        if not db.delete_recurring(get_db(), uid(), rule_id):
            abort(404)
        flash("Recurring expense deleted. Already-logged transactions were kept.", "success")
        return redirect(url_for("recurring_page"))

    # ----- CSV export / import (the import runs the pipeline) ----------------
    @app.get("/export.csv")
    def export_csv():
        filters = transaction_filters()
        excel = request.args.get("format", "").strip().lower() == "excel"
        rows = db.list_transactions(get_db(), uid(), month=filters["month"] or None,
                                    category=filters["category"] or None, type_=filters["type"] or None)
        parts = ["transactions"] + [value.replace("/", "-") for value in filters.values() if value]
        if excel:
            parts.append("excel")
        filename = "_".join(parts) + ".csv"
        return Response(
            csv_utils.transactions_to_csv_string(rows, excel=excel),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.route("/import", methods=["GET", "POST"])
    def import_csv():
        result = None
        if request.method == "POST":
            upload = request.files.get("file")
            if upload is None or upload.filename == "":
                flash("Choose a CSV file to upload.", "error")
                return render_template("import.html", result=None), 400
            if not upload.filename.lower().endswith(".csv"):
                flash("Only .csv files are supported.", "error")
                return render_template("import.html", result=None), 400
            try:
                text = csv_utils.decode_upload(upload.read())
            except BudgetAppError as exc:
                flash(f"Import failed: {exc}", "error")
                return render_template("import.html", result=None), 400
            result = run_import(get_db(), uid(), upload.filename, text=text,
                                report_dir=app.config["REPORT_DIR"])
            if result["status"] == "failed":
                flash(f"Import failed: {result['message']}", "error")
                return render_template("import.html", result=result), 400
            level = "success" if result["status"] == "success" else "warning"
            flash(f"Imported {result['records_out']} of {result['records_in']} rows.", level)
        return render_template("import.html", result=result)

    @app.get("/import/sample.csv")
    def sample_csv():
        with open(config.SAMPLE_CSV_PATH, encoding="utf-8") as handle:
            content = handle.read()
        return Response(content, mimetype="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="sample_transactions.csv"'})

    # ----- Pipeline page ----------------------------------------------------
    @app.get("/pipeline")
    def pipeline_page():
        conn = get_db()
        see_all = current_user().can("view_all_pipeline_runs") and request.args.get("scope") == "all"
        runs = db.list_pipeline_runs(conn, user_id=None if see_all else uid(), limit=20)
        run_id = request.args.get("run", type=int) or (runs[0]["id"] if runs else None)
        selected = None
        if run_id:
            selected = db.get_pipeline_run(conn, run_id, user_id=None if see_all else uid())
        return render_template("pipeline.html", runs=runs, run=selected, see_all=see_all,
                               mermaid=PIPELINE_MERMAID, stages=STAGES)

    @app.post("/pipeline/run-sample")
    def run_sample_pipeline():
        sample = request.form.get("file", "sample")
        path = config.SAMPLE_CSV_PATH if sample == "sample" else \
            os.path.join(config.DATA_RAW_DIR, "malformed_transactions.csv")
        result = run_import(get_db(), uid(), os.path.basename(path), path=path, report_dir=app.config["REPORT_DIR"])
        flash(f"Pipeline run #{result['id']}: {result['message']}",
              {"success": "success", "partial": "warning"}.get(result["status"], "error"))
        return redirect(url_for("pipeline_page", run=result["id"]))

    # ----- Admin ------------------------------------------------------------
    @app.get("/admin/users")
    @admin_required
    def admin_users():
        conn = get_db()
        role = request.args.get("role", "")
        role = role if role in config.ROLES else ""
        search = request.args.get("q", "").strip()
        per_page = max(1, min(request.args.get("per_page", type=int) or 10, 100))
        total_users = db.count_filtered_users(conn, role=role or None, search=search or None)
        total_pages = max(1, (total_users + per_page - 1) // per_page)
        page = max(1, min(request.args.get("page", type=int) or 1, total_pages))
        offset = (page - 1) * per_page
        users = db.list_users(conn, role=role or None, search=search or None, limit=per_page, offset=offset)
        return render_template("admin_users.html", users=users,
                               role=role, search=search, counts=db.table_counts(conn),
                               role_counts={r: db.count_users(conn, r) for r in config.ROLES},
                               page=page, per_page=per_page, total_users=total_users, total_pages=total_pages)

    @app.post("/admin/users/<int:user_id>/toggle")
    @admin_required
    def admin_toggle_user(user_id):
        conn = get_db()
        target = db.get_user(conn, user_id)
        if target is None:
            abort(404)
        if user_id == uid():
            flash("You cannot disable your own account.", "error")
        else:
            db.set_user_active(conn, user_id, not target["active"])
            flash(f"{target['username']} {'disabled' if target['active'] else 'enabled'}.", "success")
        return redirect(request.referrer or url_for("admin_users"))

    @app.post("/admin/users/<int:user_id>/delete")
    @admin_required
    def admin_delete_user(user_id):
        conn = get_db()
        target = db.get_user(conn, user_id)
        if target is None:
            abort(404)
        if user_id == uid():
            flash("You cannot delete your own account.", "error")
        else:
            db.delete_user(conn, user_id)
            flash(f"{target['username']} and all their data were deleted.", "success")
        return redirect(url_for("admin_users"))

    # ----- Architecture & Comparison (public documentation pages) -------------
    @app.get("/architecture")
    def architecture():
        return render_template("architecture.html", mermaid=PIPELINE_MERMAID, stages=STAGES, standalone=False)

    @app.get("/compare")
    def compare():
        return render_template("compare.html")

    # ----- Monthly QuickChart Report Email ----------------------------------
    @app.route("/report", methods=["GET", "POST"])
    def monthly_report():
        raw_month = (request.form.get("month") if request.method == "POST" else request.args.get("month")) or ""
        raw_month = raw_month.strip()
        if raw_month:
            try:
                year, month_num = parse_month(raw_month)
                month = f"{year:04d}-{month_num:02d}"
            except ValueError:
                flash(f"Ignored invalid month '{raw_month}'.", "error")
                month = date.today().strftime("%Y-%m")
        else:
            month = date.today().strftime("%Y-%m")

        report = build_monthly_report(get_db(), current_user(), month, currency_symbol=app.config["CURRENCY"])
        email_input, errors, delivery = "", {}, None
        status_code = 200
        if request.method == "POST":
            email_input = request.form.get("email", "").strip()
            try:
                recipient = parse_email(email_input)
            except ValueError as exc:
                errors["email"] = str(exc)
                flash("Please fix the highlighted fields.", "error")
                status_code = 400
            else:
                try:
                    delivery = report_email.send_report_email(
                        recipient, report["email"]["subject"], report["email"]["html"], report["email"]["text"],
                        outbox_dir=app.config["REPORT_DIR"],
                    )
                except EmailServiceError as exc:
                    flash(str(exc), "error")
                    status_code = 503
                else:
                    if delivery["sent"]:
                        flash(f"Report email sent to {recipient} via {delivery['mode'].upper()}.", "success")
                    else:
                        flash(f"Preview saved for {recipient} (no email API key configured).", "info")
        return render_template("report.html", report=report, email_input=email_input,
                               errors=errors, delivery=delivery), status_code

    # ----- Demo data (signed-in user's own data only) --------------------------
    @app.post("/demo/load")
    def load_demo():
        count = seed.seed_demo_data(get_db(), uid())
        flash(f"Demo data loaded ({count} transactions). Your previous data was replaced.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/demo/clear")
    def clear_data():
        db.clear_user_data(get_db(), uid())
        flash("All your transactions, budgets and recurring expenses were cleared.", "success")
        return redirect(url_for("dashboard"))


# ---------------------------------------------------------------------------
# CLI commands:  flask --app app seed-demo | export-csv | export-charts | export-docs
# ---------------------------------------------------------------------------
def _cli_user(username):
    user = db.get_user_by_username(get_db(), username)
    if user is None:
        raise click.ClickException(f"No user called '{username}'.")
    return user["id"]


def register_cli(app):
    @app.cli.command("seed-demo")
    @click.option("--users", default=config.SAMPLE_USERS_PER_ROLE, show_default=True, help="users per role")
    def seed_demo_command(users):
        """Replace ALL data with sample users and their data."""
        result = seed.seed_all(get_db(), users_per_role=users)
        click.echo(f"Seeded {result['users']} users, {result['transactions']} transactions and "
                   f"{result['pipeline_runs']} pipeline runs into {app.config['DATABASE']}")

    @app.cli.command("export-csv")
    @click.argument("path", default="transactions_export.csv")
    @click.option("--user", "username", default="member01", show_default=True)
    def export_csv_command(path, username):
        """Write one user's transactions to a CSV file."""
        count = csv_utils.write_transactions_csv(db.list_transactions(get_db(), _cli_user(username)), path)
        click.echo(f"Wrote {count} transactions to {path}")

    @app.cli.command("export-charts")
    @click.argument("folder", default="charts")
    @click.option("--user", "username", default="member01", show_default=True)
    def export_charts_command(folder, username):
        """Save one user's charts for this month as PNG files."""
        month = date.today().strftime("%Y-%m")
        df = analytics.transactions_to_dataframe(db.list_transactions(get_db(), _cli_user(username)))
        currency = app.config["CURRENCY"]
        pngs = {
            "category.png": analytics.category_chart(analytics.category_breakdown(df, month), currency),
            "trend.png": analytics.trend_chart(
                analytics.monthly_summary(df, analytics.last_n_months(month, 6)), currency),
        }
        for name, png in pngs.items():
            if png:
                click.echo("Saved " + analytics.save_png(png, os.path.join(folder, name)))
            else:
                click.echo(f"Skipped {name}: no data")

    @app.cli.command("export-docs")
    @click.argument("folder", default="docs")
    def export_docs_command(folder):
        """Write docs/architecture.html and docs/pipeline.md from the same sources as the pages."""
        os.makedirs(folder, exist_ok=True)
        html = render_template("architecture.html", mermaid=PIPELINE_MERMAID, stages=STAGES, standalone=True)
        with open(os.path.join(folder, "architecture.html"), "w", encoding="utf-8") as handle:
            handle.write(html)
        lines = ["# Processing pipeline", "",
                 "Every CSV import (web upload, `POST /api/pipeline/runs` or `python -m pipeline.run`) "
                 "goes through these stages in order. Each stage is a class in `pipeline/` that overrides "
                 "`run()`; `pipeline/runner.py` runs them and logs records in, records out, errors and time "
                 "per stage to the `pipeline_stage_logs` table and `logs/pipeline.log`.", "",
                 "```mermaid", PIPELINE_MERMAID, "```", "",
                 "| Stage | Input | Output | What it does |", "|---|---|---|---|"]
        lines += [f"| {name} | {inp} | {out} | {what} |" for name, inp, out, what in STAGES]
        lines += ["", "Run it: `python -m pipeline.run --user member01` "
                  "(add `--file data/raw/malformed_transactions.csv` to see rejected rows, "
                  "`--offline` to use fixed sample rates)."]
        with open(os.path.join(folder, "pipeline.md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        click.echo(f"Wrote {folder}/architecture.html and {folder}/pipeline.md")


if __name__ == "__main__":
    # PORT lets you pick another port when 5000 is taken (e.g. by Windows).
    create_app().run(debug=True, port=int(os.environ.get("PORT", "5000")))
