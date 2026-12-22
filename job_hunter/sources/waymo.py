from __future__ import annotations

import html
import json
import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from job_hunter.browser_api import load_browser_api
from job_hunter.sources.base import SourceConnector

LOG = logging.getLogger(__name__)
LD_JSON_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")


class WaymoSource(SourceConnector):
    """Playwright connector for Waymo Careers (careers.withwaymo.com)."""

    def __init__(
        self,
        search_urls: list[str],
        *,
        headless: bool = True,
        max_pages: int = 5,
        max_results: int = 100,
        page_timeout_seconds: int = 30,
        fetch_details: bool = True,
        browser_backend: str = "playwright",
    ) -> None:
        super().__init__(name="waymo")
        self.search_urls = search_urls
        self.headless = bool(headless)
        self.max_pages = max(1, int(max_pages))
        self.max_results = max(1, int(max_results))
        self.page_timeout_seconds = max(5, int(page_timeout_seconds))
        self.fetch_details = bool(fetch_details)
        self.browser_backend = browser_backend

    def fetch(self, timeout_seconds: int) -> list[dict]:
        del timeout_seconds
        browser_api = load_browser_api(self.browser_backend)
        results: list[dict] = []
        seen_urls: set[str] = set()

        with browser_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=self.headless)
            context = browser.new_context()
            try:
                page = context.new_page()
                page.set_default_timeout(self.page_timeout_seconds * 1000)

                for base_url in self.search_urls:
                    for page_num in range(1, self.max_pages + 1):
                        if len(results) >= self.max_results:
                            break
                        page_url = _with_page_param(base_url, page_num)
                        page.goto(page_url, wait_until="domcontentloaded")
                        page.wait_for_timeout(3000)

                        cards = page.evaluate(_EXTRACT_SEARCH_LINKS_SCRIPT) or []
                        new_cards = [
                            c
                            for c in cards
                            if isinstance(c, dict) and str(c.get("href") or "").strip() not in seen_urls
                        ]
                        if not new_cards:
                            break

                        for card in new_cards:
                            if len(results) >= self.max_results:
                                break
                            job_url = str(card.get("href") or "").strip()
                            title = str(card.get("title") or "").strip()
                            if not job_url or not title:
                                continue
                            seen_urls.add(job_url)

                            ld_data: dict = {}
                            if self.fetch_details:
                                try:
                                    detail_html = str(
                                        page.evaluate(
                                            "async (u) => { const r = await fetch(u); return r.ok ? await r.text() : ''; }",
                                            job_url,
                                        )
                                        or ""
                                    )
                                    ld_data = _parse_waymo_job_posting_ld_json(detail_html)
                                except Exception as exc:
                                    LOG.debug("waymo_detail_fetch_failed url=%s error=%s", job_url, exc)

                            slug = job_url.rstrip("/").split("/")[-1]
                            final_title = str(ld_data.get("title") or title).strip()
                            location = str(ld_data.get("location") or _location_from_slug(slug)).strip()
                            description = str(ld_data.get("description") or f"{final_title} at Waymo").strip()

                            results.append(
                                {
                                    "source": self.name,
                                    "source_detail": "withwaymo",
                                    "external_id": slug,
                                    "url": job_url,
                                    "title": final_title,
                                    "company": "Waymo",
                                    "location": location,
                                    "posted_at": ld_data.get("posted_at"),
                                    "description": description,
                                    "skills": [],
                                }
                            )
            finally:
                browser.close()
        return results


def _with_page_param(url: str, page_num: int) -> str:
    parsed = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != "page"]
    query.append(("page", str(page_num)))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))


def _strip_html(raw: str) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", str(raw or ""))).split())


def _parse_waymo_job_posting_ld_json(page_html: str) -> dict[str, object]:
    for match in LD_JSON_RE.finditer(page_html or ""):
        try:
            payload = json.loads(match.group(1))
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("@type") != "JobPosting":
            continue
        loc_str = _extract_ld_location(payload.get("jobLocation"))
        return {
            "title": str(payload.get("title") or "").strip(),
            "description": _strip_html(str(payload.get("description") or "")),
            "posted_at": payload.get("datePosted"),
            "location": loc_str,
        }
    return {}


def _extract_ld_location(job_location: object) -> str:
    items = job_location if isinstance(job_location, list) else [job_location]
    parts: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        addr = item.get("address") if isinstance(item.get("address"), dict) else item
        city = str(addr.get("addressLocality") or "").strip()
        region = str(addr.get("addressRegion") or "").strip()
        country = str(addr.get("addressCountry") or "").strip()
        loc = ", ".join(p for p in (city, region, country) if p)
        if loc and loc not in parts:
            parts.append(loc)
    return " | ".join(parts)


def _location_from_slug(slug: str) -> str:
    if "mountain-view-california-united-states" in slug:
        return "Mountain View, CA, United States"
    if "san-francisco-california-united-states" in slug:
        return "San Francisco, CA, United States"
    if "united-states" in slug:
        return "United States"
    return ""


_EXTRACT_SEARCH_LINKS_SCRIPT = """
() => {
  const seen = new Set();
  const rows = [];
  const anchors = Array.from(document.querySelectorAll('a[href*="/jobs/"]'));
  for (const a of anchors) {
    const href = a.href || '';
    if (!href || href.includes('/jobs/search')) continue;
    const text = (a.innerText || '').trim();
    if (!text || text.toLowerCase() === 'read more') continue;
    if (seen.has(href)) continue;
    seen.add(href);
    rows.push({ href, title: text });
  }
  return rows;
}
"""
