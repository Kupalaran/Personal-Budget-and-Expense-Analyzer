"""Unit tests for QuickChart integration, email validation, and monthly report emails."""
import os
import smtplib
import unittest
from unittest.mock import MagicMock, patch

import requests

import config
import db
from errors import EmailServiceError, QuickChartServiceError
from services import quickchart, report_email
from tests.helpers import AppTestCase, make_tx
from validation import parse_email


def _mock_response(status=200, payload=None):
    res = MagicMock()
    res.status_code = status
    res.json.return_value = payload if payload is not None else {}
    if status >= 400:
        res.raise_for_status.side_effect = requests.HTTPError(f"{status} error", response=res)
    else:
        res.raise_for_status.return_value = None
    return res


class StubChartProvider(quickchart.ChartImageProvider):
    def __init__(self, url="https://quickchart.io/chart/render/stub123", fail=False):
        self.url = url
        self.fail = fail

    def create_chart_url(self, chart_config, width=640, height=340):
        if self.fail:
            raise QuickChartServiceError("QuickChart unavailable: test outage.")
        return self.url


class QuickChartTests(unittest.TestCase):
    def setUp(self):
        self.client = quickchart.QuickChartClient(base_url="https://quickchart.io", timeout=2, max_attempts=2)
        self.sample_cfg = quickchart.build_spending_chart_config({"Food": 500.0, "Rent": 3000.0}, "December 2026")

    def test_interface_must_be_implemented(self):
        with self.assertRaises(NotImplementedError):
            quickchart.ChartImageProvider().create_chart_url({})

    def test_empty_breakdown_returns_none_without_http(self):
        with patch("services.quickchart.requests.post") as mock_post:
            self.assertIsNone(quickchart.create_spending_chart_url({}, "December 2026", client=self.client))
            mock_post.assert_not_called()

    def test_create_chart_url_and_cache(self):
        reply = _mock_response(200, {"success": True, "url": "https://quickchart.io/chart/render/abc"})
        with patch("services.quickchart.requests.post", return_value=reply) as mock_post:
            first = self.client.create_chart_url(self.sample_cfg)
            second = self.client.create_chart_url(self.sample_cfg)
        self.assertEqual(first, "https://quickchart.io/chart/render/abc")
        self.assertEqual(second, first)
        self.assertEqual(mock_post.call_count, 1)

    def test_timeout_retried_then_raises(self):
        with patch("services.quickchart.requests.post", side_effect=requests.Timeout("slow")) as mock_post:
            with self.assertRaises(QuickChartServiceError):
                self.client.create_chart_url(self.sample_cfg)
        self.assertEqual(mock_post.call_count, 2)

    def test_rate_limit_not_retried(self):
        with patch("services.quickchart.requests.post", return_value=_mock_response(429)) as mock_post:
            with self.assertRaises(QuickChartServiceError) as ctx:
                self.client.create_chart_url(self.sample_cfg)
        self.assertEqual(mock_post.call_count, 1)
        self.assertIn("rate limit", str(ctx.exception))

    def test_bad_json_raises(self):
        with patch("services.quickchart.requests.post", return_value=_mock_response(200, {"success": False})):
            with self.assertRaises(QuickChartServiceError):
                self.client.create_chart_url(self.sample_cfg)


class EmailValidationAndDeliveryTests(unittest.TestCase):
    def test_parse_email_valid_and_invalid(self):
        self.assertEqual(parse_email("  student@psu.edu.ph "), "student@psu.edu.ph")
        for bad in ("", "no-at-sign", "user@nodot", "bad space@example.com", "@example.com", "a@.com"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_email(bad)

    def test_resend_delivery_success_and_error(self):
        with patch.object(config, "RESEND_API_KEY", "re_test_123"), \
             patch.object(config, "REPORT_EMAIL_FROM", "Budget <noreply@example.com>"):
            ok_res = _mock_response(200, {"id": "msg_99"})
            with patch("services.report_email.requests.post", return_value=ok_res) as mock_post:
                result = report_email.send_report_email("user@example.com", "Subj", "<p>Hi</p>", "Hi")
            self.assertTrue(result["sent"])
            self.assertEqual(result["mode"], "resend")
            self.assertEqual(result["message_id"], "msg_99")
            self.assertEqual(mock_post.call_args.kwargs["json"]["to"], ["user@example.com"])

            with patch("services.report_email.requests.post", side_effect=requests.Timeout("down")):
                with self.assertRaises(EmailServiceError):
                    report_email.send_report_email("user@example.com", "Subj", "<p>Hi</p>", "Hi")

    def test_smtp_delivery_success_and_error(self):
        with patch.object(config, "RESEND_API_KEY", ""), \
             patch.object(config, "SMTP_HOST", "smtp.example.com"), \
             patch.object(config, "SMTP_PORT", 587):
            mock_smtp = MagicMock()
            with patch("services.report_email.smtplib.SMTP", return_value=mock_smtp):
                mock_smtp.__enter__.return_value = mock_smtp
                result = report_email.send_report_email("user@example.com", "Subj", "<p>Hi</p>", "Hi")
            self.assertTrue(result["sent"])
            self.assertEqual(result["mode"], "smtp")
            mock_smtp.send_message.assert_called_once()

            with patch("services.report_email.smtplib.SMTP", side_effect=smtplib.SMTPException("auth failed")):
                with self.assertRaises(EmailServiceError):
                    report_email.send_report_email("user@example.com", "Subj", "<p>Hi</p>", "Hi")


class ReportRouteAndApiTests(AppTestCase):
    def setUp(self):
        super().setUp()
        quickchart.set_client(StubChartProvider())
        self.addCleanup(quickchart.set_client, None)
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-03", amount=500.0, category="Food"))

    def test_report_page_renders_and_saves_preview(self):
        page = self.client.get("/report?month=2026-12")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"https://quickchart.io/chart/render/stub123", page.data)

        bad = self.client.post("/report", data={"month": "2026-12", "email": "not-an-email"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn(b"valid email", bad.data)

        with patch.object(config, "RESEND_API_KEY", ""), patch.object(config, "SMTP_HOST", ""):
            ok = self.client.post("/report", data={"month": "2026-12", "email": "alice@example.com"})
        self.assertEqual(ok.status_code, 200)
        self.assertIn(b"Preview saved for alice@example.com", ok.data)
        previews = [f for f in os.listdir(self.tmp) if f.startswith("report-email-")]
        self.assertEqual(len(previews), 1)

    def test_report_page_graceful_when_quickchart_down(self):
        quickchart.set_client(StubChartProvider(fail=True))
        page = self.client.get("/report?month=2026-12")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"QuickChart unavailable", page.data)

    def test_report_api_preview_and_email(self):
        preview = self.client.get("/api/report/preview?month=2026-12")
        self.assertEqual(preview.status_code, 200)
        body = preview.get_json()
        self.assertEqual(body["chart_url"], "https://quickchart.io/chart/render/stub123")
        self.assertIn("December 2026", body["subject"])

        bad = self.client.post("/api/report/email", json={"email": "bad", "month": "2026-12"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("email", bad.get_json()["fields"])

        with patch.object(config, "RESEND_API_KEY", ""), patch.object(config, "SMTP_HOST", ""):
            sent = self.client.post("/api/report/email", json={"email": "alice@example.com", "month": "2026-12"})
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.get_json()["delivery"]["mode"], "preview")

        with patch.object(config, "RESEND_API_KEY", "re_key"), \
             patch("services.report_email.requests.post", side_effect=requests.Timeout("timeout")):
            outage = self.client.post("/api/report/email", json={"email": "alice@example.com", "month": "2026-12"})
        self.assertEqual(outage.status_code, 503)
        self.assertIn("error", outage.get_json())
