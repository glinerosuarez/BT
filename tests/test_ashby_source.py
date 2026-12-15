from __future__ import annotations

import unittest
from unittest.mock import patch

from job_hunter.sources.ashby import AshbySource


SAMPLE_HTML = """
<html>
  <body>
    <script>
      window.__appData = {
        "organization": {"name": "Etched"},
        "jobBoard": {
          "jobPostings": [
            {
              "id": "abc123",
              "jobId": "job-1",
              "title": "Inference Intern",
              "publishedDate": "2026-05-19",
              "updatedAt": "2026-05-22T23:45:14.915Z",
              "locationName": "San Jose",
              "secondaryLocations": [{"locationName": "Remote - US"}],
              "teamName": "Software",
              "departmentName": "Software",
              "employmentType": "Intern",
              "workplaceType": "OnSite",
              "compensationTierSummary": null,
              "isListed": true
            }
          ]
        }
      };
    </script>
  </body>
</html>
"""


class FakeResponse:
    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def read(self) -> bytes:
        return SAMPLE_HTML.encode("utf-8")


class AshbySourceTests(unittest.TestCase):
    def test_fetch_parses_public_job_board_payload(self) -> None:
        source = AshbySource(board_slugs=["Etched"])

        with patch("urllib.request.urlopen", return_value=FakeResponse()):
            rows = source.fetch(timeout_seconds=5)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "ashby")
        self.assertEqual(row["company"], "Etched")
        self.assertEqual(row["title"], "Inference Intern")
        self.assertEqual(row["posted_at"], "2026-05-19")
        self.assertIn("Remote - US", row["location"])
        self.assertIn("Employment type: Intern.", row["description"])

    def test_fetch_parses_api_payload_with_full_description(self) -> None:
        source = AshbySource(board_slugs=["apex-technology-inc"])
        api_payload = {
            "jobs": [
                {
                    "id": "apex-123",
                    "title": "Embedded Software Engineer",
                    "publishedAt": "2026-10-01T12:00:00.000Z",
                    "isListed": True,
                    "location": "Los Angeles",
                    "address": {
                        "postalAddress": {
                            "addressLocality": "Los Angeles",
                            "addressRegion": "CA",
                            "addressCountry": "United States",
                        }
                    },
                    "jobUrl": "https://jobs.ashbyhq.com/apex-technology-inc/apex-123",
                    "descriptionPlain": "We are seeking an Embedded Software Engineer to build spacecraft flight software.",
                    "compensation": {
                        "compensationTierSummary": "$150K - $180K",
                    },
                }
            ],
            "apiVersion": 1,
        }

        class ApiFakeResponse:
            def __init__(self, data: bytes) -> None:
                self._data = data

            def __enter__(self) -> "ApiFakeResponse":
                return self

            def __exit__(self, exc_type, exc, tb) -> None:
                return None

            def read(self) -> bytes:
                return self._data

        import json

        def fake_urlopen(req, timeout=5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.ashbyhq.com" in url:
                return ApiFakeResponse(json.dumps(api_payload).encode("utf-8"))
            return ApiFakeResponse(SAMPLE_HTML.encode("utf-8"))

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            rows = source.fetch(timeout_seconds=5)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "ashby")
        self.assertEqual(row["company"], "Etched")  # extracted from SAMPLE_HTML board page
        self.assertEqual(row["title"], "Embedded Software Engineer")
        self.assertEqual(row["external_id"], "apex-123")
        self.assertIn("Los Angeles, CA, United States", row["location"])
        self.assertIn("We are seeking an Embedded Software Engineer", row["description"])
        self.assertIn("Compensation: $150K - $180K", row["description"])


if __name__ == "__main__":
    unittest.main()
