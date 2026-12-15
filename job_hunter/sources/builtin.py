from __future__ import annotations

import datetime
import html
import logging
import re

from job_hunter.sources.base import SourceConnector, clamp_bulk_source_timeout, get_text

LOG = logging.getLogger(__name__)
CARD_SPLIT_RE = re.compile(r'<div id="job-card-(\d+)"[^>]*>(.*?)(?=<div id="job-card-\d+"|</main>|$)', re.S)
COMPANY_LINK_RE = re.compile(r'<a[^>]*href="/company/[^"]*"[^>]*>(.*?)</a>', re.S)
JOB_LINK_RE = re.compile(r'<a[^>]*href="(/job/[^"]+)"[^>]*>(.*?)</a>', re.S)
AGE_RE = re.compile(r"\b(\d+)\s+(minute|minutes|hour|hours|day|days|week|weeks)\s+ago\b", re.I)
TAG_RE = re.compile(r"<[^>]+>")


class BuiltInSource(SourceConnector):
    """Connector for Built In startup and tech job search pages."""

    def __init__(
        self,
        search_urls: list[str],
        *,
        max_results_per_url: int = 20,
    ) -> None:
        super().__init__(name="builtin")
        self.search_urls = search_urls
        self.max_results_per_url = max(1, int(max_results_per_url))
        self._fetch_meta: dict[str, object] = {}

    def fetch(self, timeout_seconds: int) -> list[dict]:
        http_timeout = clamp_bulk_source_timeout(timeout_seconds, cap_seconds=15)
        seen_ids: set[str] = set()
        results: list[dict] = []
        dead_token_count = 0
        item_results: list[dict[str, str]] = []

        for url in self.search_urls:
            try:
                page_html = get_text(url, http_timeout)
                cards = _extract_builtin_cards(page_html)
            except Exception as exc:
                dead_token_count += 1
                LOG.warning("builtin_fetch_failed url=%s error=%s", url, exc)
                item_results.append({"item": url, "status": "failure", "error": str(exc)})
                continue

            item_results.append({"item": url, "status": "success", "error": ""})
            for card in cards[: self.max_results_per_url]:
                ext_id = str(card.get("external_id") or "").strip()
                if not ext_id or ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)
                card["source_detail"] = url
                results.append(card)

        self._fetch_meta = {"dead_token_count": dead_token_count, "item_results": item_results}
        return results

    def get_fetch_meta(self) -> dict[str, object]:
        return dict(self._fetch_meta)


def _strip_tags(raw: str) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", raw)).split())


def _relative_age_to_iso(text: str) -> str | None:
    match = AGE_RE.search(text)
    if not match:
        if "just now" in text.lower() or "today" in text.lower():
            return datetime.datetime.now(datetime.timezone.utc).isoformat()
        return None
    qty = int(match.group(1))
    unit = match.group(2).lower()
    if unit.startswith("minute"):
        delta = datetime.timedelta(minutes=qty)
    elif unit.startswith("hour"):
        delta = datetime.timedelta(hours=qty)
    elif unit.startswith("day"):
        delta = datetime.timedelta(days=qty)
    else:
        delta = datetime.timedelta(weeks=qty)
    return (datetime.datetime.now(datetime.timezone.utc) - delta).isoformat()


def _extract_builtin_cards(page_html: str) -> list[dict]:
    cards: list[dict] = []
    for match in CARD_SPLIT_RE.finditer(page_html):
        job_id = match.group(1).strip()
        block = match.group(2)

        company = ""
        for company_match in COMPANY_LINK_RE.finditer(block):
            candidate = _strip_tags(company_match.group(1))
            if candidate:
                company = candidate
                break
        job_match = JOB_LINK_RE.search(block)
        job_path = job_match.group(1).strip() if job_match else ""
        title = _strip_tags(job_match.group(2)) if job_match else ""
        if not job_id or not title or not company or not job_path:
            continue

        plain_text = _strip_tags(block)
        posted_at = _relative_age_to_iso(plain_text)
        cards.append(
            {
                "source": "builtin",
                "external_id": job_id,
                "url": f"https://builtin.com{job_path}",
                "title": title,
                "company": company,
                "location": "",
                "posted_at": posted_at,
                "description": plain_text,
                "skills": [],
            }
        )
    return cards
