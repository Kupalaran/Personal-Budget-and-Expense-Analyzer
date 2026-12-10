"""Shared test setup: every test gets its own temporary SQLite file.

Run all tests with:  python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

# Make the project root importable when running from any folder.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import db  # noqa: E402
from app import create_app  # noqa: E402
from models import User  # noqa: E402
from services import currency  # noqa: E402

PASSWORD = "Passw0rd!"
PASSWORD_HASH = User.hash_password(PASSWORD)  # hashing is slow on purpose: do it once


def make_tx(**overrides):
    data = {"date": "2026-12-03", "type": "expense", "category": "Food", "amount": 150.0, "note": "Lunch"}
    data.update(overrides)
    return data


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)


class DBTestCase(TempDirTestCase):
    """A fresh database with one member account (self.user_id)."""

    def setUp(self):
        super().setUp()
        self.db_path = os.path.join(self.tmp, "test.db")
        self.conn = db.connect(self.db_path)
        self.addCleanup(self.conn.close)
        db.init_db(self.conn)
        self.user_id = db.add_user(self.conn, "alice", "Alice Reyes", PASSWORD_HASH)

    def add_user(self, username, role="member"):
        return db.add_user(self.conn, username, username.title(), PASSWORD_HASH, role=role)


class AppTestCase(TempDirTestCase):
    """A test app + client. Exchange rates come from FixedRateProvider (no internet)."""

    login_as = "alice"

    def setUp(self):
        super().setUp()
        currency.set_provider(currency.FixedRateProvider())
        self.addCleanup(currency.set_provider, None)
        self.app = create_app({"TESTING": True, "DATABASE": os.path.join(self.tmp, "app.db"),
                               "SECRET_KEY": "test", "SEED_DEMO": False, "REPORT_DIR": self.tmp})
        self.client = self.app.test_client()
        self.conn = db.connect(self.app.config["DATABASE"])
        self.addCleanup(self.conn.close)
        self.user_id = db.add_user(self.conn, "alice", "Alice Reyes", PASSWORD_HASH)
        self.admin_id = db.add_user(self.conn, "boss", "Bea Boss", PASSWORD_HASH, role="admin")
        self.other_id = db.add_user(self.conn, "bob", "Bob Santos", PASSWORD_HASH)
        if self.login_as:
            self.login(self.login_as)

    def login(self, username, password=PASSWORD):
        return self.client.post("/login", data={"username": username, "password": password})

    def logout(self):
        return self.client.post("/logout")
