from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from job_hunter.browser_api import load_browser_api
from job_hunter.sources.base import SourceConnector

LOG = logging.getLogger(__name__)


class JackAndJillAccessWallError(RuntimeError):
    """Raised when Jack & Jill requires authentication at app.jackandjill.ai/sign-in."""


class JackAndJillSource(SourceConnector):
    """Persistent-profile Playwright connector for authenticated Jack & Jill job matches."""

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
        super().__init__(name="jackandjill")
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
            raise JackAndJillAccessWallError(
                "Jack & Jill profile not initialized. Run `uv run python -m job_hunter.jackandjill_login` first."
            )

        browser_api = load_browser_api(self.browser_backend)
        results: list[dict] = []
        seen_keys: set[str] = set()
        captured_payloads: list[Any] = []

        with browser_api.sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile_path),
                channel="chrome",
                headless=self.headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(self.page_timeout_seconds * 1000)

                def _on_response(response) -> None:
                    try:
                        content_type = str(response.headers.get("content-type") or "").lower()
                        if "application/json" not in content_type:
                            return
                        url_lower = str(response.url or "").lower()
                        if any(tok in url_lower for tok in ("job", "role", "match", "recommend", "opportunit")):
                            captured_payloads.append(response.json())
                    except Exception:
                        pass

                page.on("response", _on_response)

                for search_url in self.search_urls:
                    if len(results) >= self.max_results:
                        break
                    _goto_with_fallback(page, search_url, browser_api.timeout_error)
                    for _ in range(24):
                        page.wait_for_timeout(500)
                        if any(_extract_jobs_from_payload(p, source_detail=search_url) for p in captured_payloads):
                            page.wait_for_timeout(500)
                            break
                    _raise_for_access_wall(page.url)

                    for payload in captured_payloads:
                        for row in _extract_jobs_from_payload(payload, source_detail=search_url):
                            key = str(row.get("external_id") or row.get("url") or "")
                            if key and key not in seen_keys and len(results) < self.max_results:
                                seen_keys.add(key)
                                results.append(row)
                    captured_payloads.clear()

                    if len(results) < self.max_results:
                        dom_cards = page.evaluate(_EXTRACT_DOM_CARDS_SCRIPT) or []
                        for card in dom_cards:
                            if len(results) >= self.max_results:
                                break
                            row = _build_dom_row(card, source_detail=search_url)
                            if row is None:
                                continue
                            key = str(row.get("external_id") or row.get("url") or "")
                            if key and key not in seen_keys:
                                seen_keys.add(key)
                                results.append(row)
            finally:
                context.close()
        return results

    def mark_jobs_tracked(self, job_match_ids: list[str]) -> int:
        """Mark ingested Jack & Jill job matches as Saved (tracked) on app.jackandjill.ai."""
        clean_ids = [str(jid).strip() for jid in job_match_ids if str(jid).strip()]
        if not clean_ids:
            return 0
        profile_path = Path(self.profile_dir)
        if not profile_path.exists():
            return 0

        browser_api = load_browser_api(self.browser_backend)
        auth_headers: list[str] = []
        marked = 0

        with browser_api.sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile_path),
                channel="chrome",
                headless=self.headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(self.page_timeout_seconds * 1000)

                def _on_request(request) -> None:
                    if "api.jackandjill.ai" in str(request.url or "") and not auth_headers:
                        auth = str(request.headers.get("authorization") or "").strip()
                        if auth:
                            auth_headers.append(auth)

                page.on("request", _on_request)
                bootstrap_url = self.search_urls[0] if self.search_urls else "https://app.jackandjill.ai/jack/dashboard/inbox"
                _goto_with_fallback(page, bootstrap_url, browser_api.timeout_error)
                for _ in range(24):
                    page.wait_for_timeout(500)
                    if auth_headers:
                        break
                _raise_for_access_wall(page.url)
                if not auth_headers:
                    LOG.warning("jackandjill_mark_tracked_missing_auth_header count=%s", len(clean_ids))
                    return 0

                marked = int(
                    page.evaluate(
                        """async ({ids, auth}) => {
                            let ok = 0;
                            for (const id of ids) {
                                try {
                                    const resp = await fetch(`https://api.jackandjill.ai/candidate/job/match/${id}/stage`, {
                                        method: "PATCH",
                                        headers: {
                                            "Content-Type": "application/json",
                                            "Authorization": auth,
                                        },
                                        body: JSON.stringify({ stage: "saved" }),
                                    });
                                    if (resp.ok) ok += 1;
                                } catch (e) {}
                            }
                            return ok;
                        }""",
                        {"ids": clean_ids, "auth": auth_headers[0]},
                    )
                    or 0
                )
                LOG.info("jackandjill_jobs_marked_tracked requested=%s marked=%s", len(clean_ids), marked)
            finally:
                context.close()
        return marked


def _goto_with_fallback(page: Any, url: str, timeout_error: type[Exception]) -> None:
    """Navigate with wait_until='commit' and retry once on transient SPA timeout."""
    try:
        page.goto(url, wait_until="commit")
    except timeout_error:
        LOG.warning("jackandjill_goto_timeout_retry url=%s", url)
        page.goto(url, wait_until="commit")


def _raise_for_access_wall(url: str) -> None:
    lowered = str(url or "").lower()
    if "/sign-in" in lowered or "/sign-up" in lowered or "/login" in lowered:
        raise JackAndJillAccessWallError(
            "Jack & Jill session not authenticated. Run `uv run python -m job_hunter.jackandjill_login` first."
        )


def _extract_jobs_from_payload(payload: Any, *, source_detail: str) -> list[dict]:
    rows: list[dict] = []
    candidates: list[dict] = []
    _collect_job_dicts(payload, candidates)
    for item in candidates:
        title = str(
            item.get("title") or item.get("position") or item.get("role_title") or item.get("job_title") or ""
        ).strip()
        company_raw = item.get("company") or item.get("company_name") or item.get("organization")
        if isinstance(company_raw, dict):
            company = str(company_raw.get("name") or "").strip()
        else:
            company = str(company_raw or "").strip()
        if not title or not company:
            continue
        ext_id = str(item.get("id") or item.get("job_id") or item.get("uuid") or "").strip()
        job_url = str(
            item.get("external_url") or item.get("url") or item.get("apply_url") or item.get("job_url") or ""
        ).strip()
        if not job_url and ext_id:
            job_url = f"https://app.jackandjill.ai/jack/dashboard/jobs/kanban/{ext_id}"
        if not job_url:
            continue
        description = str(
            item.get("job_description")
            or item.get("description")
            or item.get("description_summary")
            or item.get("summary")
            or f"{title} at {company}"
        ).strip()
        rows.append(
            {
                "source": "jackandjill",
                "source_detail": source_detail,
                "external_id": ext_id or job_url,
                "url": job_url,
                "title": title,
                "company": company,
                "location": str(item.get("location") or item.get("locations") or "").strip(),
                "posted_at": item.get("posted_at") or item.get("created_at") or item.get("updated_at"),
                "description": description,
                "skills": item.get("skills") if isinstance(item.get("skills"), list) else [],
            }
        )
    return rows


def _collect_job_dicts(node: Any, out: list[dict]) -> None:
    if isinstance(node, list):
        for elem in node:
            _collect_job_dicts(elem, out)
    elif isinstance(node, dict):
        if any(k in node for k in ("title", "position", "role_title", "job_title")) and any(
            k in node for k in ("company", "company_name", "organization")
        ):
            out.append(node)
        for val in node.values():
            if isinstance(val, (dict, list)):
                _collect_job_dicts(val, out)


def _build_dom_row(card: object, *, source_detail: str) -> dict | None:
    if not isinstance(card, dict):
        return None
    url = str(card.get("url") or "").strip()
    title = str(card.get("title") or "").strip()
    company = str(card.get("company") or "").strip()
    if not url or not title or not company:
        return None
    ext_id = url.rstrip("/").split("/")[-1]
    return {
        "source": "jackandjill",
        "source_detail": source_detail,
        "external_id": ext_id,
        "url": url,
        "title": title,
        "company": company,
        "location": str(card.get("location") or "").strip(),
        "posted_at": None,
        "description": str(card.get("summary") or f"{title} at {company}").strip(),
        "skills": [],
    }


_EXTRACT_DOM_CARDS_SCRIPT = """
() => {
  const rows = [];
  const anchors = Array.from(document.querySelectorAll('a[href*="/jobs/"]'));
  for (const a of anchors) {
    const href = a.href || '';
    if (!href.includes('/jobs/') || href.includes('/jobs/collections/')) continue;
    const container = a.closest('article, li, [role="listitem"], div') || a.parentElement;
    const summary = container ? (container.innerText || '').trim() : (a.innerText || '').trim();
    const lines = summary.split('\\n').map(s => s.trim()).filter(Boolean);
    const title = (a.innerText || '').trim() || (lines[0] || '');
    const company = lines.find(l => l !== title && !l.startsWith('$')) || '';
    if (!title || !company) continue;
    rows.push({ url: href, title, company, location: '', summary });
  }
  return rows;
}
"""
