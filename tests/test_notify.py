import io
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from job_hunter.notify import TelegramNotifier, _format_alert
from job_hunter.models import JobRecord


class TestTelegramNotifier(unittest.TestCase):
    def setUp(self):
        self.notifier = TelegramNotifier(
            bot_token="test_token",
            chat_id="test_chat",
            timeout_seconds=5,
            max_retries=2,
            retry_backoff_seconds=0.01,
        )

    @patch("job_hunter.notify.urllib.request.urlopen")
    def test_send_text_success_first_attempt(self, mock_urlopen):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"ok": True}).encode("utf-8")
        resp.__enter__.return_value = resp
        mock_urlopen.return_value = resp

        result = self.notifier.send_text("Hello World")
        self.assertTrue(result)
        self.assertEqual(mock_urlopen.call_count, 1)

    @patch("job_hunter.notify.time.sleep")
    @patch("job_hunter.notify.urllib.request.urlopen")
    def test_send_text_recovers_after_connection_reset(self, mock_urlopen, mock_sleep):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"ok": True}).encode("utf-8")
        resp.__enter__.return_value = resp

        mock_urlopen.side_effect = [
            ConnectionResetError(54, "Connection reset by peer"),
            resp,
        ]

        result = self.notifier.send_text("Hello World")
        self.assertTrue(result)
        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(0.01)

    @patch("job_hunter.notify.time.sleep")
    @patch("job_hunter.notify.urllib.request.urlopen")
    def test_send_text_exhausts_retries_on_persistent_network_error(self, mock_urlopen, mock_sleep):
        mock_urlopen.side_effect = ConnectionResetError(54, "Connection reset by peer")

        result = self.notifier.send_text("Hello World")
        self.assertFalse(result)
        # Initial attempt + 2 retries = 3 calls
        self.assertEqual(mock_urlopen.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)

    @patch("job_hunter.notify.time.sleep")
    @patch("job_hunter.notify.urllib.request.urlopen")
    def test_send_text_retries_on_http_429(self, mock_urlopen, mock_sleep):
        err_body = json.dumps({"ok": False, "parameters": {"retry_after": 2}}).encode("utf-8")
        http_err = urllib.error.HTTPError(
            url="https://api.telegram.org",
            code=429,
            msg="Too Many Requests",
            hdrs={},
            fp=io.BytesIO(err_body),
        )

        resp = MagicMock()
        resp.read.return_value = json.dumps({"ok": True}).encode("utf-8")
        resp.__enter__.return_value = resp

        mock_urlopen.side_effect = [http_err, resp]

        result = self.notifier.send_text("Hello World")
        self.assertTrue(result)
        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(2.0)

    @patch("job_hunter.notify.urllib.request.urlopen")
    def test_send_text_does_not_retry_on_http_400(self, mock_urlopen):
        err_body = json.dumps({"ok": False, "description": "Bad Request: chat not found"}).encode("utf-8")
        http_err = urllib.error.HTTPError(
            url="https://api.telegram.org",
            code=400,
            msg="Bad Request",
            hdrs={},
            fp=io.BytesIO(err_body),
        )
        mock_urlopen.side_effect = http_err

        result = self.notifier.send_text("Hello World")
        self.assertFalse(result)
        self.assertEqual(mock_urlopen.call_count, 1)

    def test_format_alert(self):
        job = JobRecord(
            source="linkedin",
            external_id="123",
            url="https://example.com/job",
            title="AI Engineer",
            company="Acme Corp",
            location="San Francisco, CA",
            is_internship=False,
            posted_at="2026-11-01",
            description="Build LLM systems",
            compensation_type="salary",
            job_type="full_time",
            relevance_score=8.5,
            eligibility_confidence=0.9,
            eligibility_status="eligible",
            relevance_hits=["AI", "Python"],
            work_auth_signals=["CPT"],
            sponsorship_signals=["Visa"],
        )
        text = _format_alert(job)
        self.assertIn("[Full-Time Alert] AI Engineer", text)
        self.assertIn("Company: Acme Corp", text)
        self.assertIn("Location: San Francisco, CA", text)
        self.assertIn("Apply: https://example.com/job", text)
