from __future__ import annotations

from dataclasses import fields, replace
from datetime import datetime, timezone

from job_hunter.config import load_settings
from job_hunter.funnel_report import _render_text
from job_hunter.models import PipelineOutcome, SourceRunStats
from job_hunter.pipeline import run_pipeline
from job_hunter.sources.base import SourceConnector
from job_hunter.storage import JobStore


class _DummySource(SourceConnector):
    def __init__(self, jobs: list[dict]) -> None:
        super().__init__(name="greenhouse")
        self._jobs = jobs

    def fetch(self, timeout_seconds: int) -> list[dict]:
        return list(self._jobs)


def _make_job(ext_id: str, company: str, title: str = "Software Engineer Intern") -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    return {
        "source": "greenhouse",
        "external_id": ext_id,
        "url": f"https://example.com/jobs/{ext_id}",
        "title": title,
        "company": company,
        "location": "San Francisco, CA, United States",
        "posted_at": now_iso,
        "description": (
            "We are looking for a Software Engineer Intern to build Python, SQL, "
            "and machine learning data pipelines on distributed backend systems. "
            "Visa sponsorship is available."
        ),
        "skills": ["python", "sql"],
    }


def test_default_company_blacklist_blocks_defense_contractors(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "test.db"
    store = JobStore(str(db_path))
    settings = load_settings(load_dotenv=False)
    overrides = {f.name: False for f in fields(settings) if f.name.startswith("use_")}
    overrides.update(
        db_path=str(db_path),
        use_greenhouse=True,
        job_target_type="all",
    )
    settings = replace(settings, **overrides)

    jobs = [
        _make_job("1", "BAE Systems, Inc."),
        _make_job("2", "Lockheed Martin"),
        _make_job("3", "Northrop Grumman Corporation"),
        _make_job("4", "Raytheon Technologies"),
        _make_job("5", "RTX"),
        _make_job("6", "General Dynamics"),
        _make_job("7", "L3Harris"),
        _make_job("8", "Acme AI"),
        _make_job("9", "Baez Labs"),
        _make_job("10", "Vertex Robotics"),
    ]
    monkeypatch.setattr("job_hunter.pipeline.build_sources", lambda cfg, store=None: [_DummySource(jobs)])

    outcome = run_pipeline(settings, store, notifier=None)
    stats = outcome.source_stats["greenhouse"]
    assert stats.fetched_count == 10
    assert stats.rejected_company_blacklist_count == 7
    assert stats.persisted_count == 3

    saved_companies = {
        row[0] for row in store._conn.execute("SELECT company FROM jobs").fetchall()
    }
    assert saved_companies == {"Acme AI", "Baez Labs", "Vertex Robotics"}


def test_company_blacklist_metric_persisted_and_reported(tmp_path) -> None:
    store = JobStore(str(tmp_path / "metrics.db"))
    outcome = PipelineOutcome(
        source_count=5,
        normalized_count=5,
        after_stage_1a_count=5,
        after_stage_1b_count=3,
        after_stage_1c_count=3,
        passed_filter_count=3,
        persisted_count=3,
        notified_count=0,
        duplicate_count=0,
        error_count=0,
        source_stats={
            "builtin": SourceRunStats(
                fetched_count=5,
                normalized_count=5,
                after_stage_1a_count=5,
                rejected_company_blacklist_count=2,
                after_stage_1b_count=3,
                after_stage_1c_count=3,
                persisted_count=3,
            )
        },
        source_query_stats={
            "builtin": {
                "https://builtin.com/jobs": SourceRunStats(
                    fetched_count=5,
                    unique_count=5,
                    normalized_count=5,
                    after_stage_1a_count=5,
                    rejected_company_blacklist_count=2,
                    after_stage_1b_count=3,
                    after_stage_1c_count=3,
                    persisted_count=3,
                )
            }
        },
    )
    run_id = store.log_run(outcome)
    row = store._conn.execute(
        "SELECT rejected_company_blacklist_count FROM source_query_run_logs WHERE run_log_id = ?",
        (run_id,),
    ).fetchone()
    assert row is not None and row[0] == 2

    report = store.get_latest_run_report()
    assert report is not None
    rendered = _render_text(report)
    assert "rejected_company_blacklist=2" in rendered
