from __future__ import annotations

import html
import logging
import re
from pathlib import Path
from typing import Any

from job_hunter.browser_api import load_browser_api, normalize_browser_backend
from job_hunter.sources.base import SourceConnector

LOG = logging.getLogger(__name__)

BASE_URL = "https://app.ripplematch.com"
LOGIN_URL = "https://app.ripplematch.com/v2/login"
ROLE_TOKEN_PATTERN = re.compile(r"/student/recommendations/role/([a-zA-Z0-9_-]+)")
DEFAULT_PROFILE_DIR = str(Path(__file__).resolve().parent.parent.parent / ".ripplematch-profile")


class RippleMatchSource(SourceConnector):
    """Fetch structured RippleMatch recommendations and candidate matches."""

    def __init__(
        self,
        urls: list[str],
        profile_dir: str = DEFAULT_PROFILE_DIR,
        headless: bool = True,
        max_results: int = 25,
        page_timeout_seconds: int = 30,
        max_posting_age_days: int = 30,
        fetch_details: bool = True,
        browser_backend: str = "playwright",
    ) -> None:
        super().__init__(name="ripplematch")
        self.urls = urls
        self.profile_dir = profile_dir
        self.headless = headless
        self.max_results = max(max_results, 1)
        self.page_timeout_seconds = max(page_timeout_seconds, 5)
        self.max_posting_age_days = max(max_posting_age_days, 1)
        self.fetch_details = fetch_details
        self.browser_backend = normalize_browser_backend(browser_backend)
        self._fetch_meta: dict[str, object] = {}

    def fetch(self, timeout_seconds: int) -> list[dict]:
        _ = timeout_seconds
        profile_path = Path(self.profile_dir).expanduser()
        profile_path.mkdir(parents=True, exist_ok=True)
        browser_api = load_browser_api(self.browser_backend)
        with browser_api.sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                str(profile_path), channel="chrome", headless=self.headless
            )
            try:
                context.set_default_timeout(self.page_timeout_seconds * 1000)
                context.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
                page = context.pages[0] if context.pages else context.new_page()

                rows: list[dict] = []
                for target_url in self.urls:
                    token = _extract_role_token(target_url)
                    if token:
                        row = self._fetch_role_page(page, target_url, token)
                        if row:
                            rows.append(row)
                    else:
                        feed_rows = self._fetch_feed(page, target_url)
                        rows.extend(feed_rows[: self.max_results])

                self._fetch_meta = {"configured_query_keys": list(self.urls)}
                return _dedupe_rows(rows)
            finally:
                context.close()

    def get_fetch_meta(self) -> dict[str, object]:
        return dict(self._fetch_meta)

    def _fetch_role_page(self, page, target_url: str, token: str) -> dict | None:
        LOG.info("ripplematch_fetch_role_started url=%s token=%s", target_url, token)
        try:
            page.goto(target_url, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
        except Exception as exc:
            LOG.warning("ripplematch_role_navigation_failed url=%s error=%s", target_url, exc)
            return None

        _raise_for_auth_wall(page)

        # First, attempt to fetch structured role payload directly from the internal API
        api_data = None
        try:
            api_resp = page.evaluate(
                """async (token) => {
                    try {
                        const res = await fetch(`/api/v2/recommendations/roles/${token}`, {
                            headers: { 'Accept': 'application/json' }
                        });
                        if (!res.ok) return { status: res.status, data: null };
                        const body = await res.json();
                        return { status: 200, data: body };
                    } catch (e) {
                        return { status: 500, error: String(e), data: null };
                    }
                }""",
                token,
            )
            if isinstance(api_resp, dict) and api_resp.get("status") == 200 and isinstance(api_resp.get("data"), dict):
                api_data = api_resp["data"]
        except Exception as exc:
            LOG.warning("ripplematch_api_evaluate_failed token=%s error=%s", token, exc)

        if api_data:
            row = _build_row_from_api(api_data, target_url, token)
            if row:
                LOG.info("ripplematch_fetch_role_success_api url=%s title=%s company=%s", target_url, row.get("title"), row.get("company"))
                return row

        # Fallback to DOM extraction if API returned null or unparseable
        dom_row = _build_row_from_dom(page, target_url, token)
        if dom_row:
            LOG.info("ripplematch_fetch_role_success_dom url=%s title=%s company=%s", target_url, dom_row.get("title"), dom_row.get("company"))
            return dom_row

        LOG.warning("ripplematch_fetch_role_empty url=%s token=%s", target_url, token)
        return None

    def _fetch_feed(self, page, feed_url: str) -> list[dict]:
        LOG.info("ripplematch_fetch_feed_started url=%s", feed_url)
        try:
            page.goto(feed_url, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
        except Exception as exc:
            LOG.warning("ripplematch_feed_navigation_failed url=%s error=%s", feed_url, exc)
            return []

        _raise_for_auth_wall(page)

        feed_data = []
        try:
            feed_resp = page.evaluate(
                """async () => {
                    try {
                        const res = await fetch('/api/v2/recommendations/me/matched-jobs', {
                            headers: { 'Accept': 'application/json' }
                        });
                        if (!res.ok) return { status: res.status, data: [] };
                        const body = await res.json();
                        return { status: 200, data: Array.isArray(body) ? body : (body?.data || []) };
                    } catch (e) {
                        return { status: 500, error: String(e), data: [] };
                    }
                }"""
            )
            if isinstance(feed_resp, dict) and feed_resp.get("status") == 200:
                feed_data = feed_resp.get("data") or []
        except Exception as exc:
            LOG.warning("ripplematch_feed_evaluate_failed url=%s error=%s", feed_url, exc)

        results: list[dict] = []
        if isinstance(feed_data, list):
            for item in feed_data[: self.max_results]:
                if not isinstance(item, dict):
                    continue
                url_hash = str(item.get("url_hash") or "").strip()
                if not url_hash:
                    continue
                role_url = f"{BASE_URL}/v2/student/recommendations/role/{url_hash}"
                if self.fetch_details:
                    row = self._fetch_role_page(page, role_url, url_hash)
                    if row:
                        results.append(row)
                else:
                    results.append(_build_row_from_matched_job(item, feed_url))

        return results


def _extract_role_token(url: str) -> str | None:
    match = ROLE_TOKEN_PATTERN.search(url)
    if match:
        return match.group(1)
    cleaned = url.strip()
    if re.fullmatch(r"[a-zA-Z0-9_-]{6,64}", cleaned) and "http" not in cleaned:
        return cleaned
    return None


def _raise_for_auth_wall(page) -> None:
    current_url = page.url.lower()
    if "/login" in current_url or "/sign-in" in current_url or "fresh=true" in current_url:
        raise RuntimeError("RippleMatch session not authenticated. Run `python -m job_hunter.ripplematch_login` first.")


def _parse_work_authorization(code: Any) -> dict[str, Any]:
    """Parse RippleMatch work_authorization integer flag."""
    if isinstance(code, dict):
        return code
    try:
        val = int(code)
    except (TypeError, ValueError):
        return {"authorized": None, "future_sponsorship": None}

    # RippleMatch frontend mapping:
    # 1: Authorized: Yes, FutureSponsorship: No
    # 2: Authorized: No, FutureSponsorship: Yes
    # 4: Authorized: Yes, FutureSponsorship: Yes
    # 5: Authorized: No, FutureSponsorship: No
    if val == 1:
        return {"authorized": True, "future_sponsorship": False, "requires_us_auth": True}
    if val == 2:
        return {"authorized": False, "future_sponsorship": True, "sponsorship_available": True}
    if val == 4:
        return {"authorized": True, "future_sponsorship": True, "sponsorship_available": True}
    if val == 5:
        return {"authorized": False, "future_sponsorship": False}
    return {"raw_code": val}


def _build_row_from_api(data: dict, search_url: str, token: str) -> dict | None:
    role = data.get("role") or {}
    company_obj = role.get("company") or data.get("company") or {}
    title = str(role.get("name") or data.get("name") or "").strip()
    company = str(company_obj.get("name") or "").strip()

    if not title or not company:
        return None

    # Extract location
    locations_list = data.get("cities") or role.get("locations") or []
    locations_formatted: list[str] = []
    if isinstance(locations_list, list):
        for loc in locations_list:
            if isinstance(loc, dict):
                city = str(loc.get("city") or loc.get("name") or "").strip()
                state = str(loc.get("state") or loc.get("state_code") or "").strip()
                if city and state:
                    locations_formatted.append(f"{city}, {state}")
                elif city or state:
                    locations_formatted.append(city or state)
            elif isinstance(loc, str) and loc.strip():
                locations_formatted.append(loc.strip())
    location = "; ".join(filter(None, locations_formatted))
    job_loc_type = str(role.get("job_location_type") or "").strip()
    if job_loc_type and job_loc_type.lower() not in {"unknown", "none"}:
        if location:
            location = f"{location} ({job_loc_type})"
        else:
            location = job_loc_type

    # Extract description
    raw_desc = str(role.get("desc") or role.get("description") or "").strip()
    clean_desc = re.sub(r"<[^>]+>", " ", raw_desc)
    clean_desc = html.unescape(clean_desc)
    clean_desc = re.sub(r"\s+", " ", clean_desc).strip()

    # Work authorization
    work_auth_info = _parse_work_authorization(role.get("work_authorization"))
    sponsorship_available = work_auth_info.get("future_sponsorship") is True or work_auth_info.get("sponsorship_available") is True

    description = clean_desc
    if sponsorship_available:
        description = f"Visa sponsorship available. {description}".strip()
    elif work_auth_info.get("requires_us_auth"):
        description = f"US work authorization required (no sponsorship). {description}".strip()

    # Job type & internship flag
    emp_type = str(role.get("employment_type") or role.get("job_type") or "").strip().lower()
    is_intern = "intern" in emp_type or "intern" in title.lower() or "co-op" in emp_type or "co-op" in title.lower()
    job_type = "internship" if is_intern else "full_time"

    # Compensation
    comp_low = role.get("compensation_low")
    comp_high = role.get("compensation_high")
    comp_type = str(role.get("compensation_type") or role.get("pay_type") or "").strip()
    if comp_low or comp_high:
        comp_str = f"Compensation: ${comp_low or 0} - ${comp_high or 0} {comp_type}".strip()
        description = f"{description}\n\n{comp_str}"
        compensation_type = "paid"
    else:
        compensation_type = "unknown"

    role_url = f"{BASE_URL}/v2/student/recommendations/role/{token}"
    app_obj = data.get("application") or {}
    app_hash = str(data.get("applicationUrlHash") or app_obj.get("application_public_id") or "").strip()

    source_metadata: dict[str, object] = {
        "detail_fetch_attempted": True,
        "detail_quality_status": "detail_complete" if len(clean_desc) >= 400 else "detail_partial",
        "resolved_job_url": role_url,
        "work_authorization": work_auth_info,
        "employment_type": emp_type,
        "job_type": job_type,
        "deadline": role.get("deadline"),
        "role_uuid": str(role.get("uuid") or token),
    }
    if app_hash:
        source_metadata["application_public_id"] = app_hash

    return {
        "source": "ripplematch",
        "source_detail": search_url,
        "source_metadata": source_metadata,
        "external_id": token,
        "url": role_url,
        "title": title,
        "company": company,
        "location": location or "United States",
        "posted_at": None,
        "description": description or f"{title} at {company}",
        "compensation_type": compensation_type,
        "skills": [],
        "is_internship": is_intern,
        "job_type": job_type,
    }


def _build_row_from_matched_job(item: dict, search_url: str) -> dict:
    url_hash = str(item.get("url_hash") or "").strip()
    title = str(item.get("name") or "").strip()
    company_obj = item.get("recommended_company") or {}
    company = str(company_obj.get("name") or "").strip()
    role_url = f"{BASE_URL}/v2/student/recommendations/role/{url_hash}"

    locations = item.get("locations") or []
    location_str = "; ".join(str(loc) for loc in locations if str(loc).strip())
    job_loc_type = str(item.get("job_location_type") or "").strip()
    if job_loc_type and job_loc_type.lower() not in {"unknown", "none"}:
        location_str = f"{location_str} ({job_loc_type})".strip()

    emp_type = str(item.get("job_type") or "").strip().lower()
    is_intern = "intern" in emp_type or "intern" in title.lower()

    return {
        "source": "ripplematch",
        "source_detail": search_url,
        "source_metadata": {
            "detail_fetch_attempted": False,
            "detail_quality_status": "summary_only",
            "resolved_job_url": role_url,
            "url_hash": url_hash,
        },
        "external_id": url_hash,
        "url": role_url,
        "title": title,
        "company": company,
        "location": location_str or "United States",
        "posted_at": None,
        "description": f"{title} at {company}. RippleMatch recommendation match.",
        "compensation_type": "unknown",
        "skills": [],
        "is_internship": is_intern,
        "job_type": "internship" if is_intern else "full_time",
    }


def _build_row_from_dom(page, target_url: str, token: str) -> dict | None:
    try:
        title = str(page.locator("h1, h2, [data-testid*='role-title'], [class*='role-name']").first.inner_text() or "").strip()
        body_text = str(page.locator("body").inner_text() or "").strip()
    except Exception:
        return None

    if not title:
        return None

    lines = [l.strip() for l in body_text.splitlines() if l.strip()]
    company = ""
    for line in lines[:20]:
        if line != title and len(line) < 60 and not any(w in line.lower() for w in ("ripplematch", "recommendation", "role", "overview", "match", "login", "cookie")):
            company = line
            break

    is_intern = "intern" in title.lower() or "intern" in body_text.lower()
    role_url = f"{BASE_URL}/v2/student/recommendations/role/{token}"

    return {
        "source": "ripplematch",
        "source_detail": target_url,
        "source_metadata": {
            "detail_fetch_attempted": True,
            "detail_quality_status": "detail_complete" if len(body_text) >= 400 else "detail_partial",
            "resolved_job_url": role_url,
        },
        "external_id": token,
        "url": role_url,
        "title": title,
        "company": company or "Unknown Company",
        "location": "United States",
        "posted_at": None,
        "description": body_text,
        "compensation_type": "unknown",
        "skills": [],
        "is_internship": is_intern,
        "job_type": "internship" if is_intern else "full_time",
    }


def _dedupe_rows(rows: list[dict]) -> list[dict]:
    best_by_key: dict[str, dict] = {}
    for row in rows:
        key = row.get("external_id") or row.get("url") or f"{row.get('company')}|{row.get('title')}"
        if not key:
            continue
        current = best_by_key.get(key)
        if current is None or len(str(row.get("description") or "")) > len(str(current.get("description") or "")):
            best_by_key[key] = row
    return list(best_by_key.values())
