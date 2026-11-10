from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from job_hunter.sources.ripplematch import (
    RippleMatchSource,
    _build_row_from_api,
    _build_row_from_dom,
    _build_row_from_matched_job,
    _dedupe_rows,
    _extract_role_token,
    _parse_work_authorization,
)


class RippleMatchSourceTests(unittest.TestCase):
    def test_extract_role_token(self) -> None:
        url = "https://app.ripplematch.com/v2/student/recommendations/role/43258c3e"
        self.assertEqual(_extract_role_token(url), "43258c3e")

        url_with_query = "https://app.ripplematch.com/v2/student/recommendations/role/43258c3e?utm_source=email"
        self.assertEqual(_extract_role_token(url_with_query), "43258c3e")

        raw_token = "43258c3e"
        self.assertEqual(_extract_role_token(raw_token), "43258c3e")

        feed_url = "https://app.ripplematch.com/v2/student/recommendations"
        self.assertIsNone(_extract_role_token(feed_url))

    def test_parse_work_authorization(self) -> None:
        # Code 1: US auth required, no future sponsorship
        res1 = _parse_work_authorization(1)
        self.assertTrue(res1.get("requires_us_auth"))
        self.assertFalse(res1.get("future_sponsorship"))

        # Code 2: No US auth required, sponsorship available
        res2 = _parse_work_authorization(2)
        self.assertTrue(res2.get("sponsorship_available"))

        # Code 4: Sponsorship available
        res4 = _parse_work_authorization(4)
        self.assertTrue(res4.get("sponsorship_available"))

        # Code 5: Neither
        res5 = _parse_work_authorization(5)
        self.assertFalse(res5.get("authorized"))
        self.assertFalse(res5.get("future_sponsorship"))

    def test_build_row_from_api(self) -> None:
        api_payload = {
            "role": {
                "name": "Machine Learning Engineer Intern",
                "desc": "<p>Work on state-of-the-art LLM fine-tuning and evaluation pipelines.</p>",
                "employment_type": "Internship",
                "work_authorization": 4,
                "compensation_low": 50,
                "compensation_high": 60,
                "compensation_type": "per hour",
                "deadline": "2026-11-01",
                "uuid": "role-uuid-123",
            },
            "company": {
                "name": "Anthropic AI Labs",
            },
            "cities": [
                {"city": "San Francisco", "state": "CA"},
                {"city": "New York", "state": "NY"},
            ],
            "applicationUrlHash": "app-hash-789",
        }

        target_url = "https://app.ripplematch.com/v2/student/recommendations/role/43258c3e"
        row = _build_row_from_api(api_payload, target_url, "43258c3e")

        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["source"], "ripplematch")
        self.assertEqual(row["external_id"], "43258c3e")
        self.assertEqual(row["title"], "Machine Learning Engineer Intern")
        self.assertEqual(row["company"], "Anthropic AI Labs")
        self.assertEqual(row["location"], "San Francisco, CA; New York, NY")
        self.assertTrue(row["is_internship"])
        self.assertEqual(row["job_type"], "internship")
        self.assertEqual(row["compensation_type"], "paid")
        self.assertIn("Visa sponsorship available", row["description"])
        self.assertIn("Work on state-of-the-art LLM", row["description"])
        self.assertIn("Compensation: $50 - $60 per hour", row["description"])
        self.assertEqual(row["source_metadata"]["application_public_id"], "app-hash-789")

    def test_build_row_from_api_us_auth_only(self) -> None:
        api_payload = {
            "role": {
                "name": "Data Scientist",
                "desc": "Analyze data pipelines.",
                "employment_type": "Full Time",
                "work_authorization": 1,
            },
            "company": {"name": "Defense Systems Inc"},
        }
        target_url = "https://app.ripplematch.com/v2/student/recommendations/role/tok123"
        row = _build_row_from_api(api_payload, target_url, "tok123")

        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["job_type"], "full_time")
        self.assertFalse(row["is_internship"])
        self.assertIn("US work authorization required (no sponsorship)", row["description"])

    def test_build_row_from_matched_job(self) -> None:
        feed_item = {
            "url_hash": "matched-abc",
            "name": "Software Engineering Intern",
            "recommended_company": {"name": "Stripe"},
            "locations": ["Seattle, WA", "Remote"],
            "job_location_type": "Hybrid",
            "job_type": "Internship",
        }
        row = _build_row_from_matched_job(feed_item, "https://app.ripplematch.com/v2/student/recommendations")
        self.assertEqual(row["external_id"], "matched-abc")
        self.assertEqual(row["title"], "Software Engineering Intern")
        self.assertEqual(row["company"], "Stripe")
        self.assertTrue(row["is_internship"])
        self.assertIn("Seattle, WA; Remote (Hybrid)", row["location"])

    def test_build_row_from_dom(self) -> None:
        mock_page = MagicMock()
        mock_title_locator = MagicMock()
        mock_title_locator.inner_text.return_value = "AI Research Intern"
        mock_body_locator = MagicMock()
        mock_body_locator.inner_text.return_value = (
            "AI Research Intern\nScale AI\nSan Francisco, CA\nJoin our research team building autonomous agents."
        )

        def mock_locator_call(selector):
            if "h1" in selector:
                mock_first = MagicMock()
                mock_first.first = mock_title_locator
                return mock_first
            return mock_body_locator

        mock_page.locator.side_effect = mock_locator_call

        row = _build_row_from_dom(mock_page, "https://app.ripplematch.com/v2/student/recommendations/role/dom123", "dom123")
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["title"], "AI Research Intern")
        self.assertEqual(row["company"], "Scale AI")
        self.assertTrue(row["is_internship"])

    def test_dedupe_rows(self) -> None:
        rows = [
            {"external_id": "tok1", "title": "Role 1", "description": "Short"},
            {"external_id": "tok1", "title": "Role 1", "description": "Much longer and detailed description of Role 1"},
            {"external_id": "tok2", "title": "Role 2", "description": "Description of Role 2"},
        ]
        deduped = _dedupe_rows(rows)
        self.assertEqual(len(deduped), 2)
        tok1_row = next(r for r in deduped if r["external_id"] == "tok1")
        self.assertIn("Much longer", tok1_row["description"])

    @patch("job_hunter.sources.ripplematch.load_browser_api")
    def test_fetch_executes_with_mocked_playwright(self, mock_load_api) -> None:
        mock_playwright = MagicMock()
        mock_context = MagicMock()
        mock_page = MagicMock()
        mock_page.url = "https://app.ripplematch.com/v2/student/recommendations/role/43258c3e"

        # Mock API response via evaluate
        mock_page.evaluate.return_value = {
            "status": 200,
            "data": {
                "role": {
                    "name": "Machine Learning Engineer Intern",
                    "desc": "Deep learning models",
                    "employment_type": "Internship",
                },
                "company": {"name": "OpenAI"},
                "cities": [{"city": "San Francisco", "state": "CA"}],
            },
        }

        mock_context.pages = [mock_page]
        mock_playwright.chromium.launch_persistent_context.return_value = mock_context
        mock_api_instance = MagicMock()
        mock_api_instance.sync_playwright.return_value.__enter__.return_value = mock_playwright
        mock_load_api.return_value = mock_api_instance

        source = RippleMatchSource(
            urls=["https://app.ripplematch.com/v2/student/recommendations/role/43258c3e"],
            profile_dir="/tmp/test-ripplematch-profile",
        )
        rows = source.fetch(timeout_seconds=30)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Machine Learning Engineer Intern")
        self.assertEqual(rows[0]["company"], "OpenAI")


if __name__ == "__main__":
    unittest.main()
