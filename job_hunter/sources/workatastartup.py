from __future__ import annotations

import html
import json
import logging
import re

from job_hunter.sources.base import SourceConnector, clamp_bulk_source_timeout, get_text

LOG = logging.getLogger(__name__)
DATA_PAGE_RE = re.compile(r'data-page="([^"]+)"')
TAG_RE = re.compile(r"<[^>]+>")


class WorkAtAStartupSource(SourceConnector):
    """Connector for Y Combinator's Work at a Startup public job listings."""

    def __init__(
        self,
        search_urls: list[str],
        *,
        max_results: int = 50,
        fetch_details: bool = True,
    ) -> None:
        super().__init__(name="workatastartup")
        self.search_urls = search_urls
        self.max_results = max(1, int(max_results))
        self.fetch_details = bool(fetch_details)
        self._fetch_meta: dict[str, object] = {}

    def fetch(self, timeout_seconds: int) -> list[dict]:
        http_timeout = clamp_bulk_source_timeout(timeout_seconds, cap_seconds=15)
        seen_ids: set[str] = set()
        results: list[dict] = []
        dead_token_count = 0
        item_results: list[dict[str, str]] = []

        for url in self.search_urls:
            if len(results) >= self.max_results:
                break
            try:
                page_html = get_text(url, http_timeout)
                jobs = _extract_waas_jobs(page_html)
            except Exception as exc:
                dead_token_count += 1
                LOG.warning("workatastartup_fetch_failed url=%s error=%s", url, exc)
                item_results.append({"item": url, "status": "failure", "error": str(exc)})
                continue

            item_results.append({"item": url, "status": "success", "error": ""})
            for item in jobs:
                if len(results) >= self.max_results:
                    break
                job_id = str(item.get("id") or "").strip()
                if not job_id or job_id in seen_ids:
                    continue
                seen_ids.add(job_id)

                detail: dict = {}
                if self.fetch_details:
                    try:
                        detail_html = get_text(f"https://www.workatastartup.com/jobs/{job_id}", http_timeout)
                        detail = _extract_waas_job_detail(detail_html)
                    except Exception as exc:
                        LOG.debug("workatastartup_detail_failed id=%s error=%s", job_id, exc)

                row = _build_waas_row(item, detail)
                if row is not None:
                    results.append(row)

        self._fetch_meta = {"dead_token_count": dead_token_count, "item_results": item_results}
        return results

    def get_fetch_meta(self) -> dict[str, object]:
        return dict(self._fetch_meta)


def _extract_waas_jobs(page_html: str) -> list[dict]:
    match = DATA_PAGE_RE.search(page_html)
    if not match:
        return []
    payload = json.loads(html.unescape(match.group(1)))
    jobs = payload.get("props", {}).get("jobs", [])
    return [job for job in jobs if isinstance(job, dict)]


def _extract_waas_job_detail(page_html: str) -> dict:
    match = DATA_PAGE_RE.search(page_html)
    if not match:
        return {}
    payload = json.loads(html.unescape(match.group(1)))
    job = payload.get("props", {}).get("job", {})
    return job if isinstance(job, dict) else {}


def _strip_html(raw: str) -> str:
    text = TAG_RE.sub(" ", str(raw or ""))
    return " ".join(html.unescape(text).split())


def _normalize_job_type(raw_job_type: object) -> str | None:
    lowered = str(raw_job_type or "").strip().lower()
    if "intern" in lowered:
        return "internship"
    if "full" in lowered:
        return "full_time"
    return None


def _build_waas_row(item: dict, detail: dict) -> dict | None:
    job_id = str(item.get("id") or "").strip()
    title = str(detail.get("title") or item.get("title") or "").strip()
    company = str(item.get("companyName") or "").strip()
    if not job_id or not title or not company:
        return None

    desc_parts = [
        _strip_html(str(detail.get("descriptionHtml") or "")),
        _strip_html(str(detail.get("interviewProcessHtml") or "")),
        str(item.get("companyOneLiner") or "").strip(),
    ]
    description = "\n".join(part for part in desc_parts if part).strip()
    if not description:
        description = f"{title} at {company} ({item.get('roleType') or ''})".strip()

    skills_raw = detail.get("skills") if isinstance(detail.get("skills"), list) else []
    skills = [str(s.get("name") if isinstance(s, dict) else s).strip() for s in skills_raw if s]

    sponsorship_signals: list[str] = []
    sponsors_visa = detail.get("sponsorsVisa")
    if sponsors_visa is True:
        sponsorship_signals.append("sponsors_visa")
    elif sponsors_visa is False:
        sponsorship_signals.append("no_visa_sponsorship")

    batch = str(item.get("companyBatch") or "").strip()
    job_type_raw = detail.get("jobType") or item.get("jobType")
    return {
        "source": "workatastartup",
        "source_detail": f"yc_{batch}" if batch else "yc",
        "external_id": job_id,
        "url": f"https://www.workatastartup.com/jobs/{job_id}",
        "title": title,
        "company": company,
        "location": str(detail.get("location") or item.get("location") or "").strip(),
        "posted_at": item.get("companyLastActiveAt"),
        "description": description,
        "skills": [s for s in skills if s],
        "sponsorship_signals": sponsorship_signals,
        "job_type": _normalize_job_type(job_type_raw),
        "is_internship": _normalize_job_type(job_type_raw) == "internship",
        "source_metadata": {
            "yc_batch": batch,
            "role_type": item.get("roleType"),
            "salary": detail.get("salaryRange") or item.get("salary"),
            "equity": detail.get("equityRange"),
            "min_experience": detail.get("minExperience"),
            "sponsors_visa": sponsors_visa,
            "apply_url": item.get("applyUrl"),
        },
    }
