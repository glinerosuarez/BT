from __future__ import annotations

import unittest

from job_hunter.interstride_login import verify_interstride_session, verify_token_via_api
from job_hunter.sources.interstride import _build_row, _dedupe_rows, _raise_for_auth_wall, _search_payload
from unittest.mock import MagicMock, patch
import json


class InterstrideSourceTests(unittest.TestCase):
    @patch("job_hunter.interstride_login.urllib.request.urlopen")
    def test_verify_token_via_api_success(self, mock_urlopen):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"data": {"jobs": [{"id": 1}, {"id": 2}]}}).encode("utf-8")
        resp.__enter__.return_value = resp
        mock_urlopen.return_value = resp

        ok, msg, cnt = verify_token_via_api("valid_token")
        self.assertTrue(ok)
        self.assertEqual(cnt, 2)

    @patch("job_hunter.interstride_login.urllib.request.urlopen")
    def test_verify_token_via_api_failure(self, mock_urlopen):
        import urllib.error
        import io
        err_body = json.dumps({"errors": "Your session has expired."}).encode("utf-8")
        http_err = urllib.error.HTTPError(
            url="https://web.production.interstride.com",
            code=401,
            msg="Unauthorized",
            hdrs={},
            fp=io.BytesIO(err_body),
        )
        mock_urlopen.side_effect = http_err

        ok, msg, cnt = verify_token_via_api("expired_token")
        self.assertFalse(ok)
        self.assertEqual(cnt, 0)
        self.assertIn("session has expired", msg)
    def test_raise_for_auth_wall_detects_login_url(self) -> None:
        page = MagicMock()
        page.url = "https://student.interstride.com/login"
        with self.assertRaises(RuntimeError) as ctx:
            _raise_for_auth_wall(page)
        self.assertIn("not authenticated", str(ctx.exception))

    def test_raise_for_auth_wall_detects_missing_token(self) -> None:
        page = MagicMock()
        page.url = "https://student.interstride.com/jobs/search"
        page.evaluate.return_value = None
        with self.assertRaises(RuntimeError) as ctx:
            _raise_for_auth_wall(page)
        self.assertIn("not authenticated", str(ctx.exception))

    def test_raise_for_auth_wall_passes_when_token_present(self) -> None:
        page = MagicMock()
        page.url = "https://student.interstride.com/jobs/search"
        page.evaluate.return_value = "valid-jwt-token"
        # Should not raise
        _raise_for_auth_wall(page)

    def test_verify_interstride_session_success(self) -> None:
        page = MagicMock()
        page.evaluate.return_value = {
            "ok": True,
            "email": "student@gatech.edu",
            "school": "Georgia Tech",
            "jobs_count": 25,
        }
        ok, msg = verify_interstride_session(page)
        self.assertTrue(ok)
        self.assertIn("student@gatech.edu", msg)
        self.assertIn("25 jobs", msg)

    def test_verify_interstride_session_failure(self) -> None:
        page = MagicMock()
        page.evaluate.return_value = {
            "ok": False,
            "error": "Your session has expired.",
        }
        ok, msg = verify_interstride_session(page)
        self.assertFalse(ok)
        self.assertIn("session has expired", msg)
    def test_build_row_uses_structured_api_fields(self) -> None:
        row = _build_row(
            {
                "id": 456,
                "job_key": "job-456",
                "job_title": "Machine Learning Intern",
                "company": "Example Labs",
                "formatted_location_full": "Boston, MA",
                "date": "2026-07-20T00:00:00.000Z",
                "url": "https://careers.example.com/jobs/456",
                "ai_summary": "Build machine learning models and data pipelines with Python and SQL.",
                "visa_sponsorship": True,
                "source": "employer",
            },
            "https://student.interstride.com/jobs/search",
        )
        self.assertEqual(row["external_id"], "456")
        self.assertIn("data pipelines", row["description"])
        self.assertIn("Sponsorship available", row["description"])
        self.assertEqual(row["source_metadata"]["external_apply_url"], "https://careers.example.com/jobs/456")

    def test_search_payload_uses_keyword_query_parameter(self) -> None:
        payload = _search_payload("https://student.interstride.com/jobs/search?keyword=data%20engineer%20intern")
        self.assertEqual(payload["search"], "data engineer intern")
        self.assertEqual(payload["keyword"], "data engineer intern")
        self.assertEqual(payload["visa"], "all_sponsored_companies")
        self.assertEqual(payload["job_type"], ["internship"])

    def test_dedupe_rows_keeps_richest_aggregator_variant(self) -> None:
        rows = _dedupe_rows(
            [
                {"external_id": "one", "title": "AI Intern", "company": "Example", "location": "Remote", "posted_at": "2026-07-20", "description": "Short"},
                {"external_id": "two", "title": "AI Intern", "company": "Example", "location": "Remote", "posted_at": "2026-07-20", "description": "Longer Interstride summary"},
            ]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "two")


if __name__ == "__main__":
    unittest.main()
