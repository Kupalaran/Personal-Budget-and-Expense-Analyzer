"""Shareable chart images via the free QuickChart API (https://quickchart.io).

Syllabus topics: CLASSES, INHERITANCE, POLYMORPHISM, LOOPS (while, break,
continue), DICTIONARIES, EXCEPTIONS (try/except/else/finally)

* No API key is required for short-lived chart URLs via ``POST /chart/create``.
* Every request has a timeout and retries once on timeouts/connection errors.
* Responses are cached in memory by chart configuration so repeated previews
  stay fast and avoid unnecessary API calls.
"""
import hashlib
import json
import logging
import time

import requests

from config import API_MAX_ATTEMPTS, API_TIMEOUT_SECONDS, QUICKCHART_URL
from errors import QuickChartServiceError

log = logging.getLogger(__name__)
USER_AGENT = "PersonalBudgetAnalyzer/1.0 (student project)"
CHART_CACHE_SECONDS = 60 * 60


class ChartImageProvider:
    """Interface for turning a Chart.js config dict into a shareable image URL."""

    name = "chart provider"

    def create_chart_url(self, chart_config, width=640, height=340):
        raise NotImplementedError


class QuickChartClient(ChartImageProvider):
    name = "QuickChart"

    def __init__(self, base_url=QUICKCHART_URL, timeout=API_TIMEOUT_SECONDS,
                 max_attempts=API_MAX_ATTEMPTS, cache_seconds=CHART_CACHE_SECONDS):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.cache_seconds = cache_seconds
        self._cache = {}  # payload_hash -> (created_at, url)

    def create_chart_url(self, chart_config, width=640, height=340):
        """Return a hosted QuickChart PNG URL for ``chart_config``."""
        payload = {
            "chart": chart_config,
            "width": int(width),
            "height": int(height),
            "backgroundColor": "#ffffff",
            "format": "png",
        }
        cache_key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < self.cache_seconds:
            return cached[1]

        url = f"{self.base_url}/chart/create"
        attempt = 0
        problem = "unknown error"
        response = None
        while attempt < self.max_attempts:
            attempt += 1
            started = time.monotonic()
            try:
                response = requests.post(
                    url,
                    json=payload,
                    timeout=self.timeout,
                    headers={"User-Agent": USER_AGENT},
                )
                if response.status_code == 429:
                    problem = "QuickChart is busy (rate limit). Try again in a minute"
                    response = None
                    break
                response.raise_for_status()
                break
            except (requests.Timeout, requests.ConnectionError) as exc:
                problem = f"QuickChart did not answer ({type(exc).__name__})"
                response = None
                continue
            except requests.RequestException as exc:
                problem = f"QuickChart returned an error ({exc})"
                response = None
                break
            finally:
                log.info("QuickChart attempt %d took %.0f ms", attempt, (time.monotonic() - started) * 1000)

        if response is None:
            raise QuickChartServiceError(f"QuickChart unavailable: {problem}.")
        try:
            body = response.json()
            chart_url = body.get("url")
            if not body.get("success") or not isinstance(chart_url, str) or not chart_url.startswith("http"):
                raise ValueError("Missing chart url")
        except (ValueError, TypeError, AttributeError) as exc:
            raise QuickChartServiceError("QuickChart unavailable: unexpected response from service.") from exc

        self._cache[cache_key] = (time.monotonic(), chart_url)
        return chart_url


def build_spending_chart_config(breakdown, month_name, currency="₱"):
    """Build a Chart.js horizontal bar config for monthly spending by category."""
    items = sorted(breakdown.items(), key=lambda kv: kv[1], reverse=True)
    labels = [cat for cat, _ in items]
    values = [round(float(amt), 2) for _, amt in items]
    return {
        "type": "bar",
        "data": {
            "labels": labels,
            "datasets": [{
                "label": f"Spending ({currency})",
                "data": values,
                "backgroundColor": "#257de0",
                "borderRadius": 6,
            }],
        },
        "options": {
            "indexAxis": "y",
            "plugins": {
                "legend": {"display": False},
                "title": {
                    "display": True,
                    "text": f"Spending by Category · {month_name}",
                    "font": {"size": 16},
                },
            },
            "scales": {
                "x": {"beginAtZero": True},
            },
        },
    }


def create_spending_chart_url(breakdown, month_name, currency="₱", client=None):
    """Generate a shareable QuickChart URL, or None when there is no spending."""
    if not breakdown:
        return None
    config_obj = build_spending_chart_config(breakdown, month_name, currency=currency)
    return (client or get_client()).create_chart_url(config_obj)


_client = None


def get_client():
    """Shared QuickChart client (one in-memory cache per server process)."""
    global _client
    if _client is None:
        _client = QuickChartClient()
    return _client


def set_client(client):
    """Override the shared client (used by unit tests)."""
    global _client
    _client = client
