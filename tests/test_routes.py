"""Web pages: sign-in, sign-up, per-user data, admin pages, import and the pipeline page."""
import io
import os
import unittest
from datetime import date

import db
from scripts import seed
from tests.helpers import AppTestCase, PASSWORD, make_tx


class AuthPageTests(AppTestCase):
    login_as = None

    def test_pages_require_sign_in(self):
        response = self.client.get("/transactions")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        self.assertEqual(self.client.get("/healthz").get_json(), {"status": "ok"})
        self.assertEqual(self.client.get("/architecture").status_code, 200)
        self.assertEqual(self.client.get("/compare").status_code, 200)

    def test_login_success_wrong_password_and_disabled(self):
        response = self.login("alice", "nope")
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Wrong username or password", response.data)
        db.set_user_active(self.conn, self.other_id, False)
        self.assertIn(b"disabled", self.login("bob").data)
        response = self.login("ALICE")  # usernames are case-insensitive
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_login_redirects_to_next_but_not_off_site(self):
        self.assertTrue(self.client.post("/login?next=/budgets", data={"username": "alice", "password": PASSWORD})
                        .headers["Location"].endswith("/budgets"))
        self.logout()
        response = self.client.post("/login?next=//evil.example", data={"username": "alice", "password": PASSWORD})
        self.assertEqual(response.headers["Location"], "/")

    def test_register_new_user_then_use_app(self):
        response = self.client.post("/register", data={"username": "newbie", "full_name": "new user",
                                                       "password": "secret123", "confirm": "secret123"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.get_user_by_username(self.conn, "newbie")["role"], "member")
        self.assertEqual(self.client.post("/transactions/new", data=make_tx()).status_code, 302)
        self.logout()
        self.assertEqual(self.login("newbie", "secret123").status_code, 302)

    def test_register_validation_and_duplicate(self):
        response = self.client.post("/register", data={"username": "x", "full_name": "", "password": "123",
                                                       "confirm": "123"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Username must be", response.data)
        response = self.client.post("/register", data={"username": "alice", "full_name": "A", "password": "secret123",
                                                       "confirm": "secret123"})
        self.assertIn(b"already taken", response.data)

    def test_logout_and_deleted_user_session(self):
        self.login("alice")
        self.logout()
        self.assertEqual(self.client.get("/").status_code, 302)
        self.login("bob")
        db.delete_user(self.conn, self.other_id)
        self.assertEqual(self.client.get("/").status_code, 302)  # session dropped


class PageTests(AppTestCase):
    def test_empty_dashboard_shows_welcome(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome", response.data)

    def test_all_pages_render_with_demo_data(self):
        seed.seed_demo_data(self.conn, self.user_id)
        for url in ["/", "/transactions", "/budgets", "/recurring", "/import", "/transactions/new", "/pipeline",
                    "/transactions?month=2026-01&category=Food&type=expense", "/?month=2020-01"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        page = self.client.get("/").data
        self.assertIn(b"data:image/png;base64,", page)
        self.assertIn(b"Needs, wants", page)

    def test_invalid_month_query_is_ignored(self):
        response = self.client.get("/?month=garbage", follow_redirects=True)
        self.assertIn(b"Ignored invalid month", response.data)

    def test_create_transaction_in_pesos_and_foreign_currency(self):
        response = self.client.post("/transactions/new", data=make_tx(amount="1,200.00"), follow_redirects=True)
        self.assertIn(b"Transaction added", response.data)
        self.client.post("/transactions/new", data=make_tx(amount="10", currency="USD", note="Game"))
        rows = {r["note"]: r for r in db.list_transactions(self.conn, self.user_id)}
        self.assertEqual(rows["Lunch"]["amount"], 1200.0)
        self.assertEqual((rows["Game"]["amount"], rows["Game"]["original_amount"], rows["Game"]["currency"]),
                         (640.8, 10.0, "USD"))
        self.assertIn(b"USD 10.00", self.client.get("/transactions").data)

    def test_create_transaction_validation_errors(self):
        response = self.client.post("/transactions/new", data=make_tx(amount="abc", date="nope", category="X"))
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"not a valid number", response.data)
        self.assertIn(b"not a valid date", response.data)
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 0)

    def test_edit_and_delete_transaction(self):
        tx_id = db.add_transaction(self.conn, self.user_id, make_tx())
        self.assertEqual(self.client.get(f"/transactions/{tx_id}/edit").status_code, 200)
        self.assertEqual(self.client.post(f"/transactions/{tx_id}/edit", data=make_tx(amount="-3")).status_code, 400)
        self.assertEqual(self.client.post(f"/transactions/{tx_id}/edit",
                                          data=make_tx(amount="75", note="Edited")).status_code, 302)
        self.assertEqual(db.get_transaction(self.conn, self.user_id, tx_id)["note"], "Edited")
        self.client.post(f"/transactions/{tx_id}/delete")
        self.assertIsNone(db.get_transaction(self.conn, self.user_id, tx_id))

    def test_other_users_rows_are_404(self):
        bobs = db.add_transaction(self.conn, self.other_id, make_tx(note="BOB-ONLY"))
        self.assertEqual(self.client.get(f"/transactions/{bobs}/edit").status_code, 404)
        self.assertEqual(self.client.post(f"/transactions/{bobs}/delete").status_code, 404)
        self.assertNotIn(b"BOB-ONLY", self.client.get("/transactions").data)

    def test_transactions_filter(self):
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-11-01", note="NOVEMBER-ROW"))
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-01", note="DECEMBER-ROW"))
        page = self.client.get("/transactions?month=2026-12").data
        self.assertIn(b"DECEMBER-ROW", page)
        self.assertNotIn(b"NOVEMBER-ROW", page)

    def test_budget_set_and_warning_on_dashboard(self):
        month = date.today().strftime("%Y-%m")
        self.client.post("/budgets", data={"category": "Food", "limit": "1000"})
        self.assertEqual(db.get_budgets(self.conn, self.user_id), {"Food": 1000})
        db.add_transaction(self.conn, self.user_id, make_tx(date=f"{month}-01", amount=850))
        page = self.client.get("/").data.decode()
        self.assertTrue("Near limit" in page and "85.0%" in page)
        db.add_transaction(self.conn, self.user_id, make_tx(date=f"{month}-01", amount=300))
        page = self.client.get("/").data.decode()
        self.assertTrue("Over limit" in page and "over budget" in page)

    def test_budget_rejects_bad_input_and_delete(self):
        response = self.client.post("/budgets", data={"category": "Food", "limit": "zero"}, follow_redirects=True)
        self.assertIn(b"not a valid number", response.data)
        self.client.post("/budgets", data={"category": "Salary/Allowance", "limit": "100"})
        self.assertEqual(db.get_budgets(self.conn, self.user_id), {})
        db.set_budget(self.conn, self.user_id, "Food", 100)
        self.client.post("/budgets/Food/delete")
        self.assertEqual(db.get_budgets(self.conn, self.user_id), {})

    def test_recurring_add_apply_toggle_delete(self):
        response = self.client.post("/recurring", data={"name": "Rent", "amount": "4000", "category": "Rent",
                                                        "frequency": "monthly", "billing_date": "2026-01-01"})
        self.assertEqual(response.status_code, 302)
        [rule] = db.list_recurring(self.conn, self.user_id)
        month = date.today().strftime("%Y-%m")
        self.client.post("/recurring/apply", data={"month": month})
        self.client.post("/recurring/apply", data={"month": month})
        self.assertEqual(len(db.list_transactions(self.conn, self.user_id, month=month)), 1)
        self.client.post(f"/recurring/{rule['id']}/toggle")
        self.assertEqual(db.get_recurring(self.conn, self.user_id, rule["id"])["active"], 0)
        self.client.post(f"/recurring/{rule['id']}/delete")
        self.assertIsNone(db.get_recurring(self.conn, self.user_id, rule["id"]))
        self.assertEqual(self.client.post("/recurring/999/toggle").status_code, 404)

    def test_recurring_invalid_form(self):
        response = self.client.post("/recurring", data={"name": "", "amount": "-1", "category": "Rent",
                                                        "frequency": "monthly", "billing_day": "99"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(db.list_recurring(self.conn, self.user_id), [])

    def test_export_csv_filtered(self):
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-11-01"))
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-01", category="Transport"))
        db.add_transaction(self.conn, self.other_id, make_tx(date="2026-12-01"))
        response = self.client.get("/export.csv?month=2026-12")
        self.assertEqual(response.mimetype, "text/csv")
        self.assertIn("transactions_2026-12.csv", response.headers["Content-Disposition"])
        lines = response.data.decode().strip().splitlines()
        self.assertEqual(lines[0], "date,type,category,amount,note,currency")
        self.assertEqual(len(lines), 2)
        self.assertIn("Transport", lines[1])

        excel_res = self.client.get("/export.csv?month=2026-12&format=excel")
        self.assertEqual(excel_res.status_code, 200)
        excel_text = excel_res.data.decode("utf-8-sig")
        self.assertIn("12/01/2026,expense,Transport", excel_text)

    def test_demo_load_and_clear_only_touch_own_data(self):
        db.add_transaction(self.conn, self.other_id, make_tx())
        self.client.post("/demo/load")
        self.assertGreater(db.count_transactions(self.conn, self.user_id), 50)
        self.client.post("/demo/clear")
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 0)
        self.assertEqual(db.count_transactions(self.conn, self.other_id), 1)


class ImportAndPipelinePageTests(AppTestCase):
    def upload(self, content, filename="data.csv"):
        return self.client.post("/import", data={"file": (io.BytesIO(content), filename)},
                                content_type="multipart/form-data")

    def test_import_success_with_report(self):
        response = self.upload(b"date,type,category,amount,note\n"
                               b"2026-12-01,income,Salary/Allowance,8000,Pay\n"
                               b"2026-12-02,expense,Food,abc,Broken\n")
        self.assertEqual(response.status_code, 200)
        page = response.data.decode()
        self.assertIn("Imported 1 of 2 rows", page)
        self.assertIn("not a valid number", page)
        self.assertIn("Validate", page)
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 1)

    def test_import_excel_formatted_dates(self):
        response = self.upload(b"date,type,category,amount,note\n"
                               b"12/1/2026,income,Salary/Allowance,5000,Slash date\n"
                               b"02-Dec-2026,expense,Food,120,Named month\n")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Imported 2 of 2 rows", response.data)
        dates = {r["date"] for r in db.list_transactions(self.conn, self.user_id)}
        self.assertEqual(dates, {"2026-12-01", "2026-12-02"})

    def test_import_failures(self):
        response = self.upload(b"when,how_much\n2026-12-01,5\n")
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Missing required column", response.data)
        self.assertEqual(self.upload(b"hello", "notes.txt").status_code, 400)
        self.assertEqual(self.client.post("/import", data={}, content_type="multipart/form-data").status_code, 400)
        response = self.upload(b"\xff\xfe\x00\x81\x00")
        self.assertIn(b"UTF-8", response.data)
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 0)

    def test_sample_csv_download_imports_cleanly(self):
        sample = self.client.get("/import/sample.csv").data
        self.upload(sample)
        self.assertGreaterEqual(db.count_transactions(self.conn, self.user_id), 20)

    def test_pipeline_page_runs_and_shows_last_run(self):
        self.assertIn(b"No runs yet", self.client.get("/pipeline").data)
        response = self.client.post("/pipeline/run-sample", data={"file": "malformed"}, follow_redirects=True)
        page = response.data.decode()
        self.assertIn("Run #", page)
        self.assertIn("rejected row", page)
        self.assertIn("flowchart LR", page)


class AdminPageTests(AppTestCase):
    def test_member_cannot_open_admin_pages(self):
        self.assertEqual(self.client.get("/admin/users").status_code, 403)
        self.assertEqual(self.client.post(f"/admin/users/{self.other_id}/delete").status_code, 403)

    def test_admin_manages_users(self):
        self.logout()
        self.login("boss")
        page = self.client.get("/admin/users?role=member").data.decode()
        self.assertIn("alice", page)
        self.assertNotIn(">boss<", page)
        self.client.post(f"/admin/users/{self.other_id}/toggle")
        self.assertEqual(db.get_user(self.conn, self.other_id)["active"], 0)
        self.client.post(f"/admin/users/{self.admin_id}/toggle")          # cannot disable self
        self.assertEqual(db.get_user(self.conn, self.admin_id)["active"], 1)
        self.client.post(f"/admin/users/{self.other_id}/delete")
        self.assertIsNone(db.get_user(self.conn, self.other_id))
        self.assertEqual(self.client.post("/admin/users/999/delete").status_code, 404)
        self.assertEqual(self.client.get("/pipeline?scope=all").status_code, 200)

    def test_admin_users_pagination(self):
        from models import User
        pw_hash = User.hash_password(PASSWORD)
        for idx in range(1, 13):
            db.add_user(self.conn, f"u{idx:02d}", f"User {idx:02d}", pw_hash)
        self.logout()
        self.login("boss")
        page1 = self.client.get("/admin/users?page=1").data.decode()
        self.assertIn("page 1 of 2", page1)
        self.assertIn("Showing 1–10 of 15 users", page1)
        page2 = self.client.get("/admin/users?page=2").data.decode()
        self.assertIn("page 2 of 2", page2)
        self.assertIn("Showing 11–15 of 15 users", page2)
        clamped = self.client.get("/admin/users?page=99").data.decode()
        self.assertIn("page 2 of 2", clamped)


class StartupAndCliTests(AppTestCase):
    def test_seed_on_startup(self):
        from app import create_app
        path = os.path.join(self.tmp, "seeded.db")
        create_app({"TESTING": True, "DATABASE": path, "SEED_DEMO": True, "SEED_USERS_PER_ROLE": 2})
        conn = db.connect(path)
        try:
            self.assertEqual(db.count_users(conn, "member"), 2)
            self.assertEqual(db.count_users(conn, "admin"), 2)
            self.assertGreater(db.count_transactions(conn), 0)
        finally:
            conn.close()

    def test_cli_commands(self):
        runner = self.app.test_cli_runner()
        self.assertIn("Seeded", runner.invoke(args=["seed-demo", "--users", "1"]).output)
        csv_path = os.path.join(self.tmp, "out.csv")
        self.assertIn("Wrote", runner.invoke(args=["export-csv", csv_path]).output)
        self.assertTrue(os.path.exists(csv_path))
        runner.invoke(args=["export-charts", os.path.join(self.tmp, "charts")])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "charts", "category.png")))
        self.assertIn("No user", runner.invoke(args=["export-csv", csv_path, "--user", "ghost"]).output)
        runner.invoke(args=["export-docs", os.path.join(self.tmp, "docs")])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "docs", "architecture.html")))
        with open(os.path.join(self.tmp, "docs", "pipeline.md"), encoding="utf-8") as handle:
            self.assertIn("```mermaid", handle.read())


if __name__ == "__main__":
    unittest.main()
