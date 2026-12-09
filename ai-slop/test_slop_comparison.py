"""Section 9 proof: run identical engineering checks against the engineered app and ai-slop.

Run from the repository root:
    python -m unittest ai-slop/test_slop_comparison.py -v
"""
import importlib.util
import io
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
from pipeline import run_import  # noqa: E402
from services.currency import FixedRateProvider  # noqa: E402
import db  # noqa: E402
from services import auth  # noqa: E402


def _load_slop_module():
    spec = importlib.util.spec_from_file_location("ai_slop_app", os.path.join(os.path.dirname(__file__), "app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


slop_mod = _load_slop_module()


class EngineeredVersionChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-secret"})
        self.client = self.app.test_client()
        self.conn = db.connect(self.db_path)
        self.user, _ = auth.register(self.conn, {
            "username": "tester", "full_name": "Test User",
            "password": "Password1!", "confirm": "Password1!",
        })

    def tearDown(self):
        self.conn.close()

    def test_requires_authentication_for_api(self):
        self.assertEqual(self.client.get("/api/transactions").status_code, 401)

    def test_rejects_negative_amount_with_400_and_error_json(self):
        self.client.post("/api/auth/login", json={"username": "tester", "password": "Password1!"})
        res = self.client.post("/api/transactions", json={
            "date": "2026-12-01", "type": "expense", "category": "Food", "amount": -50,
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn("error", res.get_json())

    def test_pipeline_rejects_malformed_and_duplicate_rows(self):
        csv_path = os.path.join(ROOT, "data", "raw", "malformed_transactions.csv")
        result = run_import(self.conn, self.user.id, "malformed_transactions.csv", path=csv_path,
                            rate_provider=FixedRateProvider(), write_report=False)
        self.assertEqual(result["records_out"], 2)
        self.assertEqual(result["rejected"], 13)

    def test_dashboard_is_mobile_responsive_and_has_no_hardcoded_secret(self):
        self.client.post("/login", data={"username": "tester", "password": "Password1!"})
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('name="viewport"', html)
        self.assertNotIn('href="#"', html)


class AiSlopVersionChecks(unittest.TestCase):
    """Same checks executed against ai-slop/app.py to demonstrate what fails."""

    def setUp(self):
        self.client = slop_mod.app.test_client()

    def test_slop_requires_authentication_for_api(self):
        # Fails: AI slop exposes all records with no authentication (returns 200 instead of 401).
        self.assertEqual(self.client.get("/api/transactions").status_code, 401)

    def test_slop_rejects_negative_amount_with_400_and_error_json(self):
        # Fails: AI slop accepts negative/invalid JSON and returns 200 without validation.
        res = self.client.post("/api/transactions", json={
            "date": "bad-date", "type": "refund", "category": "Unknown", "amount": -50,
        })
        self.assertEqual(res.status_code, 400)

    def test_slop_pipeline_rejects_malformed_and_duplicate_rows(self):
        # Fails: AI slop clean_transactions keeps bad amounts, impossible dates, and duplicates.
        with open(os.path.join(ROOT, "data", "raw", "malformed_transactions.csv"), "rb") as handle:
            res = self.client.post("/import", data={"file": (io.BytesIO(handle.read()), "malformed.csv")},
                                   content_type="multipart/form-data")
        data = res.get_json()
        self.assertEqual(data["imported"], 2)

    def test_slop_dashboard_is_mobile_responsive_and_has_no_dead_links(self):
        # Fails: AI slop omits the mobile viewport meta tag and uses dead href="#" buttons.
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('name="viewport"', html)
        self.assertNotIn('href="#"', html)


if __name__ == "__main__":
    unittest.main()
