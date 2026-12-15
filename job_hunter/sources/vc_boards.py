from __future__ import annotations

import datetime
import json
import logging
import re
from urllib.parse import urlsplit

from job_hunter.sources.base import SourceConnector, clamp_bulk_source_timeout, get_text

LOG = logging.getLogger(__name__)
NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


class VcBoardsSource(SourceConnector):
    """Connector for Getro-powered VC portfolio job boards (Khosla, Accel, General Catalyst, etc.)."""

    def __init__(
        self,
        board_urls: list[str],
        *,
        max_results_per_board: int = 25,
    ) -> None:
        super().__init__(name="vc_boards")
        self.board_urls = board_urls
        self.max_results_per_board = max(1, int(max_results_per_board))
        self._fetch_meta: dict[str, object] = {}

    def fetch(self, timeout_seconds: int) -> list[dict]:
        http_timeout = clamp_bulk_source_timeout(timeout_seconds, cap_seconds=15)
        seen_ids: set[str] = set()
        results: list[dict] = []
        dead_token_count = 0
        item_results: list[dict[str, str]] = []

        for board_url in self.board_urls:
            try:
                page_html = get_text(board_url, http_timeout)
                jobs = _extract_getro_jobs(page_html)
            except Exception as exc:
                dead_token_count += 1
                LOG.warning("vc_board_fetch_failed url=%s error=%s", board_url, exc)
                item_results.append({"item": board_url, "status": "failure", "error": str(exc)})
                continue

            item_results.append({"item": board_url, "status": "success", "error": ""})
            parsed_url = urlsplit(board_url)
            base_url = f"{parsed_url.scheme}://{parsed_url.netloc}"
            board_host = parsed_url.netloc

            for item in jobs[: self.max_results_per_board]:
                ext_id = str(item.get("id") or item.get("slug") or "").strip()
                if not ext_id or ext_id in seen_ids:
                    continue
                row = _build_getro_row(item, base_url=base_url, board_host=board_host)
                if row is not None:
                    seen_ids.add(ext_id)
                    results.append(row)

        self._fetch_meta = {"dead_token_count": dead_token_count, "item_results": item_results}
        return results

    def get_fetch_meta(self) -> dict[str, object]:
        return dict(self._fetch_meta)


def _extract_getro_jobs(page_html: str) -> list[dict]:
    match = NEXT_DATA_RE.search(page_html)
    if not match:
        return []
    payload = json.loads(match.group(1))
    found = (
        payload.get("props", {})
        .get("pageProps", {})
        .get("initialState", {})
        .get("jobs", {})
        .get("found", [])
    )
    return [job for job in found if isinstance(job, dict)]


def _timestamp_to_iso(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).isoformat()
    text = str(value).strip()
    if text.isdigit():
        return _timestamp_to_iso(int(text))
    return text or None


def _build_getro_row(item: dict, *, base_url: str, board_host: str) -> dict | None:
    ext_id = str(item.get("id") or item.get("slug") or "").strip()
    title = str(item.get("title") or "").strip()
    org = item.get("organization") if isinstance(item.get("organization"), dict) else {}
    company = str(org.get("name") or "").strip()
    if not ext_id or not title or not company:
        return None

    slug = str(item.get("slug") or "").strip()
    job_url = str(item.get("url") or "").strip()
    if not job_url and slug:
        job_url = f"{base_url}/jobs/{slug}"
    if not job_url:
        return None

    locations = item.get("locations") or item.get("searchableLocations") or []
    if isinstance(locations, list):
        location_str = ", ".join(str(loc).strip() for loc in locations if str(loc).strip())
    else:
        location_str = str(locations or "").strip()

    skills_raw = item.get("skills") if isinstance(item.get("skills"), list) else []
    skills = [str(s).strip() for s in skills_raw if str(s).strip()]

    work_mode = str(item.get("workMode") or "").strip()
    seniority = str(item.get("seniority") or "").strip()
    desc_parts = [f"{title} at {company}"]
    if location_str:
        desc_parts.append(f"Location: {location_str}")
    if work_mode:
        desc_parts.append(f"Work Mode: {work_mode}")
    if seniority:
        desc_parts.append(f"Seniority: {seniority}")
    if skills:
        desc_parts.append("Skills: " + ", ".join(skills))

    return {
        "source": "vc_boards",
        "source_detail": board_host,
        "external_id": ext_id,
        "url": job_url,
        "title": title,
        "company": company,
        "location": location_str,
        "posted_at": _timestamp_to_iso(item.get("createdAt")),
        "description": "\n".join(desc_parts),
        "skills": skills,
        "source_metadata": {
            "board_host": board_host,
            "work_mode": work_mode,
            "seniority": seniority,
            "company_stage": org.get("stage"),
        },
    }
