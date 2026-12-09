"""Database layer: CRUD, per-user isolation, constraints, migration and the pipeline log."""
import os
import sqlite3
import unittest

import db
from errors import DatabaseError, DuplicateUserError
from tests.helpers import DBTestCase, PASSWORD_HASH, make_tx


class SchemaTests(DBTestCase):
    def test_schema_init_is_idempotent(self):
        db.init_db(self.conn)  # second run must not fail
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"users", "transactions", "budgets", "recurring", "pipeline_runs",
                              "pipeline_stage_logs", "pipeline_rejects"}, tables)

    def test_connect_creates_missing_folder(self):
        path = os.path.join(self.tmp, "nested", "dir", "x.db")
        connection = db.connect(path)
        db.init_db(connection)
        connection.close()
        self.assertTrue(os.path.exists(path))

    def test_old_single_user_database_is_upgraded(self):
        path = os.path.join(self.tmp, "old.db")
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE transactions (id INTEGER PRIMARY KEY, date TEXT);"
                          "INSERT INTO transactions (date) VALUES ('2026-01-01');")
        old.close()
        connection = db.connect(path)
        db.init_db(connection)
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transactions)")}
        self.assertIn("user_id", columns)
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        connection.close()


class UserTests(DBTestCase):
    def test_add_and_find_user_case_insensitive(self):
        self.assertEqual(db.get_user_by_username(self.conn, "ALICE")["id"], self.user_id)
        self.assertIsNone(db.get_user_by_username(self.conn, "nobody"))

    def test_duplicate_username_raises(self):
        with self.assertRaises(DuplicateUserError):
            db.add_user(self.conn, "Alice", "Other", PASSWORD_HASH)

    def test_bad_role_rejected(self):
        with self.assertRaises(DatabaseError):
            db.add_user(self.conn, "eve", "Eve", PASSWORD_HASH, role="superuser")

    def test_list_count_disable_and_delete_cascade(self):
        admin = self.add_user("boss", role="admin")
        db.add_transaction(self.conn, self.user_id, make_tx())
        db.set_budget(self.conn, self.user_id, "Food", 100)
        self.assertEqual(db.count_users(self.conn, "admin"), 1)
        users = {u["username"]: u for u in db.list_users(self.conn)}
        self.assertEqual(users["alice"]["transaction_count"], 1)
        self.assertNotIn("password_hash", users["alice"])
        self.assertEqual([u["username"] for u in db.list_users(self.conn, search="bos")], ["boss"])
        self.assertTrue(db.set_user_active(self.conn, admin, False))
        self.assertEqual(db.get_user(self.conn, admin)["active"], 0)
        self.assertTrue(db.delete_user(self.conn, self.user_id))
        self.assertEqual(db.count_transactions(self.conn), 0)       # ON DELETE CASCADE
        self.assertEqual(db.get_budgets(self.conn, self.user_id), {})


class TransactionTests(DBTestCase):
    def test_add_get_update_delete(self):
        tx_id = db.add_transaction(self.conn, self.user_id, make_tx())
        stored = db.get_transaction(self.conn, self.user_id, tx_id)
        self.assertEqual((stored["amount"], stored["category"], stored["currency"]), (150.0, "Food", "PHP"))
        self.assertTrue(db.update_transaction(self.conn, self.user_id, tx_id, make_tx(amount=99.5, note="Dinner")))
        self.assertEqual(db.get_transaction(self.conn, self.user_id, tx_id)["note"], "Dinner")
        self.assertTrue(db.delete_transaction(self.conn, self.user_id, tx_id))
        self.assertIsNone(db.get_transaction(self.conn, self.user_id, tx_id))
        self.assertFalse(db.delete_transaction(self.conn, self.user_id, tx_id))  # already gone

    def test_users_cannot_touch_each_others_rows(self):
        bob = self.add_user("bob")
        tx_id = db.add_transaction(self.conn, self.user_id, make_tx())
        self.assertIsNone(db.get_transaction(self.conn, bob, tx_id))
        self.assertFalse(db.update_transaction(self.conn, bob, tx_id, make_tx(amount=1)))
        self.assertFalse(db.delete_transaction(self.conn, bob, tx_id))
        self.assertEqual(db.list_transactions(self.conn, bob), [])
        self.assertEqual(db.get_transaction(self.conn, self.user_id, tx_id)["amount"], 150.0)

    def test_constraints_raise_database_error(self):
        with self.assertRaises(DatabaseError):
            db.add_transaction(self.conn, self.user_id, make_tx(amount=-5))
        with self.assertRaises(DatabaseError):
            db.add_transaction(self.conn, self.user_id, make_tx(type="refund"))
        with self.assertRaises(DatabaseError):
            db.add_transaction(self.conn, 999, make_tx())  # no such user (foreign key)

    def test_list_filters_and_paging(self):
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-11-05"))
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-01", category="Transport"))
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-02", type="income",
                                                            category="Salary/Allowance", amount=5000))
        uid = self.user_id
        self.assertEqual(len(db.list_transactions(self.conn, uid)), 3)
        self.assertEqual(len(db.list_transactions(self.conn, uid, month="2026-12")), 2)
        self.assertEqual(len(db.list_transactions(self.conn, uid, category="Transport")), 1)
        self.assertEqual(len(db.list_transactions(self.conn, uid, type_="income")), 1)
        self.assertEqual(db.list_transactions(self.conn, uid, limit=1)[0]["date"], "2026-12-02")
        self.assertEqual(db.list_transactions(self.conn, uid, limit=1, offset=2)[0]["date"], "2026-11-05")
        self.assertEqual(db.list_months(self.conn, uid), ["2026-12", "2026-11"])


class BudgetAndRecurringTests(DBTestCase):
    def test_budgets_upsert_order_and_isolation(self):
        db.set_budget(self.conn, self.user_id, "Food", 3000)
        db.set_budget(self.conn, self.user_id, "Overall", 10000)
        db.set_budget(self.conn, self.user_id, "Food", 3500)  # update, not duplicate
        bob = self.add_user("bob")
        db.set_budget(self.conn, bob, "Food", 1)
        budgets = db.get_budgets(self.conn, self.user_id)
        self.assertEqual(budgets, {"Overall": 10000, "Food": 3500})
        self.assertEqual(list(budgets)[0], "Overall")
        self.assertTrue(db.delete_budget(self.conn, self.user_id, "Food"))
        self.assertEqual(db.get_budgets(self.conn, bob), {"Food": 1})

    def test_budget_must_be_positive(self):
        with self.assertRaises(DatabaseError):
            db.set_budget(self.conn, self.user_id, "Food", 0)

    def test_recurring_crud(self):
        rule_id = db.add_recurring(self.conn, self.user_id, {
            "name": "Rent", "amount": 4000, "category": "Rent", "frequency": "monthly",
            "billing_day": 5, "start_date": "2026-01-01"})
        self.assertEqual(db.get_recurring(self.conn, self.user_id, rule_id)["active"], 1)
        db.set_recurring_active(self.conn, self.user_id, rule_id, False)
        self.assertEqual(db.list_recurring(self.conn, self.user_id, active_only=True), [])
        self.assertTrue(db.delete_recurring(self.conn, self.user_id, rule_id))
        self.assertIsNone(db.get_recurring(self.conn, self.user_id, rule_id))

    def test_clear_user_data_keeps_account_and_others(self):
        bob = self.add_user("bob")
        db.add_transaction(self.conn, self.user_id, make_tx())
        db.add_transaction(self.conn, bob, make_tx())
        db.set_budget(self.conn, self.user_id, "Food", 100)
        db.clear_user_data(self.conn, self.user_id)
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 0)
        self.assertEqual(db.count_transactions(self.conn, bob), 1)
        self.assertIsNotNone(db.get_user(self.conn, self.user_id))
        db.clear_all(self.conn)
        self.assertEqual(db.table_counts(self.conn)["users"], 0)


class PipelineLogTests(DBTestCase):
    def test_save_and_read_run(self):
        summary = {"source": "x.csv", "status": "partial", "records_in": 3, "records_out": 2, "rejected": 1,
                   "duration_ms": 5.0, "message": "ok"}
        stages = [{"stage": "Acquire", "status": "done", "records_in": 3, "records_out": 3, "errors": 0,
                   "duration_ms": 1.0}]
        rejects = [{"line": 4, "stage": "Validate", "reason": "bad"}]
        run_id = db.save_pipeline_run(self.conn, self.user_id, summary, stages, rejects)
        run = db.get_pipeline_run(self.conn, run_id, user_id=self.user_id)
        self.assertEqual(run["username"], "alice")
        self.assertEqual(run["stages"][0]["stage"], "Acquire")
        self.assertEqual(run["rejects"], [{"line": 4, "stage": "Validate", "reason": "bad"}])
        self.assertIsNone(db.get_pipeline_run(self.conn, run_id, user_id=self.add_user("bob")))
        self.assertEqual(len(db.list_pipeline_runs(self.conn)), 1)


if __name__ == "__main__":
    unittest.main()
