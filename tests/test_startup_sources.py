from __future__ import annotations

import html
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from job_hunter.config import load_settings
from job_hunter.pipeline import build_sources, run_pipeline
from job_hunter.sources.base import SourceConnector
from job_hunter.storage import JobStore
from job_hunter.sources.builtin import BuiltInSource, _extract_builtin_cards
from job_hunter.sources.jackandjill import (
    JackAndJillAccessWallError,
    JackAndJillSource,
    _extract_jobs_from_payload,
    _goto_with_fallback,
    _raise_for_access_wall as _raise_jackandjill_wall,
)
from job_hunter.sources.vc_boards import VcBoardsSource, _extract_getro_jobs
from job_hunter.sources.waymo import _parse_waymo_job_posting_ld_json, _with_page_param
from job_hunter.sources.wellfound import WellfoundAccessWallError, WellfoundSource, _raise_for_access_wall
from job_hunter.sources.workatastartup import WorkAtAStartupSource, _extract_waas_jobs


class StartupSourcesTests(unittest.TestCase):
    def test_workatastartup_parses_listing_and_detail_payload(self) -> None:
        listing_payload = {
            "props": {
                "jobs": [
                    {
                        "id": 99001,
                        "title": "Software Engineer Intern",
                        "jobType": "Intern",
                        "location": "San Francisco, CA",
                        "roleType": "Full-stack",
                        "salary": "$45/hr",
                        "companyName": "AcmeYC",
                        "companySlug": "acmeyc",
                        "companyBatch": "W25",
                        "companyOneLiner": "AI infra for builders",
                        "companyLastActiveAt": "2026-11-29T12:00:00Z",
                        "applyUrl": "https://www.workatastartup.com/jobs/99001",
                    }
                ]
            }
        }
        detail_payload = {
            "props": {
                "job": {
                    "id": 99001,
                    "title": "Software Engineer Intern",
                    "jobType": "Intern",
                    "location": "San Francisco, CA",
                    "sponsorsVisa": True,
                    "minExperience": 0,
                    "skills": [{"name": "Python"}, {"name": "SQL"}],
                    "descriptionHtml": "<p>Build distributed pipelines.</p>",
                    "interviewProcessHtml": "<p>2 coding rounds</p>",
                }
            }
        }
        listing_html = f'<div id="app" data-page="{html.escape(json.dumps(listing_payload), quote=True)}"></div>'
        detail_html = f'<div id="app" data-page="{html.escape(json.dumps(detail_payload), quote=True)}"></div>'

        self.assertEqual(len(_extract_waas_jobs(listing_html)), 1)

        def fake_get_text(url: str, _timeout: int) -> str:
            return detail_html if "/jobs/99001" in url else listing_html

        with patch("job_hunter.sources.workatastartup.get_text", side_effect=fake_get_text):
            src = WorkAtAStartupSource(["https://www.workatastartup.com/jobs/l/software-engineer"], max_results=10)
            rows = src.fetch(15)

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "workatastartup")
        self.assertEqual(row["company"], "AcmeYC")
        self.assertEqual(row["job_type"], "internship")
        self.assertTrue(row["is_internship"])
        self.assertEqual(row["skills"], ["Python", "SQL"])
        self.assertIn("sponsors_visa", row["sponsorship_signals"])
        self.assertIn("Build distributed pipelines.", row["description"])

    def test_vc_boards_parses_getro_next_data_and_tracks_failures(self) -> None:
        next_payload = {
            "props": {
                "pageProps": {
                    "initialState": {
                        "jobs": {
                            "found": [
                                {
                                    "id": 55501,
                                    "title": "Data Engineer",
                                    "slug": "data-engineer-55501",
                                    "url": "",
                                    "locations": ["New York, NY"],
                                    "createdAt": 1796000000,
                                    "workMode": "Hybrid",
                                    "seniority": "Entry Level",
                                    "skills": ["Python", "Spark"],
                                    "organization": {"name": "VectorStartup", "stage": "Series A"},
                                }
                            ]
                        }
                    }
                }
            }
        }
        board_html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_payload)}</script>'
        self.assertEqual(len(_extract_getro_jobs(board_html)), 1)

        def fake_get_text(url: str, _timeout: int) -> str:
            if "fail" in url:
                raise RuntimeError("HTTP 500")
            return board_html

        with patch("job_hunter.sources.vc_boards.get_text", side_effect=fake_get_text):
            src = VcBoardsSource(["https://jobs.khoslaventures.com/jobs", "https://fail.example.com/jobs"])
            rows = src.fetch(15)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "vc_boards")
        self.assertEqual(rows[0]["company"], "VectorStartup")
        self.assertEqual(rows[0]["url"], "https://jobs.khoslaventures.com/jobs/data-engineer-55501")
        self.assertEqual(src.get_fetch_meta()["dead_token_count"], 1)

    def test_builtin_parses_job_cards(self) -> None:
        sample_html = """
        <main>
          <div id="job-card-12612311" data-id="job-card">
            <a href="/company/startup-co">Startup Co</a>
            <a href="/job/machine-learning-engineer/12612311">Machine Learning Engineer</a>
            <span>2 Hours Ago</span>
            <span>San Francisco, CA</span>
          </div>
        </main>
        """
        cards = _extract_builtin_cards(sample_html)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["company"], "Startup Co")
        self.assertEqual(cards[0]["title"], "Machine Learning Engineer")
        self.assertEqual(cards[0]["url"], "https://builtin.com/job/machine-learning-engineer/12612311")
        self.assertIsNotNone(cards[0]["posted_at"])

        with patch("job_hunter.sources.builtin.get_text", return_value=sample_html):
            rows = BuiltInSource(["https://builtin.com/jobs/dev-engineering/software-engineer"]).fetch(15)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "builtin")

    def test_wellfound_requires_profile_and_detects_turnstile(self) -> None:
        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / ".missing-wellfound"
            src = WellfoundSource(["https://wellfound.com/role/r/software-engineer"], str(missing))
            with self.assertRaises(WellfoundAccessWallError):
                src.fetch(10)

        with self.assertRaises(WellfoundAccessWallError):
            _raise_for_access_wall("https://wellfound.com/role/r/software-engineer", "Just a moment...")

    def test_jackandjill_requires_profile_and_extracts_json_jobs(self) -> None:
        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / ".missing-jackandjill"
            src = JackAndJillSource(["https://app.jackandjill.ai/jobs"], str(missing))
            with self.assertRaises(JackAndJillAccessWallError):
                src.fetch(10)

        with self.assertRaises(JackAndJillAccessWallError):
            _raise_jackandjill_wall("https://app.jackandjill.ai/sign-in?redirect_url=%2Fjobs")

        rows = _extract_jobs_from_payload(
            {
                "job_matches": [
                    {
                        "id": "jj-101",
                        "position": "Founding AI Engineer",
                        "company": "StealthAI",
                        "location": "San Francisco, CA",
                        "external_url": "https://jobs.ashbyhq.com/stealthai/jj-101",
                        "job_description": "Build LLM inference systems.",
                        "posted_at": "2026-12-14T10:00:00Z",
                    }
                ]
            },
            source_detail="https://app.jackandjill.ai/jack/dashboard/inbox",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "jackandjill")
        self.assertEqual(rows[0]["company"], "StealthAI")
        self.assertEqual(rows[0]["title"], "Founding AI Engineer")
        self.assertEqual(rows[0]["url"], "https://jobs.ashbyhq.com/stealthai/jj-101")
        self.assertEqual(rows[0]["description"], "Build LLM inference systems.")

        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / ".missing-jackandjill"
            src = JackAndJillSource(["https://app.jackandjill.ai/jack/dashboard/inbox"], str(missing))
            self.assertEqual(src.mark_jobs_tracked(["jj-101"]), 0)
            self.assertEqual(src.mark_jobs_tracked([]), 0)

        calls: list[str] = []

        class FakePage:
            def goto(self, url: str, wait_until: str = "commit") -> None:
                calls.append(f"{url}:{wait_until}")
                if len(calls) == 1:
                    raise TimeoutError("transient")

        _goto_with_fallback(FakePage(), "https://app.jackandjill.ai/jack/dashboard/inbox", TimeoutError)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c.endswith(":commit") for c in calls))

    def test_waymo_parses_ld_json_and_page_param(self) -> None:
        self.assertEqual(
            _with_page_param("https://careers.withwaymo.com/jobs/search?page=1&query=ml", 3),
            "https://careers.withwaymo.com/jobs/search?query=ml&page=3",
        )
        ld = {
            "@context": "https://schema.org/",
            "@type": "JobPosting",
            "title": "2027 Summer Intern, BS/MS, Machine Learning Engineer",
            "description": "<p>Build Waymo Driver perception models.</p>",
            "datePosted": "2026-12-10",
            "jobLocation": {
                "address": {
                    "addressLocality": "Mountain View",
                    "addressRegion": "CA",
                    "addressCountry": "United States",
                }
            },
        }
        parsed = _parse_waymo_job_posting_ld_json(
            f'<script type="application/ld+json">{json.dumps(ld)}</script>'
        )
        self.assertEqual(parsed["title"], "2027 Summer Intern, BS/MS, Machine Learning Engineer")
        self.assertEqual(parsed["description"], "Build Waymo Driver perception models.")
        self.assertEqual(parsed["location"], "Mountain View, CA, United States")
        self.assertEqual(parsed["posted_at"], "2026-12-10")

    def test_build_sources_wires_startup_connectors_when_enabled(self) -> None:
        settings = replace(
            load_settings(load_dotenv=False),
            use_workatastartup=True,
            use_vc_boards=True,
            use_builtin=True,
            use_wellfound=True,
            use_jackandjill=True,
            use_waymo=True,
        )
        sources = build_sources(settings)
        names = {s.name for s in sources}
        self.assertTrue(
            {"workatastartup", "vc_boards", "builtin", "wellfound", "jackandjill", "waymo"}.issubset(names)
        )

    def test_bare_us_tech_hub_cities_pass_us_scope_gate(self) -> None:
        class FakeSource(SourceConnector):
            def __init__(self, rows: list[dict]) -> None:
                super().__init__(name="jackandjill")
                self.rows = rows

            def fetch(self, _timeout: int) -> list[dict]:
                return self.rows

        settings = replace(load_settings(load_dotenv=False), job_target_type="all")
        store = JobStore(":memory:")
        rows = [
            {
                "source": "jackandjill",
                "external_id": f"jj-{idx}",
                "url": f"https://jobs.ashbyhq.com/goaly/{idx}",
                "title": "AI Infra Engineer -- Early Career",
                "company": "Goaly AI",
                "location": city,
                "posted_at": None,
                "description": (
                    "Build distributed machine learning, data engineering, Python, PyTorch, "
                    "Spark, Kafka, and SQL training infrastructure systems."
                ),
                "skills": ["Python", "PyTorch", "CUDA"],
            }
            for idx, city in enumerate(("Palo Alto", "Mountain View", "Menlo Park", "Bellevue"), start=1)
        ]
        try:
            with patch("job_hunter.pipeline.build_sources", return_value=[FakeSource(rows)]):
                outcome = run_pipeline(settings, store, None)
            stats = outcome.source_stats["jackandjill"]
            self.assertEqual(stats.rejected_us_scope_count, 0)
            self.assertEqual(stats.persisted_count, 4)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
