"""REST API: status codes, JSON bodies, the error format, permissions and the external API."""
import io
import unittest

import db
from errors import CurrencyServiceError
from services import currency
from services.currency import RateProvider
from tests.helpers import AppTestCase, PASSWORD, make_tx


class DownProvider(RateProvider):
    name = "down"

    def get_rates(self, base):
        raise CurrencyServiceError("Exchange rate unavailable: test outage.")


class ApiAuthTests(AppTestCase):
    login_as = None

    def test_unauthenticated_requests_get_401_json(self):
        for method, url in [("get", "/api/transactions"), ("post", "/api/transactions"), ("get", "/api/summary"),
                            ("get", "/api/admin/users")]:
            with self.subTest(url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.get_json(), {"error": "Sign in first."})
        self.assertEqual(self.client.get("/api/health").get_json(), {"status": "ok"})

    def test_register_login_me_logout(self):
        response = self.client.post("/api/auth/register", json={"username": "carla", "full_name": "Carla Cruz",
                                                                "password": "secret123"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["role"], "member")
        self.assertNotIn("password_hash", response.get_json())
        self.assertEqual(self.client.get("/api/auth/me").get_json()["username"], "carla")
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        response = self.client.post("/api/auth/login", json={"username": "carla", "password": "secret123"})
        self.assertEqual(response.status_code, 200)

    def test_register_errors(self):
        response = self.client.post("/api/auth/register", json={"username": "alice", "full_name": "A",
                                                                "password": "secret123"})
        self.assertEqual(response.status_code, 409)
        response = self.client.post("/api/auth/register", json={"username": "a", "full_name": "", "password": "x"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.get_json()["fields"]), {"username", "full_name", "password"})
        self.assertEqual(self.client.post("/api/auth/register", data="nope").status_code, 400)

    def test_login_wrong_password(self):
        response = self.client.post("/api/auth/login", json={"username": "alice", "password": "bad"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "Wrong username or password."})
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
                         .status_code, 200)


class TransactionApiTests(AppTestCase):
    def test_crud_cycle(self):
        response = self.client.post("/api/transactions", json=make_tx(amount=250))
        self.assertEqual(response.status_code, 201)
        created = response.get_json()
        self.assertTrue(response.headers["Location"].endswith(f"/api/transactions/{created['id']}"))
        self.assertEqual(self.client.get(f"/api/transactions/{created['id']}").get_json()["amount"], 250.0)

        response = self.client.put(f"/api/transactions/{created['id']}", json=make_tx(amount=300, note="Dinner"))
        self.assertEqual((response.status_code, response.get_json()["note"]), (200, "Dinner"))

        listing = self.client.get("/api/transactions?month=2026-12&type=expense").get_json()
        self.assertEqual((listing["count"], listing["items"][0]["amount"]), (1, 300.0))

        self.assertEqual(self.client.delete(f"/api/transactions/{created['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/transactions/{created['id']}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/transactions/{created['id']}").status_code, 404)

    def test_validation_errors_use_one_format(self):
        response = self.client.post("/api/transactions", json={"date": "2026-12-01", "type": "expense",
                                                               "category": "Food", "amount": -5})
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body["error"], "Amount must be greater than zero.")
        self.assertEqual(body["fields"], {"amount": "Amount must be greater than zero."})
        self.assertEqual(self.client.post("/api/transactions", data="x", content_type="text/plain").status_code, 400)
        tx_id = db.add_transaction(self.conn, self.user_id, make_tx())
        self.assertEqual(self.client.put(f"/api/transactions/{tx_id}", json={"amount": "x"}).status_code, 400)

    def test_bad_query_parameters(self):
        for url in ["/api/transactions?month=2026-13", "/api/transactions?category=Crypto",
                    "/api/transactions?type=gift", "/api/transactions?limit=1000", "/api/summary?month=abc"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 400)

    def test_cannot_see_other_users_rows(self):
        bobs = db.add_transaction(self.conn, self.other_id, make_tx())
        self.assertEqual(self.client.get(f"/api/transactions/{bobs}").status_code, 404)
        self.assertEqual(self.client.put(f"/api/transactions/{bobs}", json=make_tx()).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/transactions/{bobs}").status_code, 404)
        self.assertEqual(self.client.get("/api/transactions").get_json()["count"], 0)

    def test_foreign_currency_is_converted(self):
        response = self.client.post("/api/transactions", json=make_tx(amount=10, currency="USD"))
        body = response.get_json()
        self.assertEqual((body["amount"], body["original_amount"], body["currency"]), (640.8, 10.0, "USD"))

    def test_currency_outage_returns_friendly_error(self):
        currency.set_provider(DownProvider())
        response = self.client.post("/api/transactions", json=make_tx(currency="EUR"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("test outage", response.get_json()["fields"]["currency"])
        self.assertEqual(self.client.get("/api/convert?amount=5&from=EUR").status_code, 503)
        self.assertEqual(self.client.get("/api/rates?base=EUR").status_code, 503)
        # Pesos still work while the rate service is down.
        self.assertEqual(self.client.post("/api/transactions", json=make_tx()).status_code, 201)


class OtherResourceApiTests(AppTestCase):
    def test_budgets(self):
        self.assertEqual(self.client.put("/api/budgets/Food", json={"limit": 1000}).get_json(),
                         {"category": "Food", "limit": 1000.0})
        self.assertEqual(self.client.put("/api/budgets/Salary/Allowance", json={"limit": 5}).status_code, 400)
        self.assertEqual(self.client.put("/api/budgets/Food", json={"limit": "zero"}).status_code, 400)
        items = self.client.get("/api/budgets").get_json()["items"]
        self.assertEqual(items[0]["category"], "Food")
        self.assertEqual(self.client.delete("/api/budgets/Food").status_code, 204)
        self.assertEqual(self.client.delete("/api/budgets/Food").status_code, 404)

    def test_recurring(self):
        rule = {"name": "Netflix", "amount": 549, "category": "Entertainment", "frequency": "monthly",
                "billing_day": 1, "start_date": "2026-01-01"}
        response = self.client.post("/api/recurring", json=rule)
        self.assertEqual(response.status_code, 201)
        rule_id = response.get_json()["id"]
        self.assertEqual(len(self.client.get("/api/recurring").get_json()["items"]), 1)
        applied = self.client.post("/api/recurring/apply", json={"month": "2026-11"}).get_json()
        self.assertEqual(applied, {"month": "2026-11", "created": 1})
        self.assertEqual(self.client.post("/api/recurring/apply", json={"month": "2026-11"}).get_json()["created"], 0)
        self.assertEqual(self.client.post("/api/recurring", json={**rule, "billing_day": 40}).status_code, 400)
        self.assertEqual(self.client.delete(f"/api/recurring/{rule_id}").status_code, 204)

    def test_summary(self):
        db.add_transaction(self.conn, self.user_id, make_tx(type="income", category="Salary/Allowance", amount=1000))
        db.add_transaction(self.conn, self.user_id, make_tx(amount=300))
        body = self.client.get("/api/summary?month=2026-12").get_json()
        self.assertEqual(body["totals"]["net"], 700)
        self.assertEqual(body["by_category"], {"Food": 300})
        self.assertEqual({s["name"] for s in body["needs_wants"]}, {"Needs", "Wants", "Savings"})
        self.assertEqual(len(body["trend"]), 6)

    def test_rates_and_convert(self):
        self.assertEqual(self.client.get("/api/convert?amount=2&from=USD").get_json()["converted"], 128.16)
        self.assertEqual(self.client.get("/api/convert?amount=x&from=USD").status_code, 400)
        self.assertEqual(self.client.get("/api/convert?amount=1&from=XYZ").status_code, 400)
        self.assertIn("PHP", self.client.get("/api/rates?base=USD").get_json()["rates"])

    def test_pipeline_runs(self):
        upload = {"file": (io.BytesIO(b"date,type,category,amount\n2026-12-01,expense,Food,10\n"), "x.csv")}
        response = self.client.post("/api/pipeline/runs", data=upload, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 201)
        run_id = response.get_json()["id"]
        self.assertEqual(self.client.get(f"/api/pipeline/runs/{run_id}").get_json()["records_out"], 1)
        self.assertEqual(len(self.client.get("/api/pipeline/runs").get_json()["items"]), 1)
        self.assertEqual(self.client.post("/api/pipeline/runs", json={"sample": True}).status_code, 201)
        bad = {"file": (io.BytesIO(b"nope\n1\n"), "bad.csv")}
        response = self.client.post("/api/pipeline/runs", data=bad, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Missing required column", response.get_json()["error"])
        self.assertEqual(self.client.post("/api/pipeline/runs", json={}).status_code, 400)
        self.assertEqual(self.client.get("/api/pipeline/runs/9999").status_code, 404)

    def test_unknown_endpoint_and_method_are_json(self):
        self.assertEqual(self.client.get("/api/nope").get_json(), {"error": "Not found."})
        self.assertEqual(self.client.patch("/api/transactions").status_code, 405)


class AdminApiTests(AppTestCase):
    def test_member_gets_403(self):
        self.assertEqual(self.client.get("/api/admin/users").status_code, 403)
        self.assertEqual(self.client.delete(f"/api/admin/users/{self.other_id}").status_code, 403)

    def test_admin_endpoints(self):
        self.logout()
        self.login("boss")
        body = self.client.get("/api/admin/users?role=member").get_json()
        self.assertEqual({u["username"] for u in body["items"]}, {"alice", "bob"})
        self.assertEqual(body["total"], 2)
        paged = self.client.get("/api/admin/users?role=member&limit=1&offset=1").get_json()
        self.assertEqual((paged["count"], paged["total"], paged["items"][0]["username"]), (1, 2, "bob"))
        self.assertEqual(self.client.get("/api/admin/users?limit=0").status_code, 400)
        self.assertEqual(self.client.get("/api/admin/users?role=king").status_code, 400)
        response = self.client.put(f"/api/admin/users/{self.other_id}", json={"active": False})
        self.assertEqual((response.status_code, response.get_json()["active"]), (200, 0))
        self.assertNotIn("password_hash", response.get_json())
        self.assertEqual(self.client.put(f"/api/admin/users/{self.other_id}", json={"active": "no"}).status_code, 400)
        self.assertEqual(self.client.put(f"/api/admin/users/{self.admin_id}", json={"active": False}).status_code, 409)
        self.assertEqual(self.client.delete(f"/api/admin/users/{self.admin_id}").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/admin/users/{self.other_id}").status_code, 204)
        self.assertEqual(self.client.delete(f"/api/admin/users/{self.other_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
