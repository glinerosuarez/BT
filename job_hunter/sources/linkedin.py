from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from hashlib import sha1
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from job_hunter.browser_api import load_browser_api, normalize_browser_backend
from job_hunter.sources.base import SourceConnector

LOG = logging.getLogger(__name__)

DETAIL_TEXT_SCRIPT = """
() => {
  const isSearchPage = window.location.pathname.includes('/jobs/search') || window.location.pathname.includes('/search');
  const minLeft = isSearchPage ? window.innerWidth * 0.3 : 0;

  const selectors = [
    '#job-details',
    '.show-more-less-html__markup',
    '.jobs-description__content',
    '.jobs-description-content',
    '.jobs-box__html-content',
    'article.jobs-description__container',
    '[data-view-name="job-details"]',
    '[data-view-name="job-detail-page"]',
    '.jobs-description',
  ];
  for (const selector of selectors) {
    for (const node of Array.from(document.querySelectorAll(selector))) {
      const rect = node.getBoundingClientRect();
      if (rect.left >= minLeft && (node.innerText || '').trim().length > 30) {
        return (node.innerText || '').trim();
      }
    }
  }

  let best = '';
  const searchPhrases = [
    'about the job',
    'acerca del empleo',
    'job description',
    'descripción del empleo',
    'descripción del puesto',
    'sobre el empleo',
    'sobre el puesto',
    'the role',
    'role description',
    'responsibilities',
    'responsabilidades',
    'qualifications',
    'requisitos',
  ];
  const tags = isSearchPage ? 'div, section, article' : 'main, section, article, div';
  for (const node of Array.from(document.querySelectorAll(tags))) {
    const rect = node.getBoundingClientRect();
    if (rect.left < minLeft || rect.width < 150) continue;
    const t = (node.innerText || '').trim();
    if (!t || t.length < 100) continue;
    const lower = t.toLowerCase();
    if (searchPhrases.some(phrase => lower.includes(phrase))) {
      if (!best) {
        best = t;
      } else if (t.length >= 400) {
        if (best.length < 400 || t.length < best.length) {
          best = t;
        }
      } else if (best.length < 400 && t.length > best.length) {
        best = t;
      }
    }
  }
  return best;
}
"""

EXTERNAL_APPLY_URL_SCRIPT = """
() => {
  const normalize = (value) => {
    const raw = (value || '').trim();
    if (!raw) return '';
    try {
      const url = new URL(raw, window.location.href);
      return url.href || '';
    } catch (_) {
      return raw;
    }
  };
  const candidates = Array.from(document.querySelectorAll('a[href], button, [role="button"]'));
  const match = candidates.find((candidate) => {
    const text = (candidate.innerText || candidate.getAttribute('aria-label') || '').trim().toLowerCase();
    return text === 'apply' || text === 'apply now' || text === 'solicitar' || text === 'solicitar ahora';
  });
  if (match) {
    if (match.href) return normalize(match.href);
    const anchor = match.closest('a[href]');
    if (anchor && anchor.href) return normalize(anchor.href);
  }
  return '';
}
"""

# Selectors used when scraping an external ATS page directly for description text.
ATS_DESCRIPTION_SELECTORS = [
    # Workday
    "[data-automation-id='jobPostingDescription']",
    # Greenhouse
    "#content",
    "#job-description",
    ".job-description",
    # Ashby / Lever
    "[class*='description']",
    "[class*='job-detail']",
    "[class*='posting-description']",
    # SuccessFactors
    ".sfdc_richtext",
    # Generic
    "article",
    "main",
]

ATS_DESCRIPTION_SCRIPT = """
() => {
  const selectors = [
    "[data-automation-id='jobPostingDescription']",
    "#content",
    "#job-description",
    ".job-description",
    "[class*='description']",
    "[class*='job-detail']",
    "[class*='posting-description']",
    ".sfdc_richtext",
    "article",
    "main",
  ];
  for (const sel of selectors) {
    const node = document.querySelector(sel);
    if (node && (node.innerText || '').trim().length > 100) {
      return (node.innerText || '').trim();
    }
  }
  return (document.body ? (document.body.innerText || '') : '').trim();
}
"""

# These ATS domains host external job descriptions that can be scraped
# directly when the LinkedIn page shows only a redirect card.
EXTERNAL_ATS_DOMAINS = (
    "myworkdayjobs.com",
    "greenhouse.io",
    "job-boards.greenhouse.io",
    "boards.greenhouse.io",
    "ashbyhq.com",
    "jobs.ashbyhq.com",
    "lever.co",
    "jobs.lever.co",
    "jobvite.com",
    "icims.com",
    "smartrecruiters.com",
    "taleo.net",
    "successfactors.com",
    "sap.com",
    "bamboohr.com",
    "rippling.com",
    "recruitee.com",
    "wd1.myworkdayjobs.com",
    "wd3.myworkdayjobs.com",
    "wd5.myworkdayjobs.com",
    "wd12.myworkdayjobs.com",
    "wd108.myworkdayjobs.com",
)

# Minimum description length to consider the detail fetch successful.
_DETAIL_MIN_LENGTH = 400

EXPAND_MORE_SCRIPT = """
() => {
  let clicked = 0;
  const targetSelectors = [
    'button.jobs-description__footer-button',
    'button.show-more-less-html__button',
    'button[data-tracking-control-name*="more"]',
    'button[aria-label*="more" i]',
    'button[aria-label*="más" i]',
    'button[aria-label*="expand" i]',
    '.artdeco-button[aria-expanded="false"]',
    'button',
    'div[role="button"]',
    'span[role="button"]',
  ];
  const moreTextPatterns = [
    'show more', 'see more', 'more',
    'ver más', 'mostrar más', 'leer más',
    'ver mas', 'mostrar mas', 'leer mas',
    'expand',
  ];
  const forbiddenPatterns = [
    'job', 'jobs', 'empleo', 'puesto', 'similar', 'like this',
    'recommend', 'option', 'opción', 'search', 'alert', 'notification',
    'apply', 'solicitar', 'share', 'compartir', 'save', 'guardar',
  ];
  const seen = new Set();
  for (const selector of targetSelectors) {
    for (const node of Array.from(document.querySelectorAll(selector))) {
      if (seen.has(node)) continue;
      // Never click anchors or elements inside an anchor that has an href
      if (node.tagName.toLowerCase() === 'a' || node.closest('a[href]')) {
        continue;
      }
      const text = (node.innerText || node.getAttribute('aria-label') || '').trim().toLowerCase();
      if (!text) continue;
      if (forbiddenPatterns.some(bad => text.includes(bad))) {
        continue;
      }
      const matches = moreTextPatterns.some(pat => text === pat || text.startsWith(pat) || text.endsWith(pat));
      if (!matches && !node.classList.contains('jobs-description__footer-button') && !node.classList.contains('show-more-less-html__button')) {
        continue;
      }
      const rect = node.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      try {
        node.click();
        seen.add(node);
        clicked += 1;
      } catch (_) {}
    }
  }
  return clicked;
}
"""

JOB_CANDIDATES_SCRIPT = """
() => {
  const rows = [];
  const cards = Array.from(document.querySelectorAll('div[role="button"]'));
  const agePattern = /(reposted|posted|publicado|compartido|hace\\s+\\d+\\s*(hora|horas|día|días|semana|semanas|mes|meses)|\\d+\\s*(hour|hours|day|days|week|weeks|month|months)\\s+ago)/i;
  cards.forEach((card, rawIndex) => {
    const text = (card.innerText || '').trim();
    if (!text) return;
    const rect = card.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    if (rect.left > window.innerWidth * 0.45) return;
    if (!agePattern.test(text)) return;
    const lineCount = text.split('\\n').map((line) => line.trim()).filter(Boolean).length;
    if (lineCount < 4) return;
    const anchor = card.querySelector('a[href*="/jobs/view/"]');
    rows.push({
      card_text: text,
      card_url: anchor ? (anchor.href || '') : '',
      raw_index: rawIndex,
    });
  });
  return rows;
}
"""

SEARCH_PANE_STATUS_SCRIPT = """
() => {
  const minLeft = window.innerWidth * 0.3;
  const parents = Array.from(document.querySelectorAll('div, main, section, article')).filter(el => {
    const rect = el.getBoundingClientRect();
    return rect.left >= minLeft && rect.width > 200 && rect.height > 200;
  });
  const root = parents.find(el => {
    const p = el.parentElement;
    if (!p) return true;
    const r = p.getBoundingClientRect();
    return r.left < minLeft;
  });
  const paneText = root ? (root.innerText || '') : '';
  const repostRegex = /(?:\\b(?:re[- ]?posted|compartido|se\\s+volvi[oó]\\s+a\\s+publicar|vuelto\\s+a\\s+publicar)\\b)/i;
  const closedRegex = /(?:no longer accepting applications|no longer accepting applicants|applications are no longer being accepted|this job is no longer available|this job has been closed|ya no acepta solicitudes|ya no se aceptan solicitudes)/i;

  const topLines = paneText.split('\\n').map(l => l.trim()).filter(Boolean).slice(0, 40);
  const topBlob = topLines.join(' \\n ');

  let isReposted = repostRegex.test(topBlob);
  if (!isReposted) {
    const leaves = Array.from(document.querySelectorAll('strong, span, p, div, time, em')).filter(el => {
      const rect = el.getBoundingClientRect();
      return rect.left >= minLeft && rect.width > 0 && rect.height > 0 && el.children.length === 0;
    });
    if (leaves.some(el => repostRegex.test((el.innerText || '').trim()))) {
      isReposted = true;
    }
  }
  const isClosed = closedRegex.test(topBlob);
  return { is_reposted: isReposted, is_closed: isClosed };
}
"""


RELATIVE_AGE_RE = re.compile(
    r"\b(?:(?:reposted|posted)\s*)?(?:(?:hace)\s*)?(\d+)\s*(hours?|hrs?|hr|days?|d|weeks?|wks?|wk|months?|mos?|mo|horas?|d[ií]as?|semanas?|meses?)\s*(?:ago)?\b",
    re.IGNORECASE,
)
JOB_URL_RE = re.compile(r"/jobs/view/(?:[^/]+/)?(\d+)")
LOCATION_HINT_RE = re.compile(
    r"\b(remote|remoto|hybrid|híbrido|on-site|onsite|presencial|united states|estados unidos|new york|nueva york|san francisco|los angeles|seattle|austin|boston|chicago|washington, dc|san jos[eé])\b",
    re.IGNORECASE,
)
LINKEDIN_CLOSED_PATTERNS = (
    "no longer accepting applications",
    "no longer accepting applicants",
    "applications are no longer being accepted",
    "this job is no longer available",
    "this job has been closed",
    "ya no acepta solicitudes",
    "ya no se aceptan solicitudes",
)
GENERIC_NOISE_LINES = {
    "jobs",
    "search",
    "saved",
    "easy apply",
    "apply",
    "apply now",
    "join now",
    "sign in",
    "show more",
    "show less",
    "see more",
    "see less",
    "ver más",
    "ver mas",
    "ver menos",
    "mostrar más",
    "mostrar mas",
    "mostrar menos",
    "leer más",
    "leer mas",
    "guardar",
    "solicitar",
    "solicitar ahora",
    "solicitud sencilla",
    "visto",
    "empleos",
    "buscar",
    "adelántate a solicitar el empleo",
    "evaluando solicitudes de forma activa",
    "alumni work here",
    "antiguos alumnos trabajan aquí",
    "early applicant",
    "see how you compare",
    "ve cómo encajas",
    "easy",
    "company",
    "empresa",
    "remote",
    "remoto",
    "hybrid",
    "híbrido",
    "on-site",
    "onsite",
    "presencial",
    "past 24 hours",
    "últimas 24 horas",
    "experience level",
    "nivel de experiencia",
    "employment type",
    "tipo de empleo",
    "under 10 applicants",
    "menos de 10 solicitudes",
    "in my network",
    "en mi red",
    "all filters",
    "todos los filtros",
    "benefits found in job post",
    "beneficios encontrados en la publicación",
}
STOP_MARKERS = {
    "seniority level",
    "employment type",
    "job function",
    "industries",
    "get job alerts",
    "similar jobs",
    "people also viewed",
    "set alert",
    "benefits",
    "people you can reach out to",
    "about the company",
    "more jobs",
    "see more jobs like this",
    "looking for talent?",
    "questions? visit our help center.",
    "personas con las que puedes hablar",
    "more jobs",
    "ofertas de empleo similares",
    "más ofertas de empleo",
    "información exclusiva sobre",
    "about the company",
    "tendencia de contratación",
    "acerca de la empresa",
    "interested in working with us in the future?",
    "interesado en trabajar con nosotros en el futuro?",
    "trending employee content",
}

START_DESCRIPTION_MARKERS = {
    "about the job",
    "job description",
    "acerca del empleo",
    "descripción del empleo",
    "descripción del puesto",
    "sobre el empleo",
    "sobre el puesto",
    "the role",
    "about the role",
    "about this role",
    "role description",
    "role overview",
}

DETAIL_SPLIT_MARKERS = (
    "About the job",
    "Acerca del empleo",
    "Job description",
    "Descripción del empleo",
    "Descripción del puesto",
    "Sobre el empleo",
    "Sobre el puesto",
    "The role",
    "About the role",
    "Role description",
    "Save",
    "Apply",
    "Easy Apply",
    "Show match details",
    "Tailor my resume",
    "Create cover letter",
    "Help me stand out",
    "People you can reach out to",
    "Set alert for similar jobs",
    "Benefits found in job post",
    "About the company",
    "More jobs",
    "See more jobs like this",
    "Looking for talent?",
    "Questions? Visit our Help Center.",
    "Personas con las que puedes hablar",
    "Información exclusiva sobre",
    "Acerca de la empresa",
    "Más ofertas de empleo",
    "Tendencia de contratación",
)

LEADING_NOISE_PREFIXES = (
    "0 notifications",
    "0 notificaciones",
    "ir al contenido principal",
    "ir a contenido principal",
    "ir a al margen",
    "ir a pie de página",
    "pasar al contenido principal",
    "pasar a la búsqueda",
    "skip to main content",
    "skip to primary content",
    "skip to contenido principal",
    "skip to al margen",
    "skip to aside",
    "skip to pie de página",
    "skip to footer",
    "inicio",
    "home",
    "mi red",
    "my network",
    "empleos",
    "jobs",
    "mensajes",
    "messaging",
    "notificaciones",
    "notifications",
    "más",
    "yo",
    "me",
    "para negocios",
    "for business",
    "learning",
)

INVALID_HEADER_PREFIXES = (
    "save",
    "guardar",
    "notifications",
    "notificaciones",
    "use ai to assess how you fit",
    "utiliza ia para evaluar cómo encajas",
    "show match details",
    "tailor my resume",
    "create cover letter",
    "help me stand out",
    "benefits found in job post",
    "beneficios encontrados en la publicación",
    "easy apply",
    "easy",
    "company",
)


class LinkedInSource(SourceConnector):
    def __init__(
        self,
        search_urls: list[str],
        profile_dir: str,
        headless: bool,
        max_results: int,
        page_timeout_seconds: int,
        max_posting_age_days: int,
        fetch_details: bool = True,
        browser_backend: str = "playwright",
    ) -> None:
        super().__init__(name="linkedin")
        self.search_urls = search_urls
        self.profile_dir = profile_dir
        self.headless = headless
        self.max_results = max(max_results, 1)
        self.page_timeout_seconds = max(page_timeout_seconds, 5)
        self.max_posting_age_days = max(max_posting_age_days, 1)
        self.fetch_details = fetch_details
        self.browser_backend = normalize_browser_backend(browser_backend)
        self._timeout_error: type[Exception] = Exception
        self._fetch_meta: dict[str, object] = {}

    def fetch(self, timeout_seconds: int) -> list[dict]:
        _ = timeout_seconds
        profile_path = Path(self.profile_dir).expanduser()
        profile_path.mkdir(parents=True, exist_ok=True)

        browser_api = load_browser_api(self.browser_backend)
        self._timeout_error = browser_api.timeout_error
        with browser_api.sync_playwright() as playwright:
            results: list[dict] = []
            search_urls, job_urls = _partition_linkedin_urls(self.search_urls)
            configured_query_keys = [_normalize_search_url(url) for url in search_urls]
            item_results: list[dict[str, str]] = []
            self._fetch_meta = {
                "configured_query_keys": configured_query_keys,
                "item_results": item_results,
            }
            total_search_urls = len(search_urls)
            for index, search_url in enumerate(search_urls, start=1):
                normalized_search_url = _normalize_search_url(search_url)
                LOG.info(
                    "linkedin_search_fetch_started index=%s total=%s url=%s",
                    index,
                    total_search_urls,
                    normalized_search_url,
                )
                context = None
                query_page = None
                try:
                    context = self._launch_context(playwright, profile_path)
                    query_page = context.new_page()
                    query_page.set_default_timeout(self.page_timeout_seconds * 1000)
                    query_page.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
                    rows = self._fetch_search_page(query_page, normalized_search_url)
                except Exception as exc:
                    item_results.append({"item": normalized_search_url, "status": "failure", "error": str(exc)})
                    LOG.warning("linkedin_search_fetch_failed url=%s error=%s", normalized_search_url, exc)
                    continue
                finally:
                    if query_page is not None:
                        try:
                            query_page.close()
                        except Exception:
                            pass
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
                item_results.append({"item": normalized_search_url, "status": "success", "error": ""})
                LOG.info(
                    "linkedin_search_fetch_finished index=%s total=%s url=%s fetched_count=%s",
                    index,
                    total_search_urls,
                    normalized_search_url,
                    len(rows),
                )
                results.extend(rows)
            for job_url in job_urls:
                context = None
                job_page = None
                try:
                    context = self._launch_context(playwright, profile_path)
                    job_page = context.new_page()
                    job_page.set_default_timeout(self.page_timeout_seconds * 1000)
                    job_page.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
                    parsed = self._fetch_job_page(job_page, job_url)
                    if parsed is not None:
                        results.append(parsed)
                except Exception as exc:
                    item_results.append({"item": job_url, "status": "failure", "error": str(exc)})
                    LOG.warning("linkedin_job_fetch_failed url=%s error=%s", job_url, exc)
                    continue
                finally:
                    if job_page is not None:
                        try:
                            job_page.close()
                        except Exception:
                            pass
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
                item_results.append({"item": job_url, "status": "success", "error": ""})
            return _dedupe_rows(results)

    def get_fetch_meta(self) -> dict[str, object]:
        return dict(self._fetch_meta)

    def _launch_context(self, playwright, profile_path: Path):
        context = playwright.chromium.launch_persistent_context(
            str(profile_path),
            channel="chrome",
            headless=self.headless,
        )
        context.set_default_timeout(self.page_timeout_seconds * 1000)
        context.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
        return context

    def _fetch_search_page(self, page, search_url: str) -> list[dict]:
        self._goto_linkedin_page(page, search_url)
        if _page_requires_login(page.url):
            raise RuntimeError("LinkedIn session not authenticated. Run `python -m job_hunter.linkedin_login` first.")

        candidates = self._load_search_candidates(page, search_url)
        rows: list[dict] = []
        max_cards = min(len(candidates), self.max_results)
        for card_index, candidate in enumerate(candidates[: self.max_results], start=1):
            card_text = str(candidate.get("card_text") or "").strip()
            candidate_url = _canonical_linkedin_job_url(str(candidate.get("card_url") or "").strip())
            card = _parse_card_text(card_text, fallback_url=candidate_url or search_url)
            title = str(card.get("title") or "").strip()
            if not title:
                continue
            if bool(card.get("is_reposted")):
                LOG.info(
                    "linkedin_card_skipped_reposted url=%s card_index=%s max_cards=%s title=%s",
                    search_url,
                    card_index,
                    max_cards,
                    title,
                )
                continue
            if _is_card_older_than_lookback(card, self.max_posting_age_days):
                LOG.info(
                    "linkedin_search_stopped_on_age url=%s card_index=%s max_cards=%s title=%s",
                    search_url,
                    card_index,
                    max_cards,
                    title,
                )
                break

            LOG.info(
                "linkedin_card_fetch_started url=%s card_index=%s max_cards=%s title=%s",
                search_url,
                card_index,
                max_cards,
                title,
            )
            detail_text = ""
            external_apply_url = ""
            job_url = ""
            raw_index = int(candidate.get("raw_index") or 0)
            locator = page.locator('div[role="button"]').nth(raw_index)
            locator_url = self._extract_card_job_url(locator)
            if locator_url:
                card["url"] = locator_url
                candidate_url = locator_url
            if self.fetch_details:
                click_succeeded = False
                try:
                    locator.scroll_into_view_if_needed(timeout=3000)
                    locator.click(timeout=5000)
                    page.wait_for_timeout(2000)
                    click_succeeded = True
                except self._timeout_error:
                    try:
                        locator.evaluate("(el) => el.click()")
                        page.wait_for_timeout(2000)
                        click_succeeded = True
                        LOG.info(
                            "linkedin_card_click_fallback_used url=%s card_index=%s title=%s",
                            search_url,
                            card_index,
                            title,
                        )
                    except Exception:
                        LOG.warning("linkedin_card_click_timeout url=%s card_index=%s title=%s", search_url, card_index, title)
                if click_succeeded:
                    locator_url = self._extract_card_job_url(locator)
                    job_url = locator_url or candidate_url or _canonical_linkedin_job_url(page.url)
                    if not job_url:
                        selected_links = page.locator("a[href*='/jobs/view/']").evaluate_all(
                            """
                            (els) => els.map((el) => ({ text: (el.innerText || '').trim(), href: el.href || '' }))
                            """
                        )
                        if selected_links:
                            job_url = _canonical_linkedin_job_url(str(selected_links[0].get("href") or ""))
                    if job_url:
                        card["url"] = job_url

                    # Check right-hand details pane on page first before opening a new tab
                    pane_text = ""
                    try:
                        expanded = int(page.evaluate(EXPAND_MORE_SCRIPT) or 0)
                        if expanded:
                            page.wait_for_timeout(300)
                        pane_text = str(page.evaluate(DETAIL_TEXT_SCRIPT) or "").strip()
                    except Exception:
                        pane_text = ""

                    if len(pane_text) >= _DETAIL_MIN_LENGTH:
                        detail_text = pane_text
                        external_apply_url = _extract_external_apply_url_from_page(page)
                        pane_status = page.evaluate(SEARCH_PANE_STATUS_SCRIPT) or {}
                        if bool(pane_status.get("is_closed")):
                            LOG.info("linkedin_job_skipped_closed url=%s", job_url)
                            continue
                        if bool(pane_status.get("is_reposted")):
                            LOG.info("linkedin_job_skipped_reposted url=%s", job_url)
                            continue
                    elif job_url:
                        detail_text, external_apply_url, is_closed, is_reposted = self._fetch_detail_text_from_job_url(page.context, job_url)
                        if is_closed:
                            LOG.info("linkedin_job_skipped_closed url=%s", job_url)
                            continue
                        if is_reposted:
                            LOG.info("linkedin_job_skipped_reposted url=%s", job_url)
                            continue
            parsed = _build_row(
                card=card,
                detail_text=detail_text,
                search_url=search_url,
                detail_fetch_attempted=self.fetch_details,
                external_apply_url=external_apply_url,
            )
            if parsed is not None:
                rows.append(parsed)
                LOG.info(
                    "linkedin_card_fetch_finished url=%s card_index=%s max_cards=%s title=%s quality=%s resolved_url=%s",
                    search_url,
                    card_index,
                    max_cards,
                    title,
                    str(parsed.get("source_metadata", {}).get("detail_quality_status") or ""),
                    str(parsed.get("url") or ""),
                )
        return rows

    def _extract_card_job_url(self, locator) -> str:
        try:
            href = locator.locator("a[href*='/jobs/view/']").first.get_attribute("href", timeout=2000)
        except Exception:
            return ""
        return _canonical_linkedin_job_url(str(href or "").strip())

    def _load_search_candidates(self, page, search_url: str) -> list[dict]:
        wait_schedule_ms = (1000, 2500, 5000)
        candidates: list[dict] = []
        for attempt, wait_ms in enumerate(wait_schedule_ms, start=1):
            page.wait_for_timeout(wait_ms)
            raw_candidates = page.evaluate(JOB_CANDIDATES_SCRIPT) or []
            candidates = [item for item in raw_candidates if isinstance(item, dict) and str(item.get("card_text") or "").strip()]
            if candidates:
                if attempt > 1:
                    LOG.info(
                        "linkedin_search_candidates_retried url=%s attempt=%s candidate_count=%s",
                        search_url,
                        attempt,
                        len(candidates),
                    )
                return candidates
        LOG.warning("linkedin_search_candidates_empty url=%s", search_url)
        return candidates

    def _fetch_job_page(self, page, job_url: str) -> dict | None:
        self._goto_linkedin_page(page, job_url)
        if _page_requires_login(page.url):
            raise RuntimeError("LinkedIn session not authenticated. Run `python -m job_hunter.linkedin_login` first.")
        if "/jobs/view/" not in page.url.lower():
            LOG.info("linkedin_job_skipped_redirected url=%s dest_url=%s", job_url, page.url)
            return None
        try:
            page.wait_for_selector(
                "#job-details, .jobs-description, .jobs-description__content, [data-view-name='job-details'], .job-details-jobs-unified-top-card, .jobs-unified-top-card, .topcard",
                timeout=5000,
            )
        except Exception:
            pass
        try:
            page.evaluate("() => window.scrollTo(0, 300)")
            page.wait_for_timeout(300)
        except Exception:
            pass
        expanded = int(page.evaluate(EXPAND_MORE_SCRIPT) or 0)
        if expanded:
            page.wait_for_timeout(500)
        page_text = str(page.locator("body").inner_text() or "")
        if _is_linkedin_closed(page_text.splitlines()):
            LOG.info("linkedin_job_skipped_closed url=%s", job_url)
            return None
        header_lines = [l.strip() for l in page_text.splitlines()[:60] if l.strip()]
        header_blob = " \n ".join(header_lines)
        is_reposted = _is_reposted_text(header_blob)
        if not is_reposted:
            try:
                if page.locator("strong:has-text('reposted'), span:has-text('reposted'), strong:has-text('re-posted'), span:has-text('re-posted')").count() > 0:
                    is_reposted = True
            except Exception:
                pass
        if is_reposted:
            LOG.info("linkedin_job_skipped_reposted url=%s", job_url)
            return None
        detail_text = str(page.evaluate(DETAIL_TEXT_SCRIPT) or "")
        if not detail_text.strip():
            detail_text = page_text
        detail = _parse_detail_text(detail_text)
        if bool(detail.get("is_reposted")):
            LOG.info("linkedin_job_skipped_reposted url=%s", job_url)
            return None
        if not detail.get("title") or not detail.get("company"):
            return None
        card = {
            "title": str(detail.get("title") or ""),
            "company": str(detail.get("company") or ""),
            "location": str(detail.get("location") or ""),
            "posted_at": str(detail.get("posted_at") or ""),
            "url": _canonical_linkedin_job_url(job_url),
            "card_text": "",
        }
        external_apply_url = _extract_external_apply_url_from_page(page)
        return _build_row(
            card=card,
            detail_text=detail_text,
            search_url=job_url,
            detail_fetch_attempted=True,
            external_apply_url=external_apply_url,
        )

    def _fetch_detail_text_from_job_url(self, context, job_url: str) -> tuple[str, str, bool, bool]:
        detail_page = context.new_page()
        detail_page.set_default_timeout(self.page_timeout_seconds * 1000)
        detail_page.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
        clean_ctx = None
        try:
            self._goto_linkedin_page(detail_page, job_url)
            if "/authwall" in detail_page.url.lower():
                LOG.info("linkedin_job_hit_authwall_retrying_clean context_url=%s", job_url)
                # Try fetching via a temporary clean context (guest view) without the session cookies
                try:
                    browser = context.browser
                    if browser:
                        clean_ctx = browser.new_context()
                        clean_page = clean_ctx.new_page()
                        clean_page.set_default_timeout(self.page_timeout_seconds * 1000)
                        clean_page.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
                        self._goto_linkedin_page(clean_page, job_url)
                        if "/jobs/view/" in clean_page.url.lower() and "/authwall" not in clean_page.url.lower():
                            detail_page.close()
                            detail_page = clean_page
                            context = clean_ctx
                        else:
                            clean_ctx.close()
                            clean_ctx = None
                except Exception:
                    if clean_ctx:
                        try:
                            clean_ctx.close()
                        except Exception:
                            pass
                        clean_ctx = None
            if _page_requires_login(detail_page.url):
                return "", "", False, False
            if "/jobs/view/" not in detail_page.url.lower():
                LOG.info(
                    "linkedin_job_redirected_away job_url=%s dest_url=%s",
                    job_url,
                    detail_page.url,
                )
                return "", "", True, False
            try:
                detail_page.wait_for_selector(
                    "#job-details, .jobs-description, .jobs-description__content, [data-view-name='job-details'], .job-details-jobs-unified-top-card, .jobs-unified-top-card, .topcard",
                    timeout=5000,
                )
            except Exception:
                pass
            try:
                detail_page.evaluate("() => window.scrollTo(0, 300)")
                detail_page.wait_for_timeout(300)
            except Exception:
                pass
            expanded = int(detail_page.evaluate(EXPAND_MORE_SCRIPT) or 0)
            if expanded:
                detail_page.wait_for_timeout(500)

            if "/jobs/view/" not in detail_page.url.lower():
                LOG.warning(
                    "linkedin_job_navigated_away_after_expand job_url=%s dest_url=%s",
                    job_url,
                    detail_page.url,
                )
                return "", "", False, False

            # Wait until body has rendered real content beyond the top navigation chrome
            page_text = ""
            for _ in range(5):
                page_text = str(detail_page.locator("body").inner_text() or "").strip()
                if len(page_text) > 200:
                    break
                detail_page.wait_for_timeout(1000)

            if _is_linkedin_closed(page_text.splitlines()):
                return "", "", True, False

            # Check for repost on the full detail page header
            header_lines = [l.strip() for l in page_text.splitlines()[:60] if l.strip()]
            header_blob = " \n ".join(header_lines)
            is_reposted = _is_reposted_text(header_blob)
            if not is_reposted:
                try:
                    if detail_page.locator("strong:has-text('reposted'), span:has-text('reposted'), strong:has-text('re-posted'), span:has-text('re-posted')").count() > 0:
                        is_reposted = True
                except Exception:
                    pass
            if is_reposted:
                return "", "", False, True

            detail_text = str(detail_page.evaluate(DETAIL_TEXT_SCRIPT) or "")
            # If description is too short, try scrolling down and expanding again in case React hydrated late
            if len(detail_text.strip()) < _DETAIL_MIN_LENGTH:
                for _wait_ms in (1500, 2500):
                    detail_page.wait_for_timeout(_wait_ms)
                    try:
                        detail_page.evaluate("() => window.scrollTo(0, 600)")
                        detail_page.evaluate(EXPAND_MORE_SCRIPT)
                    except Exception:
                        pass
                    retried = str(detail_page.evaluate(DETAIL_TEXT_SCRIPT) or "")
                    if len(retried.strip()) > len(detail_text.strip()):
                        detail_text = retried
                    if len(detail_text.strip()) >= _DETAIL_MIN_LENGTH:
                        break

            if not detail_text.strip():
                detail_text = page_text
            external_apply_url = _extract_external_apply_url_from_page(detail_page)
            # If description is still thin and the apply button leads to a known ATS,
            # open that ATS page directly and extract its description.
            if len(detail_text.strip()) < _DETAIL_MIN_LENGTH and _is_external_ats_url(external_apply_url):
                ats_text = self._fetch_ats_description(context, external_apply_url)
                if len(ats_text.strip()) > len(detail_text.strip()):
                    LOG.info(
                        "linkedin_ats_fallback_used job_url=%s ats_url=%s ats_len=%s",
                        job_url,
                        external_apply_url,
                        len(ats_text),
                    )
                    detail_text = ats_text
            return detail_text, external_apply_url, False, False
        except self._timeout_error:
            LOG.warning("linkedin_direct_detail_timeout url=%s", job_url)
            return "", "", False, False
        except Exception as exc:
            LOG.warning("linkedin_direct_detail_failed url=%s error=%s", job_url, exc)
            return "", "", False, False
        finally:
            try:
                detail_page.close()
            except Exception:
                pass
            if clean_ctx:
                try:
                    clean_ctx.close()
                except Exception:
                    pass

    def _fetch_ats_description(self, context, ats_url: str) -> str:
        """Open the external ATS URL in a new page and return its description text."""
        ats_page = context.new_page()
        ats_page.set_default_timeout(self.page_timeout_seconds * 1000)
        ats_page.set_default_navigation_timeout(self.page_timeout_seconds * 1000)
        try:
            ats_page.goto(ats_url, wait_until="domcontentloaded")
            ats_page.wait_for_timeout(3000)
            text = str(ats_page.evaluate(ATS_DESCRIPTION_SCRIPT) or "")
            return text.strip()
        except Exception as exc:
            LOG.warning("linkedin_ats_fetch_failed url=%s error=%s", ats_url, exc)
            return ""
        finally:
            try:
                ats_page.close()
            except Exception:
                pass

    def _goto_linkedin_page(self, page, url: str, *, post_wait_ms: int = 2500) -> None:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(post_wait_ms)



def _dedupe_rows(rows: list[dict]) -> list[dict]:
    seen: set[str] = set()
    deduped: list[dict] = []
    for row in rows:
        key = str(row.get("external_id") or row.get("url") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _partition_linkedin_urls(urls: list[str]) -> tuple[list[str], list[str]]:
    search_urls: list[str] = []
    job_urls: list[str] = []
    for value in urls:
        parsed = urlparse(value)
        if "/jobs/view/" in parsed.path:
            job_urls.append(value)
        else:
            search_urls.append(value)
    return search_urls, job_urls


def _normalize_search_url(search_url: str) -> str:
    parsed = urlparse(search_url)
    query_pairs = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != "sortBy"]
    query_pairs.append(("sortBy", "DD"))
    normalized_query = urlencode(query_pairs, doseq=True)
    return urlunparse(parsed._replace(query=normalized_query))


def _canonical_linkedin_job_url(url: str) -> str:
    value = url.strip()
    if not value:
        return value
    parsed = urlparse(value)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    current_job_id = str(query.get("currentJobId") or "").strip()
    if current_job_id.isdigit():
        return urlunparse(parsed._replace(path=f"/jobs/view/{current_job_id}", query="", fragment=""))
    match = JOB_URL_RE.search(parsed.path)
    if not match:
        return ""
    return urlunparse(parsed._replace(path=f"/jobs/view/{match.group(1)}", query="", fragment=""))


def _page_requires_login(url: str) -> bool:
    lowered = url.lower()
    return "linkedin.com/login" in lowered or "/checkpoint/" in lowered or "/signup/" in lowered or "/authwall" in lowered


def _parse_card_text(card_text: str, *, fallback_url: str) -> dict[str, str]:
    lines = [line.strip() for line in card_text.splitlines() if line.strip()]
    lines = _strip_leading_noise(lines)
    title = ""
    company = ""
    location = ""
    posted_at = ""
    age_line = ""
    if len(lines) >= 2:
        first = _strip_verified_marker(lines[0])
        second = _strip_verified_marker(lines[1])
        if _normalize_title_token(first) and _normalize_title_token(first) == _normalize_title_token(second):
            title = second
            lines = lines[2:]
    if len(lines) >= 2 and _looks_like_role_title(lines[1]) and not _looks_like_role_title(lines[0]):
        company = _clean_company(lines[0])
        title = lines[1]
        lines = lines[2:]
    elif len(lines) >= 2 and _looks_like_role_title(lines[0]) and not _looks_like_role_title(lines[1]):
        title = lines[0]
        cleaned_c = _clean_company(lines[1])
        if cleaned_c:
            company = cleaned_c
            if len(lines) >= 3 and _looks_like_location(lines[2]):
                location = _clean_location(lines[2])
                lines = lines[3:]
            else:
                lines = lines[2:]
    badge_phrases = (
        "alumni", "connections work", "early applicant", "work here", "works here",
        "trabaja aquí", "trabajan aquí", "antiguos alumnos", "adelántate a solicitar",
        "promoted by hirer", "responses managed", "see how you compare", "ve cómo encajas",
    )
    for line in lines:
        lowered = line.lower()
        if lowered in GENERIC_NOISE_LINES or _starts_with_noise_prefix(lowered) or (any(p in lowered for p in badge_phrases) and not _looks_like_age_line(line)):
            continue
        cleaned_line = _strip_verified_marker(line)
        if not title and _looks_like_role_title(cleaned_line) and not _looks_like_age_line(cleaned_line):
            title = cleaned_line
            continue
        normalized = _normalize_title_token(cleaned_line)
        if title and normalized == _normalize_title_token(title):
            continue
        if not title and not _looks_like_age_line(cleaned_line) and not _looks_like_location(cleaned_line):
            title = cleaned_line
            continue
        if not company and not _looks_like_age_line(cleaned_line) and not _looks_like_location(cleaned_line):
            cleaned_c = _clean_company(cleaned_line)
            if cleaned_c:
                company = cleaned_c
                continue
        if not location and _looks_like_location(cleaned_line):
            location = _clean_location(cleaned_line)
            continue
        if not age_line and _looks_like_age_line(line):
            age_line = line

    if age_line:
        posted_at = _relative_age_to_iso(age_line) or ""
    return {
        "title": title,
        "company": company,
        "location": location,
        "posted_at": posted_at,
        "url": _canonical_linkedin_job_url(fallback_url),
        "card_text": card_text.strip(),
        "age_line": age_line,
        # LinkedIn occasionally renders repost metadata in a card format that
        # is not parsable as a relative age, so retain the raw-card fallback.
        "is_reposted": _is_reposted_text(card_text),
    }


def _parse_detail_text(detail_text: str) -> dict[str, str]:
    normalized_text = _normalize_detail_text(detail_text)
    lines = [line.strip() for line in normalized_text.splitlines() if line.strip()]
    lines = _strip_leading_noise(lines)
    if not lines:
        return {}

    title = ""
    company = ""
    location = ""
    posted_at = ""
    posted_line = ""

    header_lines = lines[:40]
    header_age_lines: list[str] = []
    for line in header_lines:
        if line.lower() in START_DESCRIPTION_MARKERS:
            break
        header_age_lines.append(line)
    header_preview = [_clean_location(line) for line in header_lines[:4]]
    if len(header_preview) >= 3 and _looks_like_role_title(header_preview[1]) and not _looks_like_role_title(header_preview[0]) and _is_valid_company(header_preview[0]):
        company = header_preview[0]
        title = header_preview[1]
        location = header_preview[2] if _looks_like_location(header_preview[2]) else location
        header_lines = header_lines[3:]
    if len(header_lines) >= 2 and _looks_like_role_title(header_lines[1]) and not _looks_like_role_title(header_lines[0]) and _is_valid_company(header_lines[0]):
        company = header_lines[0]
        title = header_lines[1]
        header_lines = header_lines[2:]

    for line in header_lines:
        lowered = line.lower()
        if lowered in START_DESCRIPTION_MARKERS:
            break
        if not title and lowered not in GENERIC_NOISE_LINES and lowered not in START_DESCRIPTION_MARKERS and not _looks_like_age_line(line) and not _looks_like_location(line) and not _is_header_chrome_line(lowered):
            title = line
            continue
        if title and not company and lowered not in GENERIC_NOISE_LINES and line != title and not _looks_like_age_line(line) and not _looks_like_location(line) and not _is_header_chrome_line(lowered):
            company = line
            continue
        cleaned_line = _clean_location(line)
        if not location and _looks_like_location(cleaned_line):
            location = cleaned_line
        if not posted_line and _looks_like_age_line(line):
            posted_line = line

    if not posted_line:
        posted_line = _find_best_posted_line(header_age_lines)
    if posted_line:
        posted_at = _relative_age_to_iso(posted_line) or ""

    description = _extract_description(lines, title=title, company=company, location=location)
    accepting_applications = not _is_linkedin_closed(lines)
    return {
        "title": title,
        "company": company,
        "location": location,
        "posted_at": posted_at,
        "description": description,
        "accepting_applications": accepting_applications,
        "posted_line": posted_line,
        "is_reposted": _is_reposted_text(normalized_text),
    }


def _find_best_posted_line(lines: list[str]) -> str:
    reposted_match = next((line for line in lines if _looks_like_age_line(line) and _is_reposted_age_line(line)), "")
    if reposted_match:
        return reposted_match
    return next((line for line in lines if _looks_like_age_line(line)), "")


def _extract_description(
    lines: list[str],
    *,
    title: str = "",
    company: str = "",
    location: str = "",
) -> str:
    start_idx = -1
    for index, line in enumerate(lines):
        lowered = line.lower()
        if lowered in START_DESCRIPTION_MARKERS:
            start_idx = index + 1
            break

    title_norm = _normalize_title_token(title)
    comp_norm = _normalize_title_token(company)
    loc_norm = _normalize_title_token(location)

    kept: list[str] = []
    source_lines = lines[start_idx:] if start_idx != -1 else lines
    for line in source_lines:
        lowered = line.lower()
        if start_idx == -1:
            line_norm = _normalize_title_token(line)
            if line_norm and (line_norm == title_norm or line_norm == comp_norm or (loc_norm and line_norm == loc_norm)):
                continue
            if _is_header_chrome_line(lowered):
                continue
        if lowered in GENERIC_NOISE_LINES or _is_header_chrome_line(lowered):
            continue
        if lowered in STOP_MARKERS:
            break
        kept.append(line)
    return "\n".join(kept).strip()


def _is_header_chrome_line(lowered: str) -> bool:
    if not lowered:
        return True
    if lowered in GENERIC_NOISE_LINES or _starts_with_noise_prefix(lowered):
        return True
    if _looks_like_age_line(lowered) or _looks_like_location(lowered) or _looks_like_compensation_line(lowered):
        return True
    if re.search(r"^(?:•\s*)?[123](?:st|nd|rd)\+?$", lowered) or re.search(r"\b[123](?:st|nd|rd)\s*degree\b", lowered):
        return True
    if any(phrase in lowered for phrase in (
        "antiguos alumnos",
        "alumnos trabajan",
        "alumni work",
        "alumni works",
        "school alumni",
        "company alumni",
        "connections work",
        "work here",
        "works here",
        "adelántate a solicitar",
        "early applicant",
        "solicitar el empleo",
        "publicado hace",
        "compartido hace",
        "reposted",
        "evaluando solicitudes",
        "actively reviewing",
        "actively hiring",
        "contactos trabajan",
        "see how you compare",
        "ve cómo encajas",
        "promoted by hirer",
        "responses managed",
    )):
        return True
    return False


def _normalize_detail_text(value: str) -> str:
    text = value
    for marker in DETAIL_SPLIT_MARKERS:
        text = text.replace(marker, f"\n{marker}\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _build_row(
    *,
    card: dict[str, str],
    detail_text: str,
    search_url: str,
    detail_fetch_attempted: bool,
    external_apply_url: str = "",
) -> dict | None:
    detail = _parse_detail_text(detail_text)
    if bool(detail.get("is_reposted")) or bool(card.get("is_reposted")):
        return None
    detail_title = str(detail.get("title") or "").strip()
    detail_company = _clean_company(str(detail.get("company") or "").strip())
    card_title = str(card.get("title") or "").strip()
    card_company = _clean_company(str(card.get("company") or "").strip())
    use_detail_title = _is_valid_title(detail_title)
    if use_detail_title and not _looks_like_role_title(detail_title) and _looks_like_role_title(card_title):
        use_detail_title = False
    title = detail_title if use_detail_title else card_title

    use_detail_company = _is_valid_company(detail_company)
    if use_detail_company and _normalize_title_token(detail_company) == _normalize_title_token(title) and _normalize_title_token(card_company) != _normalize_title_token(title):
        use_detail_company = False
    if not use_detail_company and _is_valid_company(card_company):
        company = card_company
    elif use_detail_company and _is_valid_company(card_company) and (detail_company.lower() in GENERIC_NOISE_LINES or not detail_company):
        company = card_company
    else:
        company = detail_company if use_detail_company else card_company
    company = _clean_company(company)

    detail_location = str(detail.get("location") or "").strip()
    location = detail_location if _is_valid_location(detail_location) else str(card.get("location") or "").strip()
    posted_at = str(detail.get("posted_at") or card.get("posted_at") or "").strip()
    raw_desc = str(detail.get("description") or "").strip()
    is_card_fallback = not raw_desc
    description = raw_desc or str(card.get("card_text") or "").strip()
    job_url = _canonical_linkedin_job_url(str(card.get("url") or "").strip())

    if not title or not company or not job_url:
        return None

    job_id = _linkedin_job_id(job_url)
    external_id = job_id or f"{company}|{title}|{location}|{posted_at or ''}"
    if not detail_text.strip():
        detail_status = "card_only"
    elif not is_card_fallback and len(description) >= _DETAIL_MIN_LENGTH:
        detail_status = "detail_complete"
    else:
        detail_status = "detail_partial"
    source_metadata = {
        "detail_fetch_attempted": detail_fetch_attempted,
        "detail_quality_status": detail_status,
        "resolved_job_url": job_url,
        "accepting_applications": bool(detail.get("accepting_applications", True)),
    }
    if external_apply_url:
        source_metadata["external_apply_url"] = external_apply_url
    return {
        "source": "linkedin",
        "source_detail": search_url,
        "source_metadata": source_metadata,
        "external_id": external_id,
        "url": job_url,
        "title": title,
        "company": company,
        "location": location,
        "posted_at": posted_at,
        "description": description,
        "compensation_type": _classify_compensation(card_text=str(card.get("card_text") or ""), detail_text=detail_text),
        "skills": [],
    }


def _extract_external_apply_url_from_page(page) -> str:
    try:
        href = str(page.evaluate(EXTERNAL_APPLY_URL_SCRIPT) or "").strip()
    except Exception:
        href = ""
    if not href:
        return ""
    return _normalize_external_apply_url(href)


def _normalize_external_apply_url(url: str) -> str:
    value = url.strip()
    if not value:
        return ""
    parsed = urlparse(value)
    if "linkedin.com" in parsed.netloc and parsed.path.startswith("/safety/go"):
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        wrapped = str(query.get("url") or "").strip()
        if wrapped:
            value = wrapped
            parsed = urlparse(value)
    if "linkedin.com" in parsed.netloc:
        return ""
    return value


def _linkedin_job_id(url: str) -> str:
    match = JOB_URL_RE.search(urlparse(url).path)
    if not match:
        return ""
    return match.group(1)


def _is_external_ats_url(url: str) -> bool:
    """Return True if *url* is a known external ATS domain that can be scraped directly."""
    if not url:
        return False
    try:
        netloc = urlparse(url).netloc.lower()
    except Exception:
        return False
    return any(domain in netloc for domain in EXTERNAL_ATS_DOMAINS)


def _classify_compensation(*, card_text: str, detail_text: str) -> str:
    blob = f"{card_text}\n{detail_text}".lower()
    if "unpaid" in blob:
        return "unpaid"
    if re.search(r"\$\s*\d", blob) or re.search(r"\b\d+\s*-\s*\d+\s*/\s*(hr|hour|year)\b", blob):
        return "paid"
    if re.search(r"\b(pay|paid|salary|stipend|compensation|hourly)\b", blob):
        return "paid"
    return "unknown"


def _is_card_older_than_lookback(card: dict[str, str], max_posting_age_days: int) -> bool:
    posted_at = str(card.get("posted_at") or "")
    if not posted_at:
        return False
    try:
        posted_date = datetime.fromisoformat(posted_at).date()
    except ValueError:
        return False
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_posting_age_days)).date()
    return posted_date < cutoff


def _looks_like_location(value: str) -> bool:
    value = _clean_location(value)
    if len(value) > 120:
        return False
    if re.search(r",\s*(?:inc|llc|corp|corporation|ltd|limited|gmbh|co|sa|srl|pty|plc)\.?$", value, re.IGNORECASE):
        return False
    if LOCATION_HINT_RE.search(value):
        words = value.split()
        if len(words) > 1 and "," not in value and not any(mod in value.lower() for mod in ("remote", "remoto", "hybrid", "híbrido", "on-site", "onsite", "presencial", "united states", "estados unidos")):
            return False
        return True
    return "," in value and len(value.split()) <= 8


def _looks_like_age_line(value: str) -> bool:
    return RELATIVE_AGE_RE.search(value) is not None


def _is_reposted_age_line(value: str) -> bool:
    return _is_reposted_text(value)


def _is_reposted_text(value: str) -> bool:
    lowered = value.lower()
    return bool(
        re.search(
            r"\b(?:re[- ]?posted|compartido|se\s+volvi[oó]\s+a\s+publicar|vuelto\s+a\s+publicar)\b",
            lowered,
        )
    )


def _relative_age_to_iso(value: str) -> str | None:
    match = RELATIVE_AGE_RE.search(value)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    delta: timedelta
    if unit.startswith(("hour", "hr", "hora")):
        delta = timedelta(hours=amount)
    elif unit.startswith(("day", "d", "día", "dia")):
        delta = timedelta(days=amount)
    elif unit.startswith(("week", "wk", "w", "semana")):
        delta = timedelta(weeks=amount)
    else:
        delta = timedelta(days=30 * amount)
    return (datetime.now(timezone.utc) - delta).isoformat()


def _normalize_title_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _strip_leading_noise(lines: list[str]) -> list[str]:
    start = 0
    while start < len(lines):
        lowered = lines[start].lower()
        if lowered.isdigit() or _is_notification_badge(lowered):
            start += 1
            continue
        if lowered in GENERIC_NOISE_LINES or any(_matches_noise_prefix(lowered, prefix) for prefix in LEADING_NOISE_PREFIXES):
            start += 1
            continue
        break
    return lines[start:]


def _matches_noise_prefix(value: str, prefix: str) -> bool:
    if value == prefix:
        return True
    return value.startswith(f"{prefix} ")


def _is_notification_badge(value: str) -> bool:
    return bool(re.fullmatch(r"\d+\s+(?:notifications|notificaciones)", value.strip()))


def _starts_with_noise_prefix(value: str) -> bool:
    return _is_notification_badge(value) or any(_matches_noise_prefix(value, prefix) for prefix in LEADING_NOISE_PREFIXES)


def _looks_like_role_title(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in ("empleo verificado", "verified job")):
        return True
    return any(
        token in lowered
        for token in (
            "intern",
            "engineer",
            "scientist",
            "analyst",
            "developer",
            "researcher",
            "co-op",
            "machine learning",
            "ai/ml",
            " ai ",
            "data ",
        )
    )


def _clean_location(value: str) -> str:
    primary = value.split("·", 1)[0].strip()
    return primary


def _clean_company(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value).strip()
    if "•" in cleaned:
        prefix = cleaned.split("•")[0].strip()
        if prefix and not re.search(r"^[123](?:st|nd|rd)\+?$", prefix.lower()):
            cleaned = prefix
        else:
            return ""
    while cleaned and _starts_with_noise_prefix(cleaned.lower()):
        parts = cleaned.split(" ", 4)
        if len(parts) <= 1:
            return ""
        for prefix in LEADING_NOISE_PREFIXES:
            lowered = cleaned.lower()
            if _matches_noise_prefix(lowered, prefix):
                cleaned = cleaned[len(prefix) :].lstrip(" :-|")
                break
        else:
            break
    if re.search(r"[A-Za-z]", cleaned):
        cleaned = re.sub(r"(?<=\D)\s+\d+$", "", cleaned).strip()
    lowered = cleaned.lower()
    if lowered in GENERIC_NOISE_LINES or _starts_with_noise_prefix(lowered):
        return ""
    if re.search(r"^(?:•\s*)?[123](?:st|nd|rd)\+?$", lowered):
        return ""
    if any(phrase in lowered for phrase in ("work here", "works here", "early applicant", "alumni")):
        return ""
    if _is_header_chrome_line(lowered):
        return ""
    return cleaned


def _strip_verified_marker(value: str) -> str:
    return re.sub(r"\s*\((verified job|empleo verificado)\)\s*", " ", value, flags=re.IGNORECASE).strip()


def _is_linkedin_closed(lines: list[str]) -> bool:
    for line in lines:
        lowered = line.strip().lower()
        if any(pattern in lowered for pattern in LINKEDIN_CLOSED_PATTERNS):
            return True
    return False


def _is_valid_title(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return False
    if any(lowered.startswith(prefix) for prefix in INVALID_HEADER_PREFIXES):
        return False
    if "saveapply" in lowered or "guardarsolicitar" in lowered:
        return False
    if "show match details" in lowered or "tailor my resume" in lowered or "create cover letter" in lowered:
        return False
    if "•" in value:
        return False
    if lowered.isdigit():
        return False
    return True


def _is_valid_company(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return False
    if "•" in value:
        return False
    if re.search(r"^(?:•\s*)?[123](?:st|nd|rd)\+?$", lowered):
        return False
    if lowered in GENERIC_NOISE_LINES or lowered in START_DESCRIPTION_MARKERS:
        return False
    if any(lowered.startswith(prefix) for prefix in INVALID_HEADER_PREFIXES):
        return False
    if _starts_with_noise_prefix(lowered):
        return False
    if _looks_like_compensation_line(value):
        return False
    if lowered.isdigit():
        return False
    return True


def _is_valid_location(value: str) -> bool:
    stripped = value.strip()
    if not stripped:
        return False
    if "•" in stripped:
        return False
    if _looks_like_role_title(stripped):
        return False
    if stripped.lower().startswith(("save", "guardar", "apply", "solicitar")):
        return False
    return _looks_like_location(stripped)


def _looks_like_compensation_line(value: str) -> bool:
    lowered = value.lower()
    if re.search(r"[$€£]\s*\d", value):
        return True
    if re.search(r"\b\d[\d,.]*\s*(usd|eur|gbp)\b", lowered):
        return True
    return "/yr" in lowered or "/hr" in lowered or "/hour" in lowered
