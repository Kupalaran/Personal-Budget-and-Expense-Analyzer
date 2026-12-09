"""Frankfurter client. The real HTTP call is replaced with unittest.mock.patch,
so these tests never need the internet and always behave the same."""
import unittest
from unittest import mock

import requests

from errors import CurrencyServiceError
from services.currency import FixedRateProvider, FrankfurterProvider, RateProvider
from tests import helpers  # noqa: F401  (sets sys.path)

PAYLOAD = {"amount": 1.0, "base": "USD", "date": "2026-12-04", "rates": {"PHP": 64.08, "EUR": 0.93}}


def fake_response(status=200, payload=PAYLOAD):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(f"{status} error")
    return response


class FrankfurterTests(unittest.TestCase):
    def setUp(self):
        self.provider = FrankfurterProvider(base_url="https://example.test/v1")

    @mock.patch("services.currency.requests.get")
    def test_convert_success(self, get):
        get.return_value = fake_response()
        result = self.provider.convert(10, "usd")
        self.assertEqual((result["converted"], result["rate"], result["date"]), (640.8, 64.08, "2026-12-04"))
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://example.test/v1/latest")
        self.assertEqual(kwargs["params"]["base"], "USD")
        self.assertEqual(kwargs["timeout"], self.provider.timeout)   # always a timeout

    @mock.patch("services.currency.requests.get")
    def test_rates_are_cached(self, get):
        get.return_value = fake_response()
        self.provider.get_rate("USD")
        self.provider.get_rate("USD", "EUR")
        self.assertEqual(get.call_count, 1)

    @mock.patch("services.currency.requests.get")
    def test_same_currency_needs_no_call(self, get):
        self.assertEqual(self.provider.get_rate("PHP", "PHP")["rate"], 1.0)
        get.assert_not_called()

    @mock.patch("services.currency.requests.get", side_effect=requests.Timeout("slow"))
    def test_timeout_is_retried_then_raises(self, get):
        with self.assertRaisesRegex(CurrencyServiceError, "did not answer"):
            self.provider.get_rate("USD")
        self.assertEqual(get.call_count, self.provider.max_attempts)

    @mock.patch("services.currency.requests.get")
    def test_retry_succeeds_on_second_attempt(self, get):
        get.side_effect = [requests.ConnectionError("down"), fake_response()]
        self.assertEqual(self.provider.get_rate("USD")["rate"], 64.08)

    @mock.patch("services.currency.requests.get")
    def test_rate_limit_is_not_retried(self, get):
        get.return_value = fake_response(status=429)
        with self.assertRaisesRegex(CurrencyServiceError, "rate limit"):
            self.provider.get_rate("USD")
        self.assertEqual(get.call_count, 1)

    @mock.patch("services.currency.requests.get")
    def test_http_error_and_bad_json(self, get):
        get.return_value = fake_response(status=500)
        with self.assertRaisesRegex(CurrencyServiceError, "returned an error"):
            self.provider.get_rate("USD")
        get.return_value = fake_response(payload={"unexpected": True})
        with self.assertRaisesRegex(CurrencyServiceError, "unexpected answer"):
            self.provider.get_rate("USD")

    @mock.patch("services.currency.requests.get")
    def test_stale_cache_used_when_api_fails(self, get):
        get.return_value = fake_response()
        self.provider.get_rate("USD")
        self.provider.cache_seconds = 0              # cache expired
        get.side_effect = requests.ConnectionError("down")
        with self.assertLogs("services.currency", "WARNING"):
            info = self.provider.get_rate("USD")
        self.assertEqual((info["rate"], info["stale"]), (64.08, True))
        self.assertIn("did not answer", self.provider.last_error)

    @mock.patch("services.currency.requests.get")
    def test_missing_target_currency(self, get):
        get.return_value = fake_response()
        with self.assertRaisesRegex(CurrencyServiceError, "No exchange rate"):
            self.provider.get_rate("USD", "JPY")


class FixedProviderTests(unittest.TestCase):
    def test_fixed_rates_both_directions(self):
        provider = FixedRateProvider({"USD": 50.0})
        self.assertEqual(provider.convert(2, "USD")["converted"], 100.0)
        self.assertEqual(provider.get_rate("PHP", "USD")["rate"], 0.02)
        with self.assertRaises(CurrencyServiceError):
            provider.get_rate("EUR")

    def test_interface_must_be_implemented(self):
        with self.assertRaises(NotImplementedError):
            RateProvider().get_rate("USD")


if __name__ == "__main__":
    unittest.main()
