from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import playwright.sync_api

from job_hunter.config import load_settings
from job_hunter.models import JobRecord
from job_hunter.pipeline import (
    _build_semantic_shadow_scorer,
    _evaluate_eligibility,
    _evaluate_source_quality,
    _normalize_record,
    _role_relevance_reason_codes,
    _score_relevance,
)
from job_hunter.sources.linkedin import LinkedInSource, _build_row
from job_hunter.stage2 import ShadowProfileScorer, combine_stage2_labels
from job_hunter.storage import JobStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
LOG = logging.getLogger("rehydrate_linkedin")


def rehydrate(
    max_jobs: int = 300,
    days: int = 2,
    target_date: str | None = None,
) -> None:
    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    shadow_scorer = ShadowProfileScorer()
    semantic_scorer = _build_semantic_shadow_scorer()

    c = store._conn.cursor()
    if target_date:
        c.execute(
            """
            SELECT id, dedupe_key, url, title, company, location, posted_at, description,
                   source_detail, ingested_at
            FROM jobs
            WHERE source = 'linkedin'
              AND length(description) < 300
              AND (policy_gate_status IS NULL OR policy_gate_status != 'reject')
              AND (date(ingested_at) = ? OR ingested_at LIKE ?)
            ORDER BY id DESC
            LIMIT ?
            """,
            (target_date, f"{target_date}%", max_jobs),
        )
    else:
        c.execute(
            """
            SELECT id, dedupe_key, url, title, company, location, posted_at, description,
                   source_detail, ingested_at
            FROM jobs
            WHERE source = 'linkedin'
              AND length(description) < 300
              AND (policy_gate_status IS NULL OR policy_gate_status != 'reject')
              AND ingested_at >= datetime('now', ?)
            ORDER BY id DESC
            LIMIT ?
            """,
            (f"-{days} days", max_jobs),
        )
    rows = c.fetchall()
    total = len(rows)
    LOG.info("Found %d truncated LinkedIn jobs to re-hydrate", total)
    if total == 0:
        return

    src = LinkedInSource(
        search_urls=[],
        profile_dir=settings.linkedin_profile_dir,
        headless=True,
        max_results=1,
        page_timeout_seconds=20,
        max_posting_age_days=30,
    )
    profile_path = Path(settings.linkedin_profile_dir).expanduser()

    success_count = 0
    closed_count = 0
    reposted_count = 0
    failed_count = 0

    with playwright.sync_api.sync_playwright() as p:
        context = src._launch_context(p, profile_path)
        try:
            for idx, row in enumerate(rows, start=1):
                job_id = row["id"]
                dedupe_key = row["dedupe_key"]
                job_url = row["url"]
                title = row["title"]
                company = row["company"]
                raw_card = {
                    "title": title,
                    "company": company,
                    "location": row["location"] or "",
                    "posted_at": row["posted_at"] or "",
                    "url": job_url,
                    "card_text": row["description"] or "",
                }

                LOG.info(
                    "[%d/%d] Fetching id=%d title=%s company=%s",
                    idx,
                    total,
                    job_id,
                    title[:40],
                    company[:30],
                )

                try:
                    detail_text, apply_url, closed, reposted = src._fetch_detail_text_from_job_url(
                        context, job_url
                    )
                except Exception as exc:
                    LOG.warning("Failed detail fetch id=%d: %s", job_id, exc)
                    failed_count += 1
                    continue

                if closed:
                    LOG.info("Job id=%d marked closed by LinkedIn", job_id)
                    closed_count += 1
                    c_up = store._conn.cursor()
                    c_up.execute(
                        """
                        UPDATE jobs
                        SET policy_gate_status = 'reject',
                            policy_gate_reason_codes = '["job_closed"]',
                            role_relevance_label = 'reject',
                            role_relevance_reason_codes = '["job_closed"]',
                            source_quality_status = 'closed',
                            source_quality_reason_codes = '["linkedin_closed"]'
                        WHERE id = ?
                        """,
                        (job_id,),
                    )
                    store._conn.commit()
                    continue

                if reposted:
                    LOG.info("Job id=%d marked reposted by LinkedIn", job_id)
                    reposted_count += 1
                    c_up = store._conn.cursor()
                    c_up.execute(
                        """
                        UPDATE jobs
                        SET policy_gate_status = 'reject',
                            policy_gate_reason_codes = '["reposted_listing"]',
                            role_relevance_label = 'reject',
                            role_relevance_reason_codes = '["reposted_listing"]',
                            source_quality_status = 'reposted',
                            source_quality_reason_codes = '["linkedin_reposted"]'
                        WHERE id = ?
                        """,
                        (job_id,),
                    )
                    store._conn.commit()
                    continue

                if not detail_text.strip() or len(detail_text.strip()) < 300:
                    LOG.info("Job id=%d returned short detail len=%d", job_id, len(detail_text.strip()))
                    failed_count += 1
                    continue

                built = _build_row(
                    card=raw_card,
                    detail_text=detail_text,
                    search_url=row["source_detail"] or "",
                    detail_fetch_attempted=True,
                    external_apply_url=apply_url,
                )
                if built is None:
                    LOG.warning("Failed _build_row id=%d", job_id)
                    failed_count += 1
                    continue

                job_record = _normalize_record(built, ingested_at=row["ingested_at"] or "")
                job_record.eligibility_status, job_record.eligibility_confidence, job_record.work_auth_signals, job_record.sponsorship_signals = _evaluate_eligibility(job_record)
                job_record.relevance_score, job_record.relevance_hits = _score_relevance(job_record)
                job_record.role_relevance_label = "pass"
                job_record.role_relevance_reason_codes = _role_relevance_reason_codes(job_record)
                job_record.policy_gate_status = "pass"

                # Stage 2 profile scorer
                stage2_result = shadow_scorer.score(job_record)
                job_record.profile_match_score = stage2_result.profile_match_score
                job_record.profile_match_label = stage2_result.profile_match_label
                job_record.profile_match_reason_codes = stage2_result.profile_match_reason_codes
                job_record.profile_version = stage2_result.profile_version
                job_record.scorer_version = stage2_result.scorer_version
                job_record.job_text_version = stage2_result.job_text_version
                job_record.job_text_snapshot = stage2_result.job_text_snapshot

                # Semantic scorer
                semantic_result = semantic_scorer.score(job_record)
                job_record.semantic_match_score = semantic_result.semantic_match_score
                job_record.semantic_match_label = semantic_result.semantic_match_label
                job_record.semantic_match_reason_codes = semantic_result.semantic_match_reason_codes
                job_record.semantic_base_score = semantic_result.semantic_base_score
                job_record.semantic_research_heaviness_score = semantic_result.semantic_research_heaviness_score
                job_record.semantic_adjustment_reason_codes = semantic_result.semantic_adjustment_reason_codes
                job_record.semantic_profile_id = semantic_result.semantic_profile_id
                job_record.semantic_model_name = semantic_result.semantic_model_name
                job_record.semantic_scorer_version = semantic_result.semantic_scorer_version
                job_record.semantic_text_hash = semantic_result.semantic_text_hash

                job_record.stage2_combined_label = combine_stage2_labels(
                    job_record.profile_match_label,
                    job_record.semantic_match_label,
                )
                job_record.source_quality_status, job_record.source_quality_reason_codes, _ = _evaluate_source_quality(job_record)

                store.update_existing_job(job_record, dedupe_key)
                success_count += 1
                LOG.info(
                    "Rehydrated id=%d len=%d stage2=%s semantic_score=%.3f",
                    job_id,
                    len(job_record.description),
                    job_record.stage2_combined_label,
                    job_record.semantic_match_score,
                )

                if idx % 10 == 0:
                    time.sleep(1.0)
        finally:
            context.close()

    LOG.info(
        "Rehydration complete! Success=%d, Closed=%d, Reposted=%d, Failed=%d, Total=%d",
        success_count,
        closed_count,
        reposted_count,
        failed_count,
        total,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rehydrate truncated LinkedIn job records")
    parser.add_argument("--max-jobs", type=int, default=300)
    parser.add_argument("--days", type=int, default=2)
    parser.add_argument("--date", type=str, default=None, help="Target ingestion date (YYYY-MM-DD)")
    args = parser.parse_args()
    rehydrate(max_jobs=args.max_jobs, days=args.days, target_date=args.date)
