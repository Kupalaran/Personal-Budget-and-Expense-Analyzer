# Personal Budget and Expense Analyzer

Track income and expenses, get warned before you overspend, and see where your money goes. ELEC4 (Python) case study **CS-08**.

**Live URL:** https://budget-analyzer-1j3a.onrender.com/ · **Architecture:** [`/architecture`](docs/architecture.html) · **Compare:** `/compare` · **Pipeline:** [docs/pipeline.md](docs/pipeline.md)


---

## 2. Problem, objectives and users

**Problem.** Students and young workers often run out of money before payday because they don't know where it goes. Bills such as rent and phone plans are easy to forget, and spending abroad or online in another currency is hard to add up.

**Objectives**
1. Record income and expenses in seconds, in pesos or another currency (converted with live rates).
2. Warn the user at 80% and 100% of a monthly limit, overall and per category.
3. Log recurring bills once per due date, never twice.
4. Import bank or spreadsheet CSV files safely: bad rows are rejected with a reason and duplicates are skipped.
5. Show spending by category, a six-month trend and a needs/wants/savings (50/30/20) check.

**Intended users**

| Role | What they can do |
|---|---|
| **Member** | Manage their own transactions, budgets and recurring bills; import CSV files; see their own pipeline runs. |
| **Admin** | Everything a member can do, plus list, search, disable and delete users, and see every user's pipeline runs. |
| Visitor | Sign in, create a member account, read the architecture page. |

## 3. Features

| Feature | Where |
|---|---|
| **Accounts and roles.** Sign up, sign in, sign out. Passwords are hashed (scrypt). Every query is limited to the signed-in user's rows. | *Sign in*, *Create account* |
| **Income and expense entries.** Add, edit, delete and filter by month, category and type, with totals per category and month. | *Transactions*, ＋ button |
| **Foreign currencies.** Pick USD, SGD, JPY…; the form previews the peso amount live (via `GET /api/convert`) and the server converts with the Frankfurter rate on save. | *Add transaction* |
| **Monthly budgets.** Overall and per-category limits; bars turn amber at ≥ 80% and red at ≥ 100%; alerts on the dashboard. | *Budgets*, *Dashboard* |
| **Charts.** Spending by category and six-month income vs. expenses (pandas + Matplotlib), each with a table view. | *Dashboard* |
| **QuickChart report emails.** Monthly HTML summary with a shareable QuickChart PNG URL; sends via Resend/SMTP when configured or saves an HTML preview. | *Report* (`/report`) |
| **Needs, wants and savings.** A recursive report over a category tree compared with the 50/30/20 rule. | *Dashboard* |
| **Recurring bills.** Monthly or weekly schedule using a calendar billing date picker. Each bill is logged at most once per date. | *Recurring*, *Dashboard* |
| **CSV import through the pipeline.** Six stages with a per-stage log; rejected rows are listed with line number and reason. | *Import*, *Pipeline* |
| **CSV export.** All or filtered transactions (standard CSV or Excel-formatted UTF-8 BOM + `MM/DD/YYYY` dates). | *Transactions* → Export CSV / Excel |
| **Admin user management.** Paginated user list, search, filter by role, disable/enable, delete. | *Users* (admins only) |
| **REST API.** JSON endpoints for everything above (section 8). | `/api/...` |

**Screenshots:**

| Page | Desktop (1280 px) | Phone (390 px) |
|---|---|---|
| Dashboard | ![Dashboard desktop](static/screenshots/dashboard-desktop.png) | ![Dashboard phone](static/screenshots/dashboard-phone.png) |
| Add transaction | ![Add transaction desktop](static/screenshots/add-transaction-desktop.png) | ![Add transaction phone](static/screenshots/add-transaction-phone.png) |
| Import report | ![Import report desktop](static/screenshots/import-report-desktop.png) | ![Import report phone](static/screenshots/import-report-phone.png) |
| Pipeline | ![Pipeline desktop](static/screenshots/pipeline-desktop.png) | ![Pipeline phone](static/screenshots/pipeline-phone.png) |
| Users (Admin) | ![Users desktop](static/screenshots/users-desktop.png) | ![Users phone](static/screenshots/users-phone.png) |

## 4. Tech stack

| Part | Choice |
|---|---|
| Language and runtime | Python 3.13 on Render (`.python-version`); 3.11 or newer locally |
| Web framework | Flask 3.1 (Jinja2 templates), served by gunicorn 23 in production |
| Database | SQLite (Python's built-in `sqlite3`, WAL mode) |
| Data and charts | pandas 3.1, Matplotlib 3.11 |
| External API | Frankfurter exchange rates, called with `requests` |
| Frontend | Server-rendered HTML, one CSS file, a little vanilla JavaScript, Mermaid (CDN) for diagrams |
| Testing | Python's built-in `unittest` and `unittest.mock` |
| Hosting | Render free web service (`render.yaml`, `Procfile`) |

**Installed Python modules** (`pip freeze`, identical to [requirements.txt](requirements.txt)):

```
blinker==1.9.0             Flask signals            matplotlib==3.11.2     charts
certifi==2026.11.20        HTTPS certificates       numpy==2.5.5           pandas/matplotlib maths
charset-normalizer==3.5.3  requests text decoding   packaging==26.4        version parsing
click==8.5.1               flask command line       pandas==3.1.2          data analysis
colorama==0.4.6            terminal colours (Win)   pillow==13.0.0         matplotlib images
contourpy==1.4.0           matplotlib               pyparsing==3.3.3       matplotlib
cycler==0.12.1             matplotlib               python-dateutil==4.0.0 pandas dates
Flask==3.1.3               web framework            python-dotenv==1.2.4   reads .env
fonttools==4.69.1          matplotlib fonts         requests==2.34.2       calls Frankfurter
gunicorn==23.0.0           production server        tzdata==2026.6         pandas time zones
idna==3.21                 requests                 urllib3==2.8.0         requests HTTP
itsdangerous==2.2.0        signs the session cookie Werkzeug==3.1.9        Flask's HTTP layer, password hashing
Jinja2==3.1.6              templates
kiwisolver==1.5.1          matplotlib layout
MarkupSafe==3.0.4          safe HTML escaping
```

## 5. System architecture

The full page is in the app at **`/architecture`** and in the repo as [docs/architecture.html](docs/architecture.html) (both rendered from `templates/architecture.html`; refresh the file with `flask --app app export-docs`).

```mermaid
flowchart TB
  U["Users: Member · Admin · Visitor"] -->|HTTPS · HTML forms / fetch JSON| H["Render (gunicorn) · Flask dev server locally"]
  H -->|WSGI| F["Frontend: Jinja2 pages, style.css, vanilla JS, Matplotlib PNGs"]
  F --> B["Backend: app.py pages · api.py REST · pipeline/ · models/ · services/"]
  B -->|SQL with ? placeholders| D[("SQLite: users, transactions, budgets, recurring, pipeline_runs, stage logs, rejects")]
  B -->|HTTPS · JSON, 5 s timeout, 6 h cache| X["Frankfurter exchange-rate API"]
  B -->|file I/O| FS["data/raw CSV in · data/processed JSON reports · logs/pipeline.log"]
```

## 6. Processing pipeline

Every CSV import (web upload, `POST /api/pipeline/runs`, or `python -m pipeline.run`) runs these stages in order. Each stage is a class in `pipeline/` that overrides `run()`; `pipeline/runner.py` records records in, records out, errors and time per stage in the `pipeline_stage_logs` table and `logs/pipeline.log`. The **Pipeline** page shows the diagram, the last run per stage and every rejected row.

```mermaid
flowchart LR
  A["1 Acquire<br/>CSV upload or file<br/>+ Frankfurter rates"] --> B["2 Validate<br/>types, required, ranges"]
  B -->|valid rows| C["3 Clean<br/>fill blanks, drop duplicates"]
  B -->|invalid rows| X["Rejected rows<br/>line + reason"]
  C -->|duplicates| X
  C --> D["4 Process<br/>convert to PHP,<br/>Income/Expense objects"]
  D --> E[("5 Store<br/>SQLite, one transaction")]
  E --> F["6 Report<br/>JSON in data/processed<br/>+ run log"]
  F --> G["7 Serve<br/>REST API /api/...<br/>dashboard charts"]
```

| Stage | File | Input | Output | What it does |
|---|---|---|---|---|
| 1. Acquire | `pipeline/acquire.py` | CSV text or a file in `data/raw/` | Raw rows with line numbers; exchange rates | Decodes UTF-8, checks the header, fetches one Frankfurter rate per foreign currency. |
| 2. Validate | `pipeline/validate.py` | Raw rows | Clean dicts | Rejects wrong types, missing fields and out-of-range values (date 2000-01-01 to one year ahead, amount 0.01 to 10,000,000); raises `RowValidationError` per bad row. |
| 3. Clean | `pipeline/clean.py` | Valid rows | Unique rows | Fills blank notes; drops rows already in the file or the database using a set of fingerprint tuples. |
| 4. Process | `pipeline/process.py` | Unique rows | `Income` / `Expense` objects | Converts foreign amounts to pesos; totals with the polymorphic `signed_amount()`. |
| 5. Store | `pipeline/store.py` | Objects | Saved rows | One SQLite transaction; rolls back everything if any insert fails. |
| 6. Report | `pipeline/report.py` | Saved rows | JSON file + run log | Writes `data/processed/import-*.json`. |
| 7. Serve | `api.py`, `app.py` | Database | JSON, charts | `/api/transactions`, `/api/summary`, `/api/pipeline/runs`, dashboard. |

Try it: `python -m pipeline.run --user member01 --file data/raw/malformed_transactions.csv` shows 13 rejected rows (bad number, impossible date, unknown type and category, negative and zero amounts, too many or too few values, a duplicate, a date before 2000, an unsupported currency, blank fields) and 2 saved.

## 7. Course topics map

| Topic | File → function / class |
|---|---|
| Variables, data types | `config.py`: `SECRET_KEY` (str), `SEED_DEMO_ON_START` (bool), `MAX_UPLOAD_BYTES` (int), `WARNING_THRESHOLD` (float), `ROLES` (tuple) |
| Comments | Module docstrings name the syllabus topics in each file; inline comments explain the *why* |
| Input | `pipeline/run.py` → `ask_username()` uses `input()`; web forms read `request.form` in `app.py` |
| Arithmetic `+ - * / // % **` | `models/budget.py` → `safe_percent()` (`/`, `*`), `Budget.evaluate()` (`-`); `pipeline/process.py` → `ProcessStage.run()` (amount `*` rate); `config.py` → `2 * 1024 ** 2`; `app.py` → `too_large()` (`//`); `scripts/seed.py` → `sample_people()` and `seed_user_data()` (`%`) |
| Strings and string methods | `validation.py` → `parse_amount()` (`strip`, `replace`, `lstrip`), `validate_registration()` (`split`, `join`, `title`), `password_problems()` (`isalpha`, `isdigit`); `csv_utils.read_csv_rows()` (`strip().lower()` headers) |
| Selection (if / if-else / if-elif-else) | `models/budget.py` → `classify_usage()`; `recurring.validate_recurring()`; `services/auth.authenticate()` |
| Loops (for, while, break, continue) | `services/currency.py` → `FrankfurterProvider._fetch()` (`while` retry loop with `break` and `continue`); `validation.password_problems()` (`for`, `continue`, `break`); `csv_utils.read_csv_rows()` and `pipeline/clean.CleanStage.run()` (`for` + `continue`) |
| Lists, tuples, dictionaries | `config.CATEGORIES` (dict), `config.CATEGORY_TREE` (nested dict), `config.ROLES` (tuple); `Transaction.fingerprint()` returns a tuple; `PipelineContext.records` / `.rejected` (lists); `db.get_budgets()` returns `{category: limit}` |
| Functions, modules, packages | Packages `models/`, `pipeline/`, `services/`, `scripts/`; one class per pipeline stage, one module per concern |
| Sets | `config.SUPPORTED_CURRENCIES`; `validation.USERNAME_ALLOWED`; `pipeline/clean.CleanStage.run()` (`existing`, `seen` duplicate detection); `pipeline/acquire.py` (set comprehension of currencies); `Admin.permissions()` (set union `|`); `db.logged_recurring_dates()` |
| Exceptions | Custom classes in `errors.py` (`BudgetAppError` → `DatabaseError`, `CSVImportError`, `AuthError`, `DuplicateUserError`, `CurrencyServiceError`, `QuickChartServiceError`, `EmailServiceError`, `PipelineError`, `RowValidationError`); `try/except/else/finally` in `pipeline/base.PipelineStage.execute()`, `services/currency.FrankfurterProvider`, and `services/quickchart.QuickChartClient` |
| File input/output | `csv_utils.read_text_file()`, `write_transactions_csv()`; `pipeline/report.ReportStage.run()` (JSON report); `pipeline/runner._setup_file_log()` (log file); `analytics.save_png()`; `flask export-docs` |
| Recursion | `analytics.group_totals()` walks the nested `CATEGORY_TREE` (base case: a single category name) and `analytics.flatten_groups()` turns it into table rows. Justified because the tree can be nested to any depth. |
| Classes, objects, constructors, instance variables, methods | `models/user.py`, `models/transaction.py`, `models/budget.py`, `models/recurring_rule.py`, `pipeline/base.py` (`PipelineContext`, `StageResult`), `services/currency.py` |
| Access modifiers | `User.__password_hash` and `Transaction.__amount` (private, name-mangled); `User._active`, `Budget._limit`, `FrankfurterProvider._cache` (protected) |
| Inheritance and polymorphism | `PipelineStage` → 6 stage classes overriding `run()` (and `AcquireStage.count_input()`); `User` → `Member` / `Admin` (`permissions()`, `role_label()`); `Transaction` → `Income` / `Expense` (`signed_amount()`); `Budget` → `OverallBudget` (`spent_from()`); `RecurringRule` → `MonthlyRule` / `WeeklyRule` (`_candidate_dates()`, `describe()`); `RateProvider` → `FrankfurterProvider` / `FixedRateProvider`; `ChartImageProvider` → `QuickChartClient` |
| Git and GitHub | This repository (section 17) |

## 8. RESTful API

All endpoints are under `/api`, take and return JSON, and use the session cookie from `POST /api/auth/login`. Errors always look like `{"error": "message"}`; validation errors add `"fields": {"amount": "..."}`.

| Method | Path | Description | Request body | Sample response | Role |
|---|---|---|---|---|---|
| GET | `/api/health` | Health check | — | `200 {"status": "ok"}` | Anyone |
| POST | `/api/auth/register` | Create a member account and sign in | `{"username", "full_name", "password"}` | `201 {"id": 41, "username": "carla", "role": "member", ...}` · `409` taken · `400` invalid | Anyone |
| POST | `/api/auth/login` | Sign in | `{"username", "password"}` | `200 {user}` · `401 {"error": "Wrong username or password."}` | Anyone |
| POST | `/api/auth/logout` | Sign out | — | `204` | Signed in |
| GET | `/api/auth/me` | Current user and permissions | — | `200 {"username": "member01", "permissions": [...]}` | Signed in |
| GET | `/api/transactions` | List own transactions. Query: `month`, `category`, `type`, `limit` (1–500), `offset` | — | `200 {"items": [...], "count": 25, "limit": 100, "offset": 0}` | Member, Admin |
| POST | `/api/transactions` | Add a transaction (foreign currency converted) | `{"date": "2026-12-01", "type": "expense", "category": "Food", "amount": 10, "currency": "USD", "note": "Lunch"}` | `201 {"id": 9, "amount": 640.8, "original_amount": 10.0, "currency": "USD", ...}` + `Location` header · `400` | Member, Admin |
| GET | `/api/transactions/<id>` | One transaction | — | `200 {...}` · `404` (also for another user's id) | Member, Admin |
| PUT | `/api/transactions/<id>` | Replace a transaction | same as POST | `200 {...}` · `400` · `404` | Member, Admin |
| DELETE | `/api/transactions/<id>` | Delete a transaction | — | `204` · `404` | Member, Admin |
| GET | `/api/budgets?month=YYYY-MM` | Budget status for a month | — | `200 {"month": "2026-12", "items": [{"category": "Food", "limit": 4500, "spent": 3610.2, "percent": 80.2, "status": "warning", ...}]}` | Member, Admin |
| PUT | `/api/budgets/<category>` | Set (create or update) a monthly limit; category is `Overall` or an expense category | `{"limit": 3000}` | `200 {"category": "Food", "limit": 3000.0}` · `400` | Member, Admin |
| DELETE | `/api/budgets/<category>` | Remove a limit | — | `204` · `404` | Member, Admin |
| GET | `/api/recurring` | List recurring bills | — | `200 {"items": [...]}` | Member, Admin |
| POST | `/api/recurring` | Add a recurring bill | `{"name": "Netflix", "amount": 549, "category": "Entertainment", "frequency": "monthly", "billing_day": 15, "start_date": "2026-12-01"}` | `201 {...}` · `400` | Member, Admin |
| DELETE | `/api/recurring/<id>` | Delete a recurring bill | — | `204` · `404` | Member, Admin |
| POST | `/api/recurring/apply` | Log due bills for a month (never twice) | `{"month": "2026-12", "include_upcoming": false}` | `200 {"month": "2026-12", "created": 2}` | Member, Admin |
| GET | `/api/summary?month=YYYY-MM` | Dashboard numbers | — | `200 {"totals": {...}, "by_category": {...}, "budgets": [...], "alerts": [...], "needs_wants": [...], "trend": {...}}` | Member, Admin |
| GET | `/api/report/preview?month=YYYY-MM` | Monthly email report preview + QuickChart URL | — | `200 {"month": "2026-12", "chart_url": "https://quickchart.io/chart/render/...", "subject": "...", "html": "...", "delivery_mode": "preview"}` | Member, Admin |
| POST | `/api/report/email` | Send (or save preview of) a monthly QuickChart report email | `{"email": "user@example.com", "month": "2026-12"}` | `200 {"chart_url": "...", "delivery": {"mode": "preview", ...}}` · `400` · `503` | Member, Admin |
| GET | `/api/rates?base=USD` | Exchange rates (Frankfurter, cached) | — | `200 {"base": "USD", "date": "2026-12-04", "rates": {"PHP": 64.08, ...}}` · `503` service down | Member, Admin |
| GET | `/api/convert?amount=10&from=USD&to=PHP` | Convert an amount | — | `200 {"converted": 640.8, "rate": 64.08, ...}` · `400` · `503` | Member, Admin |
| GET | `/api/pipeline/runs` | Own runs (admins: `?scope=all`) | — | `200 {"items": [{"id": 41, "status": "partial", "records_in": 15, ...}]}` | Member, Admin |
| GET | `/api/pipeline/runs/<id>` | One run with stages and rejected rows | — | `200 {"stages": [...], "rejects": [...]}` · `404` | Member, Admin |
| POST | `/api/pipeline/runs` | Import a CSV through the pipeline | multipart `file`, or `{"sample": true}` | `201 {run}` · `400 {"error": "Missing required column(s): ...", "run": {...}}` | Member, Admin |
| GET | `/api/admin/users?role=&q=` | List and search users | — | `200 {"items": [...], "count": 40}` · `403` | Admin |
| PUT | `/api/admin/users/<id>` | Enable or disable a user | `{"active": false}` | `200 {user}` · `400` · `409` (yourself) | Admin |
| DELETE | `/api/admin/users/<id>` | Delete a user and their data | — | `204` · `404` · `409` (yourself) | Admin |

Status codes used: 200, 201, 204, 400, 401, 403, 404, 405, 409, 413, 500, 503.

## 9. External APIs and payments

| API | Link | Used for | Key needed |
|---|---|---|---|
| Frankfurter | https://frankfurter.dev (`https://api.frankfurter.dev/v1/latest`) | Converting foreign-currency amounts to pesos: transaction form and API, the pipeline's Acquire stage, `/api/rates`, `/api/convert` | No |
| QuickChart | https://quickchart.io (`https://quickchart.io/chart/create`) | Generating shareable Chart.js PNG URLs for monthly report emails (`/report`, `/api/report/preview`, `/api/report/email`) | No |
| Resend / SMTP *(optional)* | https://resend.com (`https://api.resend.com/emails`) | Sending monthly QuickChart report emails (`services/report_email.py`); falls back to local HTML preview mode when unset | Optional (`RESEND_API_KEY` or `SMTP_HOST`) |

How it is called (`services/currency.py`): only from the server, with a 5-second timeout and one retry for timeouts and connection errors (none for HTTP errors or the 429 rate limit). Rates are cached for 6 hours. If the API fails, a cached rate is used and marked stale; with no cached rate, the user sees a friendly message ("Exchange rate unavailable… Enter the amount in PHP instead") and nothing crashes. Peso entries always work. Tests replace the HTTP call with `unittest.mock.patch` (`tests/test_currency.py`). Frankfurter publishes European Central Bank rates once per working day.

**Payments:** none. The app records money but never collects it, so no payment provider is needed (criterion 6 is scored on the external API alone).

## 10. Installation and run

```bash
git clone https://github.com/Kupalaran/Personal-Budget-and-Expense-Analyzer.git
cd "Personal Budget and Expense Analyzer"
python -m venv .venv
.venv\Scripts\activate            # Windows (PowerShell: .venv\Scripts\Activate.ps1)
source .venv/bin/activate         # macOS / Linux
pip install -r requirements.txt
pip list                          # confirm the modules in section 4
python -m unittest discover -s tests -v
python -m scripts.seed            # 20 members, 20 admins, sample data
python -m pipeline.run --user member01 --file data/raw/malformed_transactions.csv
flask --app app run --debug       # or: python app.py
```

Open http://127.0.0.1:5000 and sign in as `member01` or `admin01` (section 12).

**Windows note:** if Flask says *"An attempt was made to access a socket in a way forbidden by its access permissions"*, Windows has reserved port 5000. Use another port: `flask --app app run --debug --port 8000` (or `$env:PORT=8000; python app.py`).

Other commands:

```bash
flask --app app seed-demo                     # same as python -m scripts.seed
flask --app app export-csv out.csv --user member01
flask --app app export-charts charts --user member01
flask --app app export-docs                   # refresh docs/architecture.html and docs/pipeline.md
```

## 11. Environment variables

Copy [.env.example](.env.example) to `.env` (never commit `.env`). Blank values use the default.

| Variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | `dev-only-change-me` | Signs the session cookie. **Set a long random value in production.** |
| `DATABASE_PATH` | `instance/budget.db` | SQLite file location |
| `SEED_DEMO` | `0` | `1` fills an **empty** database with sample users and data on startup |
| `DEMO_PASSWORD` | `Budget2026!` | Password of every seeded sample account (test accounts only) |
| `CURRENCY_SYMBOL` | `₱` | Symbol in the UI and charts |
| `FRANKFURTER_URL` | `https://api.frankfurter.dev/v1` | Exchange-rate API base URL |
| `QUICKCHART_URL` | `https://quickchart.io` | QuickChart API base URL for report chart images |
| `RESEND_API_KEY` | _(blank)_ | Optional Resend API key for sending report emails (blank = HTML preview mode) |
| `REPORT_EMAIL_FROM` | `Budget Analyzer <onboarding@resend.dev>` | Sender address for monthly report emails |
| `SMTP_HOST` / `PORT` / `USER` / `PASSWORD` | _(blank / `587`)_ | Optional SMTP fallback when `RESEND_API_KEY` is blank |
| `DATA_PROCESSED_DIR` | `data/processed` | Where pipeline JSON reports go |
| `LOG_DIR` | `logs` | Where `pipeline.log` goes |
| `PORT` | `5000` | Port for `python app.py` (Render sets it for gunicorn) |

## 12. Database setup and sample data

The schema is created automatically on startup (`db.init_db()`). Run **`python -m scripts.seed`** to replace everything with sample data. All names are made up; all passwords are stored hashed.

```mermaid
erDiagram
  users ||--o{ transactions : owns
  users ||--o{ budgets : sets
  users ||--o{ recurring : has
  users ||--o{ pipeline_runs : starts
  recurring |o--o{ transactions : "logged as"
  pipeline_runs ||--|{ pipeline_stage_logs : "one per stage"
  pipeline_runs ||--o{ pipeline_rejects : "rejected rows"
  users {
    int id PK
    text username UK
    text full_name
    text password_hash
    text role
    int active
  }
  transactions {
    int id PK
    int user_id FK
    text date
    text type
    text category
    real amount
    text note
    text currency
    real original_amount
    int recurring_id FK
  }
  budgets {
    int user_id PK
    text category PK
    real monthly_limit
  }
  recurring {
    int id PK
    int user_id FK
    text name
    real amount
    text category
    text frequency
    int billing_day
    text start_date
    int active
  }
  pipeline_runs {
    int id PK
    int user_id FK
    text source
    text status
    int records_in
    int records_out
    int rejected
  }
  pipeline_stage_logs {
    int id PK
    int run_id FK
    text stage
    text status
    int records_in
    int records_out
    int errors
    real duration_ms
  }
  pipeline_rejects {
    int id PK
    int run_id FK
    int line
    text stage
    text reason
  }
```

| User role | Sample users |
|---|---|
| member | 20 (`member01` – `member20`) |
| admin | 20 (`admin01` – `admin20`) |

| Table | Rows after `python -m scripts.seed` (seeded 2026-12-06) |
|---|---|
| users | 40 |
| transactions | 8,480 (six months per user + one CSV import each) |
| budgets | 200 |
| recurring | 160 |
| pipeline_runs | 40 |
| pipeline_stage_logs | 240 |
| pipeline_rejects | 0 (run the malformed file to add some) |

Sample CSV files in `data/raw/`: `sample_transactions.csv` (26 rows, including USD, SGD and JPY) and `malformed_transactions.csv` (15 rows with deliberate errors).

**Test login accounts (test data only):**

| Username | Password | Role |
|---|---|---|
| `member01` | `Budget2026!` | Member |
| `member02` | `Budget2026!` | Member |
| `admin01` | `Budget2026!` | Admin |

## 13. Testing

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s tests -v 2> docs/test-results.txt   # save the output
```

179 tests, all passing ([docs/test-results.txt](docs/test-results.txt)). Each test uses its own temporary database, and no test needs the internet.

| File | Covers |
|---|---|
| `test_pipeline.py` | Every stage with a positive, negative and boundary case; the runner (failed stage skips the rest, run log saved); custom exceptions; the command line |
| `test_api.py` | Every endpoint: status codes, JSON, the error format, 401/403/404/409/503, users cannot see each other's rows |
| `test_routes.py` | Pages, sign-in/sign-up, admin pages, import, Pipeline page, CLI commands |
| `test_models.py` | Constructors, private attributes, inherited and overridden methods of every class |
| `test_currency.py` | Frankfurter client with `unittest.mock.patch`: success, cache, timeout retry, rate limit, bad JSON, stale fallback |
| `test_quickchart_and_report.py` | QuickChart client with `unittest.mock.patch` (cache, retry, 429, fallback), email validation, mocked Resend & SMTP delivery, `/report` & `/api/report/*` |
| `test_db.py`, `test_analytics.py`, `test_recurring.py`, `test_csv_utils.py`, `test_validation.py`, `test_seed.py` | Data layer, recursion, budgets, bills, CSV, validation, sample data |

![Unit test run output](static/screenshots/test-results.png)

## 14. Deployment

**Platform:** Render free web service (Blueprint in `render.yaml`).

1. Push the repository to GitHub.
2. On Render: **New → Blueprint**, pick the repository (or **New → Web Service** with the settings below).
3. Build command `pip install -r requirements.txt`; start command `gunicorn "app:create_app()" --preload --bind 0.0.0.0:$PORT --workers 2 --timeout 60`.
4. Environment: `SECRET_KEY` (generated), `SEED_DEMO=1`, `CURRENCY_SYMBOL=₱`. Python version comes from `.python-version`.
5. Open the URL, sign in as `admin01`, and test the main workflow, a USD transaction and an import.

**Free-tier limits:** the service sleeps after 15 minutes without traffic and takes about a minute to wake, so open the URL a few minutes before presenting. The free plan has no permanent disk, so the SQLite file is reset on every restart or deploy; `SEED_DEMO=1` re-creates the sample users and data automatically, but accounts made during a demo disappear after a restart. `--preload` makes the seed run once before the workers start.

## 15. AI slop vs. engineered comparison

An unreviewed single-prompt AI version of the Dashboard and CSV import/cleaning workflow is preserved in [`ai-slop/`](ai-slop/README.md) (never deployed publicly). The live app includes a side-by-side comparison page at **`/compare`** (`templates/compare.html`).

### UI/UX before and after (Desktop & Phone)

| Version | Desktop (1280 px) | Phone (390 px) |
|---|---|---|
| **Before (AI slop)** | ![AI slop desktop](static/screenshots/slop-dashboard-desktop.png) | ![AI slop phone](static/screenshots/slop-dashboard-phone.png) |
| **After (Engineered)** | ![Engineered desktop](static/screenshots/dashboard-desktop.png) | ![Engineered phone](static/screenshots/dashboard-phone.png) |

### Feature before and after (CSV import & cleaning)

- **Before (`ai-slop/app.py` → `clean_transactions()`):** copies raw CSV dicts into a global list with no authentication, no type/range/date validation, and no deduplication; imports all 15 rows from `data/raw/malformed_transactions.csv` as valid.
- **After (`pipeline/` package):** runs six `PipelineStage` classes (`Acquire` → `Validate` → `Clean` → `Process` → `Store` → `Report`), rejects the 13 invalid/duplicate rows with exact line numbers and reasons, and inserts the 2 valid rows in one atomic SQLite transaction.

### Comparison table

| Dimension | AI slop (`ai-slop/`) | Engineered system |
|---|---|---|
| **Code structure** | Single flat `app.py` mixing routes, fake data, and CSV logic. | Modular packages (`models/`, `pipeline/`, `services/`, `scripts/`, `api.py`, `app.py`). |
| **Readability** | Generic placeholder names (`John Doe`, `FAKE_TRANSACTIONS`), magic numbers. | Small single-purpose functions, docstrings mapping syllabus topics, why-comments. |
| **Validation** | None; accepts negative amounts, impossible dates, and unknown categories. | Shared rules in `validation.py` and `ValidateStage` collecting per-field errors. |
| **Error handling** | No `try/except`; crashes on bad CSVs and returns `200` on invalid JSON. | Custom exceptions (`errors.py`), unified JSON `{"error": ...}` responses (`400`/`401`/`403`/`404`/`409`/`503`), stale-rate fallback. |
| **Security** | Hard-coded `secret_key`, no login, no roles, no per-user data isolation. | `.env` config, scrypt password hashing, `HttpOnly`/`SameSite` cookies, `WHERE user_id = ?` on every query. |
| **Accessibility** | Low-contrast muted labels (`#c4c2d4`), dead `href="#"` buttons, no landmarks. | Skip-to-content link, semantic landmarks, `aria-current`, form labels, high-contrast status badges. |
| **Responsiveness** | No viewport meta tag; fixed `min-width: 1120px` breaks on phones. | Mobile-first CSS (`static/style.css`) with breakpoints at `640px` and `820px` and scrollable tables. |
| **Performance** | Unindexed in-memory list; no caching for external requests. | SQLite WAL mode with indexes, 6-hour Frankfurter rate cache, single-transaction batch inserts. |
| **Tests** | 0 tests; fails all 4 checks in `ai-slop/test_slop_comparison.py`. | 179 passing `unittest` tests (`tests/`) covering stages, models, exceptions, API, routes, and mocked external APIs. |
| **Documentation** | None. | 17-section `README.md`, Mermaid pipeline diagram (`docs/pipeline.md`), `/architecture`, `/compare`, and `.env.example`. |

### Proof with tests

```bash
python -m unittest ai-slop/test_slop_comparison.py -v
```

Output saved in [docs/slop-test-results.txt](docs/slop-test-results.txt):
- **Engineered system:** **4 / 4 passed** (returns `401` without sign-in, returns `400` on negative amount, imports 2 valid rows & rejects 13 malformed/duplicate rows, passes viewport and dead-link checks).
- **AI slop version:** **4 / 4 failed** (returns `200` without auth, accepts invalid JSON with `200`, imports all 15 malformed/duplicate rows, fails mobile viewport and dead-link checks).

## 16. AI usage disclosure

| Tool | Used for |
|---|---|
| Claude Code (Anthropic) | Restructuring the app to the ELEC4 guide: user accounts and roles, the `models/`, `pipeline/` and `services/` packages, the REST API, the Frankfurter integration, the unittest suite, the architecture page and initial README. |
| Google Antigravity | Auditing against the ELEC4 guide, seeding the local database, creating the `ai-slop/` comparison baseline and test proof, adding `/compare`, fixing mobile header wrapping, and capturing desktop/phone screenshots. |


## 17. Contributors

| Name | GitHub username | Role |
|---|---|---|
| ACE PACOPAC| Kupalaran | Core Flask app, SQLite layer, OOP models, seeding & deployment |
| AIRISH DHYN CASTILLO| dhyncas | Processing pipeline, Frankfurter API, REST API & unit tests |
| ANTONTIO CELESTE | Skyyy001 | Analytics & recursion, UI/CSS, architecture page & AI slop comparison |