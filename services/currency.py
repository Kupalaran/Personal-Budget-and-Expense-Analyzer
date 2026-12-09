"""Currency conversion with the free Frankfurter API (https://frankfurter.dev).

Syllabus topics: CLASSES, INHERITANCE, POLYMORPHISM, LOOPS (while, break,
continue), DICTIONARIES, EXCEPTIONS (try/except/else/finally)

* No API key is needed. Calls are made from the server, never from the browser.
* Every request has a timeout. Timeouts and connection errors are retried once
  (``API_MAX_ATTEMPTS``); HTTP errors and rate limits are not retried.
* Rates are cached for 6 hours (Frankfurter publishes new rates once a working
  day). If the API is down and an older cached rate exists, that stale rate is
  used and marked ``stale``; otherwise ``CurrencyServiceError`` is raised and the
  page shows a friendly message instead of crashing.
* ``RateProvider`` is the interface. ``FrankfurterProvider`` calls the real API;
  ``FixedRateProvider`` returns fixed rates for the offline seed script and tests.
"""
import logging
import time

import requests

from config import (API_MAX_ATTEMPTS, API_TIMEOUT_SECONDS, FRANKFURTER_URL, HOME_CURRENCY,
                    RATE_CACHE_SECONDS, SUPPORTED_CURRENCIES)
from errors import CurrencyServiceError

log = logging.getLogger(__name__)
USER_AGENT = "PersonalBudgetAnalyzer/1.0 (student project)"


class RateProvider:
    """Interface: how many ``quote`` units one ``base`` unit buys."""

    name = "rate provider"

    def get_rates(self, base):
        """Return {'date': 'YYYY-MM-DD', 'rates': {code: rate}, 'stale': bool}."""
        raise NotImplementedError

    def get_rate(self, base, quote=HOME_CURRENCY):
        base, quote = base.upper(), quote.upper()
        if base == quote:
            return {"rate": 1.0, "date": None, "stale": False}
        data = self.get_rates(base)
        if quote not in data["rates"]:
            raise CurrencyServiceError(f"No exchange rate from {base} to {quote}.")
        return {"rate": float(data["rates"][quote]), "date": data["date"], "stale": data.get("stale", False)}

    def convert(self, amount, base, quote=HOME_CURRENCY):
        """Convert ``amount`` of ``base`` into ``quote``. Returns a dict for the UI and API."""
        info = self.get_rate(base, quote)
        return {
            "amount": round(float(amount), 2),
            "from": base.upper(),
            "to": quote.upper(),
            "rate": info["rate"],
            "date": info["date"],
            "stale": info["stale"],
            "converted": round(float(amount) * info["rate"], 2),
            "provider": self.name,
        }


class FrankfurterProvider(RateProvider):
    name = "Frankfurter"

    def __init__(self, base_url=FRANKFURTER_URL, timeout=API_TIMEOUT_SECONDS,
                 max_attempts=API_MAX_ATTEMPTS, cache_seconds=RATE_CACHE_SECONDS):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.cache_seconds = cache_seconds
        self._cache = {}          # base -> (fetched_at, data)
        self.last_error = None

    def get_rates(self, base):
        base = base.upper()
        cached = self._cache.get(base)
        if cached and time.monotonic() - cached[0] < self.cache_seconds:
            return cached[1]
        try:
            data = self._fetch(base)
        except CurrencyServiceError as exc:
            self.last_error = str(exc)
            if cached:  # serve the last good answer rather than failing
                log.warning("Using stale %s rates: %s", base, exc)
                return {**cached[1], "stale": True}
            raise
        else:
            self.last_error = None
            self._cache[base] = (time.monotonic(), data)
            return data

    def _fetch(self, base):
        """One API call, retried on timeouts and connection errors."""
        url = f"{self.base_url}/latest"
        params = {"base": base, "symbols": ",".join(sorted(SUPPORTED_CURRENCIES - {base}))}
        attempt = 0
        problem = "unknown error"
        response = None
        while attempt < self.max_attempts:
            attempt += 1
            started = time.monotonic()
            try:
                response = requests.get(url, params=params, timeout=self.timeout,
                                        headers={"User-Agent": USER_AGENT})
                if response.status_code == 429:
                    problem = "the exchange-rate service is busy (rate limit). Try again in a minute"
                    response = None
                    break  # retrying straight away would make the rate limit worse
                response.raise_for_status()
                break      # success
            except (requests.Timeout, requests.ConnectionError) as exc:
                problem = f"the exchange-rate service did not answer ({type(exc).__name__})"
                response = None
                continue   # try again while attempts remain
            except requests.RequestException as exc:
                problem = f"the exchange-rate service returned an error ({exc})"
                response = None
                break
            finally:
                log.info("Frankfurter %s attempt %d took %.0f ms", base, attempt,
                         (time.monotonic() - started) * 1000)

        if response is None:
            raise CurrencyServiceError(f"Exchange rate unavailable: {problem}.")
        try:
            payload = response.json()
            rates = {code: float(value) for code, value in payload["rates"].items()}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise CurrencyServiceError("Exchange rate unavailable: unexpected answer from the service.") from exc
        return {"date": payload.get("date"), "rates": rates, "stale": False}


class FixedRateProvider(RateProvider):
    """Offline provider with hard-coded rates (seed script, tests, demos without internet)."""

    name = "fixed sample rates"
    # Pesos per unit from Frankfurter on 2026-12-04. Only for sample data and tests.
    DEFAULT_TO_PHP = {"USD": 64.08, "EUR": 69.21, "JPY": 0.3979, "SGD": 49.43, "GBP": 82.97,
                      "AUD": 42.09, "KRW": 0.0486, "HKD": 8.18}

    def __init__(self, to_php=None):
        self.to_php = dict(to_php or self.DEFAULT_TO_PHP)

    def get_rates(self, base):
        base = base.upper()
        if base == HOME_CURRENCY:
            return {"date": "sample", "rates": {code: round(1 / rate, 6) for code, rate in self.to_php.items()},
                    "stale": False}
        if base not in self.to_php:
            raise CurrencyServiceError(f"No sample rate for {base}.")
        return {"date": "sample", "rates": {HOME_CURRENCY: self.to_php[base]}, "stale": False}


_provider = None


def get_provider():
    """The shared Frankfurter provider (one cache per server process)."""
    global _provider
    if _provider is None:
        _provider = FrankfurterProvider()
    return _provider


def set_provider(provider):
    """Swap the provider (tests and the offline seed use FixedRateProvider)."""
    global _provider
    _provider = provider
