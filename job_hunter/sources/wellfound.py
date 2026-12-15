from __future__ import annotations

import logging
from pathlib import Path

from job_hunter.browser_api import load_browser_api
from job_hunter.sources.base import SourceConnector

LOG = logging.getLogger(__name__)


class WellfoundAccessWallError(RuntimeError):
    """Raised when Wellfound presents a login wall or Cloudflare Turnstile gate."""


class WellfoundSource(SourceConnector):
    """Persistent-profile Playwright connector for Wellfound startup roles."""

    def __init__(
        self,
        search_urls: list[str],
        profile_dir: str,
        *,
        headless: bool = True,
        max_results: int = 25,
        page_timeout_seconds: int = 30,
        browser_backend: str = "playwright",
    ) -> None:
        super().__init__(name="wellfound")
        self.search_urls = search_urls
        self.profile_dir = str(Path(profile_dir).expanduser())
        self.headless = bool(headless)
        self.max_results = max(1, int(max_results))
        self.page_timeout_seconds = max(5, int(page_timeout_seconds))
        self.browser_backend = browser_backend

    def fetch(self, timeout_seconds: int) -> list[dict]:
        del timeout_seconds
        profile_path = Path(self.profile_dir)
        if not profile_path.exists():
            raise WellfoundAccessWallError(
                "Wellfound profile not initialized. Run `uv run python -m job_hunter.wellfound_login` first."
            )

        browser_api = load_browser_api(self.browser_backend)
        results: list[dict] = []
        seen_urls: set[str] = set()

        with browser_api.sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile_path),
                channel="chrome",
                headless=self.headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(self.page_timeout_seconds * 1000)
                for search_url in self.search_urls:
                    if len(results) >= self.max_results:
                        break
                    page.goto(search_url, wait_until="domcontentloaded")
                    page.wait_for_timeout(2000)
                    _raise_for_access_wall(page.url, page.title())

                    cards = page.evaluate(_EXTRACT_CARDS_SCRIPT) or []
                    for card in cards:
                        if len(results) >= self.max_results:
                            break
                        if not isinstance(card, dict):
                            continue
                        job_url = str(card.get("url") or "").strip()
                        title = str(card.get("title") or "").strip()
                        company = str(card.get("company") or "").strip()
                        if not job_url or not title or not company or job_url in seen_urls:
                            continue
                        seen_urls.add(job_url)
                        results.append(
                            {
                                "source": self.name,
                                "source_detail": search_url,
                                "external_id": job_url.rstrip("/").split("/")[-1],
                                "url": job_url,
                                "title": title,
                                "company": company,
                                "location": str(card.get("location") or "").strip(),
                                "posted_at": None,
                                "description": str(card.get("summary") or f"{title} at {company}").strip(),
                                "skills": [],
                            }
                        )
            finally:
                context.close()
        return results


def _raise_for_access_wall(url: str, title: str) -> None:
    lowered_url = str(url or "").lower()
    lowered_title = str(title or "").lower()
    if "/login" in lowered_url or "just a moment" in lowered_title or "security check" in lowered_title:
        raise WellfoundAccessWallError(
            "Wellfound session blocked by login or Turnstile gate. "
            "Run `uv run python -m job_hunter.wellfound_login` in a visible browser window first."
        )


_EXTRACT_CARDS_SCRIPT = """
() => {
  const rows = [];
  const anchors = Array.from(document.querySelectorAll('a[href*="/jobs/"]'));
  for (const a of anchors) {
    const href = a.href || '';
    if (!href.includes('/jobs/')) continue;
    const title = (a.innerText || '').trim();
    if (!title || title.length < 3) continue;
    const container = a.closest('[data-test="StartupResult"], [class*="styles_component"], li, div') || a.parentElement;
    const summary = container ? (container.innerText || '').trim() : title;
    const lines = summary.split('\\n').map(s => s.trim()).filter(Boolean);
    const company = lines[0] && lines[0] !== title ? lines[0] : '';
    if (!company) continue;
    rows.push({ url: href, title, company, location: '', summary });
  }
  return rows;
}
"""
