from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.browser_api import load_browser_api
from job_hunter.config import load_settings
from job_hunter.pipeline import _canonical_url, _norm_token
from job_hunter.sources.linkedin import _clean_company, _is_valid_company

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
LOG = logging.getLogger("backfill_easy_companies")


def compute_dedupe_key(company: str, title: str, identity_url: str) -> str:
    base = "|".join([
        _norm_token(company),
        _norm_token(title),
        _canonical_url(identity_url),
    ])
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def main() -> int:
    settings = load_settings(load_dotenv=True)
    db_path = settings.db_path
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    c.execute("""
        SELECT id, dedupe_key, url, title, company, location, source_metadata, job_text_snapshot
        FROM jobs
        WHERE company = 'Easy' OR company LIKE '%•%' OR company IN ('1st', '2nd', '3rd', '3rd+')
        ORDER BY id ASC
    """)
    rows = c.fetchall()
    total = len(rows)
    LOG.info("Found %d jobs with invalid company names to backfill", total)
    if total == 0:
        return 0

    profile_path = Path(settings.linkedin_profile_dir).expanduser()
    updated_count = 0
    failed_count = 0

    with load_browser_api(settings.browser_backend).sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_path),
            channel="chrome",
            headless=True,
        )
        page = context.new_page()
        page.set_default_timeout(20000)
        page.set_default_navigation_timeout(20000)

        try:
            for idx, (job_id, old_dedupe, job_url, title, old_company, location, meta_str, snapshot) in enumerate(rows, start=1):
                LOG.info("[%d/%d] Fetching id=%d url=%s title=%r", idx, total, job_id, job_url, title)
                real_company = ""
                try:
                    page.goto(job_url, wait_until="domcontentloaded")
                    page.wait_for_timeout(2000)

                    # Strategy 1: Anchor tag to company page
                    comp_from_anchor = page.evaluate("""() => {
                        const anchors = Array.from(document.querySelectorAll('a[href*="/company/"]'));
                        for (const a of anchors) {
                            const t = (a.innerText || '').trim();
                            if (t && t.length < 70 && !t.includes('\\n')) return t;
                        }
                        return '';
                    }""")
                    cleaned_anchor = _clean_company(comp_from_anchor)
                    if cleaned_anchor and _is_valid_company(cleaned_anchor):
                        real_company = cleaned_anchor

                    # Strategy 2: Preceding line in top lines if Strategy 1 failed
                    if not real_company:
                        top_lines = page.evaluate("""() => {
                            return document.body.innerText.split('\\n').map(l => l.trim()).filter(Boolean).slice(0, 30);
                        }""")
                        for i, line in enumerate(top_lines):
                            if title.lower() in line.lower() and i > 0:
                                candidate = _clean_company(top_lines[i - 1])
                                if candidate and _is_valid_company(candidate):
                                    real_company = candidate
                                    break

                    if real_company:
                        # Extract external apply url if available in metadata
                        identity_url = job_url
                        if meta_str:
                            import json
                            try:
                                meta = json.loads(meta_str)
                                identity_url = str(meta.get("external_apply_url") or job_url)
                            except Exception:
                                pass

                        new_dedupe = compute_dedupe_key(real_company, title, identity_url)

                        new_snapshot = snapshot
                        if snapshot and f"ORG: {old_company}" in snapshot:
                            new_snapshot = snapshot.replace(f"ORG: {old_company}", f"ORG: {real_company}")
                        elif snapshot and "ORG: Easy" in snapshot:
                            new_snapshot = snapshot.replace("ORG: Easy", f"ORG: {real_company}")

                        c.execute(
                            """
                            UPDATE jobs
                            SET company = ?, dedupe_key = ?, job_text_snapshot = ?
                            WHERE id = ?
                            """,
                            (real_company, new_dedupe, new_snapshot, job_id),
                        )
                        conn.commit()
                        updated_count += 1
                        LOG.info("SUCCESS id=%d company=%r (was %r)", job_id, real_company, old_company)
                    else:
                        LOG.warning("FAILED id=%d could not resolve company from page url=%s", job_id, job_url)
                        failed_count += 1

                except Exception as exc:
                    LOG.error("ERROR id=%d error=%s", job_id, exc)
                    failed_count += 1

                # Polite pause to avoid hitting aggressive rate limits
                time.sleep(1.0)

        finally:
            context.close()
            conn.close()

    LOG.info("Backfill completed: %d updated, %d failed out of %d total", updated_count, failed_count, total)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
