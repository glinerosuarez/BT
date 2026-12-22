from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from job_hunter.config import Settings
from job_hunter.keywords import (
    AMBIGUOUS_WORK_AUTH_PATTERNS,
    BACKEND_ADJACENT_DESCRIPTION_PATTERNS,
    BACKEND_ADJACENT_TITLE_PATTERNS,
    DATA_ROLE_TITLE_PATTERNS,
    FULL_TIME_BACKEND_ADJACENT_TITLE_PATTERNS,
    HIGH_SIGNAL_ML_DATA_KEYWORDS,
    INTERNSHIP_DESCRIPTION_PATTERNS,
    INTERNSHIP_TITLE_PATTERNS,
    MANAGEMENT_TITLE_PATTERNS,
    ML_DATA_KEYWORDS,
    NEGATIVE_WORK_AUTH_PATTERNS,
    NON_DATA_ROLE_TITLE_PATTERNS,
    NON_US_LOCATION_PATTERN,
    POSITIVE_SPONSORSHIP_PATTERNS,
    US_LOCATION_HINTS,
    US_LOCATION_PATTERN,
    US_MAJOR_CITIES_PATTERN,
)
from job_hunter.models import JobRecord, PipelineOutcome, SourceRunStats
from job_hunter.notify import TelegramNotifier
from job_hunter.stage2 import ShadowProfileScorer, combine_stage2_labels
from job_hunter.sources import (
    AdzunaSource,
    AppleJobsSource,
    AshbySource,
    ArbeitnowSource,
    BuiltInSource,
    GithubRepoSource,
    HandshakeSource,
    HiringCafeSource,
    InterstrideSource,
    JackAndJillSource,
    RippleMatchSource,
    GreenhouseSource,
    LeverSource,
    VcBoardsSource,
    WaymoSource,
    WellfoundSource,
    WorkAtAStartupSource,
    LinkedInSource,
    RemotiveSource,
    RssSource,
    SourceConnector,
    TheMuseSource,
    USAJobsSource,
)
from job_hunter.storage import JobStore

LOG = logging.getLogger(__name__)
WORD_BOUNDARY_PATTERN = r"(?<![a-z0-9])%s(?![a-z0-9])"
ML_KEYWORD_PATTERNS = {
    keyword: re.compile(WORD_BOUNDARY_PATTERN % re.escape(keyword))
    for keyword in ML_DATA_KEYWORDS
}
HIGH_SIGNAL_KEYWORD_PATTERNS = {
    keyword: re.compile(WORD_BOUNDARY_PATTERN % re.escape(keyword))
    for keyword in HIGH_SIGNAL_ML_DATA_KEYWORDS
}
INTERNSHIP_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in INTERNSHIP_TITLE_PATTERNS.items()
}
DEFAULT_DATA_ROLE_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in DATA_ROLE_TITLE_PATTERNS.items()
}
DEFAULT_BACKEND_ADJACENT_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in BACKEND_ADJACENT_TITLE_PATTERNS.items()
}
DEFAULT_FULL_TIME_BACKEND_ADJACENT_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in FULL_TIME_BACKEND_ADJACENT_TITLE_PATTERNS.items()
}
DEFAULT_MANAGEMENT_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in MANAGEMENT_TITLE_PATTERNS.items()
}
DEFAULT_NON_DATA_ROLE_TITLE_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in NON_DATA_ROLE_TITLE_PATTERNS.items()
}
BACKEND_ADJACENT_DESCRIPTION_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in BACKEND_ADJACENT_DESCRIPTION_PATTERNS.items()
}
BACKEND_ADJACENT_TITLE_BOOST_REGEX = re.compile(
    r"\b(full[- ]stack|backend|platform)\b",
    flags=re.IGNORECASE,
)
INTERNSHIP_DESCRIPTION_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in INTERNSHIP_DESCRIPTION_PATTERNS.items()
}
NEGATIVE_WORK_AUTH_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in NEGATIVE_WORK_AUTH_PATTERNS.items()
}
AMBIGUOUS_WORK_AUTH_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in AMBIGUOUS_WORK_AUTH_PATTERNS.items()
}
POSITIVE_SPONSORSHIP_REGEXES = {
    name: re.compile(pattern, flags=re.IGNORECASE)
    for name, pattern in POSITIVE_SPONSORSHIP_PATTERNS.items()
}
US_CITY_STATE_RE = re.compile(
    r"\b[a-z][a-z .'-]+,\s*(?:al|ak|az|ar|ca|co|ct|de|dc|fl|ga|hi|ia|id|il|in|ks|ky|la|ma|md|me|mi|mn|mo|ms|mt|nc|nd|ne|nh|nj|nm|nv|ny|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|va|vt|wa|wi|wv|wy)(?:\s*,|\s+\d{5}|\s*\([^\)]*\)|\s*[-–—]|\s*$)",
    flags=re.IGNORECASE,
)
US_LOCATION_RE = re.compile(US_LOCATION_PATTERN, flags=re.IGNORECASE)
NON_US_LOCATION_RE = re.compile(NON_US_LOCATION_PATTERN, flags=re.IGNORECASE)
US_MAJOR_CITIES_RE = re.compile(US_MAJOR_CITIES_PATTERN, flags=re.IGNORECASE)
NON_US_DOMAIN_RE = re.compile(
    r"\.(?:co\.uk|de|ca|fr|com\.au|in|eu|es|it|ch|nl)(?:/|$)",
    flags=re.IGNORECASE,
)
NON_US_REMOTE_RE = re.compile(
    r"\bremote\s+(?:uk|united kingdom|london|germany|deutschland|canada|australia|france|europe|emea)\b",
    flags=re.IGNORECASE,
)
NEGATED_SPONSORSHIP_REGEXES = {
    "no_sponsorship": re.compile(r"\b(no|not|without)\s+(visa\s+)?sponsorships?\b", flags=re.IGNORECASE),
    "cannot_sponsor": re.compile(r"\b(cannot|can't|unable to)\s+sponsor\b", flags=re.IGNORECASE),
    "do_not_sponsor": re.compile(
        r"\b(?:we\s+)?(?:do not|does not|don't|doesn't)\s+"
        r"(?:(?:currently|at this time)\s+)?(?:offer|provide|sponsor)\s+(?:visa\s+)?(?:sponsorship|visas?)\b",
        flags=re.IGNORECASE,
    ),
    "no_current_future_sponsorship": re.compile(
        r"\bwithout the need for current or future sponsorship\b",
        flags=re.IGNORECASE,
    ),
    "no_current_future_sponsorship_company": re.compile(
        r"\bwithout the need for current or future sponsorship by the company\b",
        flags=re.IGNORECASE,
    ),
    "future_sponsorship_not_available": re.compile(
        r"\b(no|not|without)\s+(current|future)\s+sponsorship\b",
        flags=re.IGNORECASE,
    ),
    "future_sponsorship_work_auth_unavailable": re.compile(
        r"\bfuture sponsorship for work authorization unavailable\b",
        flags=re.IGNORECASE,
    ),
    "sponsorship_not_available": re.compile(
        r"\b(visa\s+)?sponsorships?\s+(?:is|are)\s+not\s+available\b|"
        r"\b(visa\s+)?sponsorships?\s+unavailable\b",
        flags=re.IGNORECASE,
    ),
    "permanent_us_work_authorization_required": re.compile(
        r"\bauthorized\s+to\s+work\s+permanently\s+in\s+the\s+(?:u\.?s\.?|united states)\b",
        flags=re.IGNORECASE,
    ),
    "employment_sponsorship_opt_cpt_unavailable": re.compile(
        r"\b(?:do\s+not\s+offer|will\s+not\s+provide)\b(?s:.{0,500}?)"
        r"\b(?:employment-based\s+immigration\s+sponsorship|optional\s+practical\s+training|curricular\s+practical\s+training|opt|cpt)\b",
        flags=re.IGNORECASE,
    ),
}
BUILTIN_POLICY_REJECT_REGEXES = {
    "undergraduate_title": re.compile(
        r"\bundergraduate\s+intern(ship)?\b",
        flags=re.IGNORECASE,
    ),
    "undergraduate_only": re.compile(
        r"\b((undergraduate students?|undergraduates?)\s+only|only\s+(open to\s+)?undergraduate students?)\b",
        flags=re.IGNORECASE,
    ),
    "undergraduate_enrollment_required": re.compile(
        r"\b(currently enrolled (as|in) an? undergraduate student|must be currently enrolled in an undergraduate (program|degree))\b",
        flags=re.IGNORECASE,
    ),
    "undergraduate_candidate_requirement": re.compile(
        r"\b(?:we\s+are\s+)?(?:searching|seeking|looking)\s+for\s+(?:a\s+)?(?:motivated\s+)?undergraduate student\b|"
        r"\bundergraduate students?\s+in\s+(?:a\s+)?[\w /-]{0,60}\b(?:major|program|degree)\b",
        flags=re.IGNORECASE,
    ),
    "undergraduate_coursework_required": re.compile(
        r"\b(at least\s+three\s+years\s+of\s+college\s+coursework|three\s+years\s+of\s+college\s+coursework)\b",
        flags=re.IGNORECASE,
    ),
    "graduate_students_not_eligible": re.compile(
        r"\b((graduate students?|master'?s students?|masters students?)\s+(are\s+)?not eligible|not open to\s+(graduate|master'?s|masters)\s+students)\b",
        flags=re.IGNORECASE,
    ),
}
PHD_TITLE_RE = re.compile(r"\b(ph\.?d\.?|doctoral)\b", flags=re.IGNORECASE)
PHD_EXCLUSIVE_REQUIREMENT_RE = re.compile(
    r"\b(?:ph\.?d\.?|doctoral)\b\s+(?:(?:students?|candidates?)\s+)?(?:only|required)\b|"
    r"\b(?:only|must be|must have|requires?|require)\b.{0,50}\b(?:ph\.?d\.?|doctoral)\b|"
    # A single-degree pursuit requirement is PhD-exclusive. This deliberately
    # does not match inclusive lists such as "pursuing a Bachelor's, Master's, or PhD".
    r"\b(?:active\s+)?(?:student|candidate)\s+pursuing\s+(?:a\s+)?(?:ph\.?d\.?|doctoral)\b|"
    r"\bpursuing\s+(?:a\s+)?(?:ph\.?d\.?|doctoral)\s+(?:degree|program)\b",
    flags=re.IGNORECASE,
)


def _derive_handshake_full_time_urls(search_urls: list[str], query_terms: list[str]) -> list[str]:
    base_url = search_urls[0] if search_urls else "https://app.joinhandshake.com/job-search/11120409"
    parsed = urlparse(base_url)
    base_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key not in {"query", "page", "jobType"}
    ]
    base_pairs.append(("jobType", "1"))
    urls: list[str] = []
    for term in query_terms:
        if not term.strip():
            continue
        q = urlencode([*base_pairs, ("query", term.strip()), ("page", "1")], doseq=True)
        urls.append(urlunparse(parsed._replace(query=q)))
    return urls


def _merge_unique_items(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        k = item.strip().lower()
        if not k or k in seen:
            continue
        seen.add(k)
        result.append(item.strip())
    return result


def build_sources(settings: Settings, store: JobStore | None = None) -> list[SourceConnector]:
    sources: list[SourceConnector] = []
    target_type = getattr(settings, "job_target_type", "all").strip().lower()
    greenhouse_boards = settings.greenhouse_boards
    lever_companies = settings.lever_companies
    rss_feeds = settings.rss_feeds
    github_repo_readmes = settings.github_repo_readmes
    ashby_boards = settings.ashby_boards
    handshake_search_urls = settings.handshake_search_urls
    linkedin_search_urls = settings.linkedin_search_urls

    if store is not None:
        greenhouse_boards = _filter_suppressed_items(
            store=store,
            source_name="greenhouse",
            items=greenhouse_boards,
            min_failures=settings.source_failure_quarantine_threshold,
        )
        lever_companies = _filter_suppressed_items(
            store=store,
            source_name="lever",
            items=lever_companies,
            min_failures=settings.source_failure_quarantine_threshold,
        )
        rss_feeds = _filter_suppressed_items(
            store=store,
            source_name="rss",
            items=rss_feeds,
            min_failures=settings.source_failure_quarantine_threshold,
        )

    if settings.use_arbeitnow:
        sources.append(ArbeitnowSource())
    if settings.use_remotive:
        sources.append(RemotiveSource())
    if settings.use_themuse:
        sources.append(TheMuseSource(pages=settings.themuse_pages))
    if settings.use_greenhouse and greenhouse_boards:
        sources.append(GreenhouseSource(board_tokens=greenhouse_boards))
    if settings.use_lever and lever_companies:
        sources.append(LeverSource(companies=lever_companies))
    if settings.use_rss and rss_feeds:
        sources.append(RssSource(feeds=rss_feeds))

    # GitHub Repositories
    if target_type in {"all", "internship"} and settings.use_github_repos and github_repo_readmes:
        sources.append(
            GithubRepoSource(
                readme_urls=github_repo_readmes,
                name="github_repo",
                job_type="internship",
                max_posting_age_days=settings.max_posting_age_days,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
                headless=getattr(settings, "github_repo_headless", True),
                enable_browser_fallback=getattr(settings, "github_repo_browser_fallback", True),
                page_timeout_seconds=getattr(settings, "github_repo_page_timeout_seconds", 15),
            )
        )
    if (
        target_type in {"all", "full_time"}
        and getattr(settings, "use_github_new_grad_repos", False)
        and getattr(settings, "github_new_grad_repo_readmes", [])
    ):
        sources.append(
            GithubRepoSource(
                readme_urls=settings.github_new_grad_repo_readmes,
                name="github_repo_new_grad",
                job_type="full_time",
                max_posting_age_days=settings.max_posting_age_days,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
                headless=getattr(settings, "github_repo_headless", True),
                enable_browser_fallback=getattr(settings, "github_repo_browser_fallback", True),
                page_timeout_seconds=getattr(settings, "github_repo_page_timeout_seconds", 15),
            )
        )

    if settings.use_ashby and ashby_boards:
        sources.append(AshbySource(board_slugs=ashby_boards))

    # Handshake
    handshake_direct_job_urls = getattr(settings, "handshake_direct_job_urls", [])
    effective_handshake_urls: list[str] = []
    if target_type in {"all", "internship"}:
        effective_handshake_urls.extend(handshake_search_urls)
    if target_type in {"all", "full_time"}:
        ft_handshake_queries = getattr(settings, "handshake_full_time_recall_queries", [])
        if ft_handshake_queries:
            effective_handshake_urls.extend(_derive_handshake_full_time_urls(handshake_search_urls, ft_handshake_queries))
    if handshake_direct_job_urls:
        effective_handshake_urls.extend(handshake_direct_job_urls)
    effective_handshake_urls = _merge_unique_items(effective_handshake_urls)
    if settings.use_handshake and effective_handshake_urls:
        sources.append(
            HandshakeSource(
                search_urls=effective_handshake_urls,
                profile_dir=settings.handshake_profile_dir,
                headless=settings.handshake_headless,
                max_results=settings.handshake_max_results,
                page_timeout_seconds=settings.handshake_page_timeout_seconds,
                max_posting_age_days=settings.max_posting_age_days,
                fetch_details=settings.handshake_fetch_details,
                recent_pages=getattr(settings, "handshake_recent_pages", 10),
                use_keyword_supplemental=getattr(settings, "handshake_use_keyword_supplemental", False),
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    # LinkedIn
    effective_linkedin_urls: list[str] = []
    if target_type in {"all", "internship"}:
        effective_linkedin_urls.extend(linkedin_search_urls)
    if target_type in {"all", "full_time"}:
        effective_linkedin_urls.extend(getattr(settings, "linkedin_full_time_search_urls", []))
    effective_linkedin_urls = _merge_unique_items(effective_linkedin_urls)
    if settings.use_linkedin and effective_linkedin_urls:
        sources.append(
            LinkedInSource(
                search_urls=effective_linkedin_urls,
                profile_dir=settings.linkedin_profile_dir,
                headless=settings.linkedin_headless,
                max_results=settings.linkedin_max_results,
                page_timeout_seconds=settings.linkedin_page_timeout_seconds,
                max_posting_age_days=settings.max_posting_age_days,
                fetch_details=settings.linkedin_fetch_details,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    # Interstride (internships/student)
    if target_type in {"all", "internship"} and settings.use_interstride and settings.interstride_search_urls:
        sources.append(
            InterstrideSource(
                search_urls=settings.interstride_search_urls,
                profile_dir=settings.interstride_profile_dir,
                headless=settings.interstride_headless,
                max_results=settings.interstride_max_results,
                page_timeout_seconds=settings.interstride_page_timeout_seconds,
                max_posting_age_days=settings.max_posting_age_days,
                fetch_details=settings.interstride_fetch_details,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    # RippleMatch
    if (
        target_type in {"all", "internship", "full_time"}
        and getattr(settings, "use_ripplematch", False)
        and getattr(settings, "ripplematch_urls", [])
    ):
        sources.append(
            RippleMatchSource(
                urls=settings.ripplematch_urls,
                profile_dir=settings.ripplematch_profile_dir,
                headless=settings.ripplematch_headless,
                max_results=settings.ripplematch_max_results,
                page_timeout_seconds=settings.ripplematch_page_timeout_seconds,
                max_posting_age_days=settings.max_posting_age_days,
                fetch_details=settings.ripplematch_fetch_details,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    # Apple
    effective_apple_queries: list[str] = []
    if target_type in {"all", "internship"}:
        effective_apple_queries.extend(settings.apple_queries)
    if target_type in {"all", "full_time"}:
        effective_apple_queries.extend(getattr(settings, "apple_full_time_queries", []))
    effective_apple_queries = _merge_unique_items(effective_apple_queries)
    if settings.use_apple and effective_apple_queries:
        sources.append(
            AppleJobsSource(
                queries=effective_apple_queries,
                max_results=settings.apple_max_results,
                headless=settings.apple_headless,
                page_timeout_seconds=settings.apple_page_timeout_seconds,
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    # HiringCafe
    effective_hiring_cafe_urls: list[str] = []
    if target_type in {"all", "internship"}:
        effective_hiring_cafe_urls.extend(settings.hiring_cafe_search_urls)
    if target_type in {"all", "full_time"}:
        effective_hiring_cafe_urls.extend(getattr(settings, "hiring_cafe_full_time_search_urls", []))
    effective_hiring_cafe_urls = _merge_unique_items(effective_hiring_cafe_urls)
    if getattr(settings, "use_hiring_cafe", False) and effective_hiring_cafe_urls:
        sources.append(
            HiringCafeSource(
                search_urls=effective_hiring_cafe_urls,
                max_results=settings.hiring_cafe_max_results,
            )
        )

    # Startup Sources: Y Combinator Work at a Startup, Getro VC Portfolio Boards, Built In, Wellfound
    if getattr(settings, "use_workatastartup", False) and getattr(settings, "workatastartup_search_urls", []):
        sources.append(
            WorkAtAStartupSource(
                search_urls=settings.workatastartup_search_urls,
                max_results=getattr(settings, "workatastartup_max_results", 50),
                fetch_details=getattr(settings, "workatastartup_fetch_details", True),
            )
        )
    if getattr(settings, "use_vc_boards", False) and getattr(settings, "vc_board_urls", []):
        sources.append(
            VcBoardsSource(
                board_urls=settings.vc_board_urls,
                max_results_per_board=getattr(settings, "vc_boards_max_results", 25),
            )
        )
    if getattr(settings, "use_builtin", False) and getattr(settings, "builtin_search_urls", []):
        sources.append(
            BuiltInSource(
                search_urls=settings.builtin_search_urls,
                max_results_per_url=getattr(settings, "builtin_max_results", 20),
            )
        )
    if getattr(settings, "use_wellfound", False) and getattr(settings, "wellfound_search_urls", []):
        sources.append(
            WellfoundSource(
                search_urls=settings.wellfound_search_urls,
                profile_dir=settings.wellfound_profile_dir,
                headless=getattr(settings, "wellfound_headless", True),
                max_results=getattr(settings, "wellfound_max_results", 25),
                page_timeout_seconds=getattr(settings, "wellfound_page_timeout_seconds", 30),
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )
    if getattr(settings, "use_jackandjill", False) and getattr(settings, "jackandjill_search_urls", []):
        sources.append(
            JackAndJillSource(
                search_urls=settings.jackandjill_search_urls,
                profile_dir=settings.jackandjill_profile_dir,
                headless=getattr(settings, "jackandjill_headless", True),
                max_results=getattr(settings, "jackandjill_max_results", 150),
                page_timeout_seconds=getattr(settings, "jackandjill_page_timeout_seconds", 30),
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )
    if getattr(settings, "use_waymo", False) and getattr(settings, "waymo_search_urls", []):
        sources.append(
            WaymoSource(
                search_urls=settings.waymo_search_urls,
                headless=getattr(settings, "waymo_headless", True),
                max_pages=getattr(settings, "waymo_max_pages", 5),
                max_results=getattr(settings, "waymo_max_results", 100),
                page_timeout_seconds=getattr(settings, "waymo_page_timeout_seconds", 30),
                fetch_details=getattr(settings, "waymo_fetch_details", True),
                browser_backend=getattr(settings, "browser_backend", "playwright"),
            )
        )

    if settings.use_usajobs:
        if settings.usajobs_user_agent and settings.usajobs_auth_key:
            sources.append(
                USAJobsSource(
                    user_agent=settings.usajobs_user_agent,
                    auth_key=settings.usajobs_auth_key,
                    results_per_page=settings.usajobs_results_per_page,
                )
            )
        else:
            LOG.warning("usajobs_skipped_missing_credentials")

    if settings.use_adzuna:
        if settings.adzuna_app_id and settings.adzuna_app_key:
            sources.append(
                AdzunaSource(
                    country=settings.adzuna_country,
                    app_id=settings.adzuna_app_id,
                    app_key=settings.adzuna_app_key,
                    pages=settings.adzuna_pages,
                )
            )
        else:
            LOG.warning("adzuna_skipped_missing_credentials")

    return sources


def run_pipeline(settings: Settings, store: JobStore, notifier: TelegramNotifier | None) -> PipelineOutcome:
    outcome = PipelineOutcome()
    persisted_dedupe_keys: list[str] = []
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    shadow_scorer = ShadowProfileScorer()
    semantic_scorer = _build_semantic_shadow_scorer()
    if semantic_scorer is None:
        raise RuntimeError("semantic_shadow_scorer_required")
    company_blacklist_regexes = _merge_compiled_patterns(
        _compile_title_blacklist(getattr(settings, "company_blacklist_patterns", []))
    )
    title_blacklist_regexes = _merge_compiled_patterns(_compile_title_blacklist(settings.title_blacklist_patterns))
    data_role_title_regexes = _merge_compiled_patterns(
        list(DEFAULT_DATA_ROLE_TITLE_REGEXES.values()),
        _compile_title_blacklist(settings.data_role_title_patterns),
    )
    non_data_role_title_regexes = _merge_compiled_patterns(
        list(DEFAULT_NON_DATA_ROLE_TITLE_REGEXES.values()),
        _compile_title_blacklist(settings.non_data_title_patterns),
    )
    policy_reject_regexes = _merge_compiled_patterns(_compile_title_blacklist(settings.policy_reject_patterns))
    management_title_regexes = _merge_compiled_patterns(
        list(DEFAULT_MANAGEMENT_TITLE_REGEXES.values()),
        _compile_title_blacklist(getattr(settings, "management_title_patterns", [])),
    )
    full_time_backend_adjacent_title_regexes = list(DEFAULT_FULL_TIME_BACKEND_ADJACENT_TITLE_REGEXES.values())

    for source in build_sources(settings, store=store):
        source_stats = outcome.source_stats.setdefault(source.name, SourceRunStats())
        pre_refreshed_dedupe_keys: set[str] = set()
        persisted_external_ids: list[str] = []
        source_started = time.monotonic()
        LOG.info("source_fetch_started source=%s", source.name)
        try:
            raw_jobs = source.fetch(settings.request_timeout_seconds)
        except Exception:
            LOG.exception("source_fetch_failed", extra={"source": source.name})
            outcome.error_count += 1
            source_stats.error_count += 1
            elapsed = time.monotonic() - source_started
            LOG.info("source_fetch_finished source=%s status=error elapsed_seconds=%.2f", source.name, elapsed)
            continue
        elapsed = time.monotonic() - source_started

        fetch_meta = source.get_fetch_meta() if hasattr(source, "get_fetch_meta") else {}
        configured_query_keys = fetch_meta.get("configured_query_keys", [])
        if isinstance(configured_query_keys, list):
            for query_key in configured_query_keys:
                normalized_query_key = _normalize_query_key(str(query_key or ""))
                if normalized_query_key:
                    _query_stats_bucket(outcome, source.name, normalized_query_key)
        query_coverage = fetch_meta.get("query_coverage", {})
        coverage_query_keys: set[str] = set()
        if isinstance(query_coverage, dict):
            for query_key, raw_counts in query_coverage.items():
                normalized_query_key = _normalize_query_key(str(query_key or ""))
                if not normalized_query_key or not isinstance(raw_counts, dict):
                    continue
                query_stats = _query_stats_bucket(outcome, source.name, normalized_query_key)
                query_stats.fetched_count = max(int(raw_counts.get("fetched_count", 0) or 0), 0)
                query_stats.unique_count = max(int(raw_counts.get("unique_count", 0) or 0), 0)
                coverage_query_keys.add(normalized_query_key)
        source_stats.dead_token_count += int(fetch_meta.get("dead_token_count", 0))
        source_stats.feed_error_count += int(fetch_meta.get("feed_error_count", 0))
        source_stats.security_verification_blocked_count += int(fetch_meta.get("security_verification_blocked_count", 0))
        raw_item_results = fetch_meta.get("item_results", [])
        if isinstance(raw_item_results, list):
            item_results = [item for item in raw_item_results if isinstance(item, dict)]
            if item_results:
                store.record_source_item_results(source.name, item_results)

        outcome.source_count += len(raw_jobs)
        source_stats.fetched_count += len(raw_jobs)
        source_stats.unique_count += len(raw_jobs)
        for raw_job in raw_jobs:
            query_key = _query_key_from_raw(raw_job)
            if not query_key:
                continue
            query_stats = _query_stats_bucket(outcome, source.name, query_key)
            if query_key not in coverage_query_keys:
                query_stats.fetched_count += 1
                query_stats.unique_count += 1
        LOG.info(
            "source_fetch_finished source=%s status=ok elapsed_seconds=%.2f fetched_count=%s",
            source.name,
            elapsed,
            len(raw_jobs),
        )

        for raw_job in raw_jobs:
            job = _normalize_record(raw_job, ingested_at=now_iso)
            outcome.normalized_count += 1
            source_stats.normalized_count += 1
            query_stats = _query_stats_bucket(outcome, source.name, query_key) if (query_key := _query_key_for_job(job)) else None
            if query_stats is not None:
                query_stats.normalized_count += 1
            if not job.url or not job.title:
                outcome.rejected_missing_core_fields_count += 1
                source_stats.rejected_missing_core_fields_count += 1
                if query_stats is not None:
                    query_stats.rejected_missing_core_fields_count += 1
                continue

            if _is_too_old(job, now, settings.max_posting_age_days):
                source_stats.rejected_age_count += 1
                if query_stats is not None:
                    query_stats.rejected_age_count += 1
                continue
            outcome.after_stage_1a_count += 1
            source_stats.after_stage_1a_count += 1
            if query_stats is not None:
                query_stats.after_stage_1a_count += 1

            early_source_quality_status = ""
            early_source_quality_reason_codes: list[str] = []
            if job.source == "handshake":
                early_source_quality_status, early_source_quality_reason_codes, _ = _evaluate_source_quality(job)
                job.source_quality_status = early_source_quality_status
                job.source_quality_reason_codes = early_source_quality_reason_codes

            dedupe_key = _dedupe_key(job)
            existing_dedupe_key = store.resolve_existing_dedupe_key(
                source=job.source,
                dedupe_key=dedupe_key,
                url=job.url,
                application_url=str(job.source_metadata.get("external_apply_url") or job.url),
                title=job.title,
                company=job.company,
                location=job.location,
                description=job.description,
            )
            if job.source == "handshake" and existing_dedupe_key:
                refresh_meta = store.update_existing_job(job, existing_dedupe_key)
                pre_refreshed_dedupe_keys.add(existing_dedupe_key)
                if bool(refresh_meta.get("source_quality_recovered")):
                    source_stats.recovered_source_quality_count += 1
                    if query_stats is not None:
                        query_stats.recovered_source_quality_count += 1

            # Check target type constraint
            target_type = getattr(settings, "job_target_type", "all").strip().lower()
            if target_type == "internship" and job.job_type != "internship":
                source_stats.rejected_job_type_count += 1
                if query_stats is not None:
                    query_stats.rejected_job_type_count += 1
                continue
            elif target_type == "full_time" and job.job_type != "full_time":
                source_stats.rejected_job_type_count += 1
                if query_stats is not None:
                    query_stats.rejected_job_type_count += 1
                continue

            if job.job_type == "internship":
                if not _is_internship(job):
                    source_stats.rejected_internship_count += 1
                    if query_stats is not None:
                        query_stats.rejected_internship_count += 1
                    continue
            elif job.job_type == "full_time":
                if _is_blacklisted_title(job, management_title_regexes):
                    source_stats.rejected_management_title_count += 1
                    if query_stats is not None:
                        query_stats.rejected_management_title_count += 1
                    continue

            if not _is_us_scope(job):
                source_stats.rejected_us_scope_count += 1
                if query_stats is not None:
                    query_stats.rejected_us_scope_count += 1
                continue
            if _is_blacklisted_company(job, company_blacklist_regexes):
                source_stats.rejected_company_blacklist_count += 1
                if query_stats is not None:
                    query_stats.rejected_company_blacklist_count += 1
                continue
            if _is_blacklisted_title(job, title_blacklist_regexes):
                source_stats.rejected_title_blacklist_count += 1
                if query_stats is not None:
                    query_stats.rejected_title_blacklist_count += 1
                continue
            if not _passes_data_role_gate(
                job,
                data_role_title_regexes=data_role_title_regexes,
                non_data_role_title_regexes=non_data_role_title_regexes,
                min_data_signal_count=settings.min_data_signal_count,
                full_time_backend_adjacent_title_regexes=full_time_backend_adjacent_title_regexes,
            ):
                source_stats.rejected_data_role_count += 1
                if query_stats is not None:
                    query_stats.rejected_data_role_count += 1
                continue
            job.role_relevance_label = "pass"
            job.role_relevance_reason_codes = _role_relevance_reason_codes(job)
            outcome.after_stage_1b_count += 1
            source_stats.after_stage_1b_count += 1
            if query_stats is not None:
                query_stats.after_stage_1b_count += 1
            if _fails_policy_gate(job, policy_reject_regexes, is_full_time=(job.job_type == "full_time")):
                source_stats.rejected_policy_gate_count += 1
                if query_stats is not None:
                    query_stats.rejected_policy_gate_count += 1
                continue
            job.policy_gate_status = "pass"
            job.policy_gate_reason_codes = []
            outcome.after_stage_1c_count += 1
            source_stats.after_stage_1c_count += 1
            if query_stats is not None:
                query_stats.after_stage_1c_count += 1

            eligibility_status, eligibility_confidence, work_auth_hits, sponsor_hits = _evaluate_eligibility(job)
            job.eligibility_status = eligibility_status
            job.eligibility_confidence = eligibility_confidence
            job.work_auth_signals = work_auth_hits
            job.sponsorship_signals = sponsor_hits

            if job.eligibility_status == "reject" or job.eligibility_confidence < settings.min_eligibility_confidence:
                source_stats.rejected_eligibility_count += 1
                if query_stats is not None:
                    query_stats.rejected_eligibility_count += 1
                continue

            relevance_score, relevance_hits = _score_relevance(job)
            job.relevance_score = relevance_score
            job.relevance_hits = relevance_hits
            stage2_result = shadow_scorer.score(job)
            job.profile_match_score = stage2_result.profile_match_score
            job.profile_match_label = stage2_result.profile_match_label
            job.profile_match_reason_codes = stage2_result.profile_match_reason_codes
            job.profile_version = stage2_result.profile_version
            job.scorer_version = stage2_result.scorer_version
            job.job_text_version = stage2_result.job_text_version
            job.job_text_snapshot = stage2_result.job_text_snapshot
            if semantic_scorer is not None:
                try:
                    semantic_result = semantic_scorer.score(job)
                    job.semantic_match_score = semantic_result.semantic_match_score
                    job.semantic_match_label = semantic_result.semantic_match_label
                    job.semantic_match_reason_codes = semantic_result.semantic_match_reason_codes
                    job.semantic_base_score = semantic_result.semantic_base_score
                    job.semantic_research_heaviness_score = semantic_result.semantic_research_heaviness_score
                    job.semantic_adjustment_reason_codes = semantic_result.semantic_adjustment_reason_codes
                    job.semantic_profile_id = semantic_result.semantic_profile_id
                    job.semantic_model_name = semantic_result.semantic_model_name
                    job.semantic_scorer_version = semantic_result.semantic_scorer_version
                    job.semantic_text_hash = semantic_result.semantic_text_hash
                except Exception:
                    LOG.exception("semantic_shadow_scoring_failed", extra={"source": source.name, "url": job.url})

            job.stage2_combined_label = combine_stage2_labels(
                job.profile_match_label,
                job.semantic_match_label,
            )

            if job.relevance_score < settings.min_relevance_score:
                source_stats.rejected_relevance_count += 1
                if query_stats is not None:
                    query_stats.rejected_relevance_count += 1
                continue

            if early_source_quality_status:
                source_quality_status = early_source_quality_status
                source_quality_reason_codes = early_source_quality_reason_codes
                source_quality_notify_allowed = source_quality_status not in {"card_only", "detail_polluted", "detail_mismatch"}
            else:
                source_quality_status, source_quality_reason_codes, source_quality_notify_allowed = _evaluate_source_quality(job)
            job.source_quality_status = source_quality_status
            job.source_quality_reason_codes = source_quality_reason_codes

            if job.eligibility_status == "ambiguous" and not settings.notify_on_ambiguous_eligibility:
                pass_notify = False
            else:
                pass_notify = True
            if not source_quality_notify_allowed:
                source_stats.rejected_source_quality_count += 1
                if query_stats is not None:
                    query_stats.rejected_source_quality_count += 1
                pass_notify = False
            if job.stage2_combined_label == "reject":
                pass_notify = False

            outcome.passed_filter_count += 1
            if existing_dedupe_key:
                # Handshake refreshes raw detail before gating so quarantined rows can
                # recover even if they are rejected later. Persist again here to retain
                # the current scoring and eligibility results for rows that pass.
                refresh_meta = store.update_existing_job(job, existing_dedupe_key)
                if existing_dedupe_key not in pre_refreshed_dedupe_keys and bool(refresh_meta.get("source_quality_recovered")):
                    source_stats.recovered_source_quality_count += 1
                    if query_stats is not None:
                        query_stats.recovered_source_quality_count += 1
                outcome.duplicate_count += 1
                source_stats.duplicate_count += 1
                if query_stats is not None:
                    query_stats.duplicate_count += 1
                if notifier is not None and pass_notify and not store.was_notified(existing_dedupe_key):
                    sent = notifier.send(job)
                    store.mark_notified(existing_dedupe_key, sent)
                    if sent:
                        outcome.notified_count += 1
                        source_stats.notified_count += 1
                        if query_stats is not None:
                            query_stats.notified_count += 1
                continue

            persisted = store.insert_job(job, dedupe_key)
            if not persisted:
                outcome.duplicate_count += 1
                source_stats.duplicate_count += 1
                if query_stats is not None:
                    query_stats.duplicate_count += 1
                continue

            persisted_dedupe_keys.append(dedupe_key)
            if job.external_id:
                persisted_external_ids.append(job.external_id)
            outcome.persisted_count += 1
            source_stats.persisted_count += 1
            if query_stats is not None:
                query_stats.persisted_count += 1

            if notifier is not None and pass_notify:
                try:
                    sent = notifier.send(job)
                except Exception:
                    LOG.exception("notifier_send_exception")
                    sent = False
                store.mark_notified(dedupe_key, sent)
                if sent:
                    outcome.notified_count += 1
                    source_stats.notified_count += 1
                    if query_stats is not None:
                        query_stats.notified_count += 1

        if persisted_external_ids and hasattr(source, "mark_jobs_tracked"):
            try:
                source.mark_jobs_tracked(persisted_external_ids)
            except Exception:
                LOG.warning("source_mark_jobs_tracked_failed source=%s", source.name, exc_info=True)

    run_log_id = store.log_run(outcome)
    if run_log_id and persisted_dedupe_keys:
        store.assign_run_id_to_dedupe_keys(persisted_dedupe_keys, run_log_id)
    LOG.info("pipeline_completed %s", json.dumps(asdict(outcome), sort_keys=True))
    return outcome


def _filter_suppressed_items(store: JobStore, source_name: str, items: list[str], min_failures: int) -> list[str]:
    suppressed = {value.strip().lower() for value in store.get_suppressed_items(source_name, min_failures)}
    if not suppressed:
        return items
    kept: list[str] = []
    for item in items:
        if item.strip().lower() in suppressed:
            continue
        kept.append(item)
    return kept


def _build_semantic_shadow_scorer():
    if importlib.util.find_spec("sentence_transformers") is None:
        raise RuntimeError("semantic_shadow_scorer_unavailable_missing_sentence_transformers")
    try:
        from job_hunter.stage2_semantic import SemanticShadowScorer
    except Exception:
        LOG.exception("semantic_shadow_scorer_unavailable")
        raise RuntimeError("semantic_shadow_scorer_unavailable")
    try:
        return SemanticShadowScorer()
    except Exception:
        LOG.exception("semantic_shadow_scorer_init_failed")
        raise RuntimeError("semantic_shadow_scorer_init_failed")


def _detect_job_type_from_provenance(source_name: str, source_detail: str, title: str, description: str) -> str:
    detail_lower = source_detail.lower()
    if "jobtype=1" in detail_lower or "f_jt=f" in detail_lower or "new-grad" in detail_lower:
        return "full_time"
    if "jobtype=3" in detail_lower or "jobtype=4" in detail_lower or "summer202" in detail_lower or "f_jt=i" in detail_lower:
        return "internship"
    title_match = any(pattern.search(title or "") for pattern in INTERNSHIP_TITLE_REGEXES.values())
    desc_match = any(pattern.search(description or "") for pattern in INTERNSHIP_DESCRIPTION_REGEXES.values())
    if title_match or desc_match:
        return "internship"
    return "full_time"


def _normalize_record(raw: dict, ingested_at: str) -> JobRecord:
    description = _clean_text(str(raw.get("description", "")))
    title = _clean_text(str(raw.get("title", "")))
    company = _clean_text(str(raw.get("company", "")))
    location = _clean_text(str(raw.get("location", "")))
    raw_compensation_type = str(raw.get("compensation_type", "")).strip().lower()
    if raw_compensation_type in {"paid", "unpaid", "unknown"}:
        compensation_type = raw_compensation_type
    else:
        compensation_type = _classify_compensation(title=title, description=description)

    raw_skills = raw.get("skills", [])
    if isinstance(raw_skills, list):
        skills = [str(x) for x in raw_skills if str(x).strip()]
    elif raw_skills:
        skills = [str(raw_skills)]
    else:
        skills = []
    raw_source_metadata = raw.get("source_metadata", {})
    if isinstance(raw_source_metadata, dict):
        source_metadata = {str(key): value for key, value in raw_source_metadata.items()}
    else:
        source_metadata = {}

    raw_job_type = str(raw.get("job_type") or source_metadata.get("job_type") or "").strip().lower()
    raw_is_internship = raw.get("is_internship")
    if raw_is_internship is not None:
        is_internship = bool(raw_is_internship)
        job_type = raw_job_type or ("internship" if is_internship else "full_time")
    elif raw_job_type in {"internship", "full_time"}:
        job_type = raw_job_type
        is_internship = (job_type == "internship")
    else:
        source_detail = str(raw.get("source_detail", ""))
        source_name = str(raw.get("source", ""))
        job_type = _detect_job_type_from_provenance(source_name, source_detail, title, description)
        is_internship = (job_type == "internship")

    return JobRecord(
        source=str(raw.get("source", "")),
        external_id=str(raw.get("external_id", "")),
        url=str(raw.get("url", "")),
        title=title,
        company=company,
        location=location,
        is_internship=is_internship,
        job_type=job_type,
        posted_at=_nullable_str(raw.get("posted_at")),
        description=description,
        compensation_type=compensation_type,
        skills=skills,
        ingested_at=ingested_at,
        source_detail=str(raw.get("source_detail", "")),
        source_metadata=source_metadata,
    )


def _query_key_from_raw(raw: dict) -> str:
    return _normalize_query_key(str(raw.get("source_detail", "")))


def _query_key_for_job(job: JobRecord) -> str:
    return _normalize_query_key(job.source_detail)


def _normalize_query_key(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    lowered = text.lower()
    if "linkedin.com/jobs/search" in lowered:
        return text
    if "joinhandshake.com/job-search/" in lowered:
        parsed = urlparse(text)
        query_pairs = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != "page"]
        return urlunparse(parsed._replace(query=urlencode(query_pairs, doseq=True)))
    return ""


def _query_stats_bucket(outcome: PipelineOutcome, source_name: str, query_key: str) -> SourceRunStats:
    source_queries = outcome.source_query_stats.setdefault(source_name, {})
    stats = source_queries.get(query_key)
    if stats is None:
        stats = SourceRunStats()
        source_queries[query_key] = stats
    return stats


def _clean_text(value: str) -> str:
    text = html.unescape(value)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _nullable_str(value: object) -> str | None:
    if value is None:
        return None
    as_str = str(value).strip()
    return as_str or None


def _job_blob(job: JobRecord) -> str:
    return " ".join([job.title, job.description, " ".join(job.skills)]).lower()


def _evaluate_source_quality(job: JobRecord) -> tuple[str, list[str], bool]:
    if job.source == "linkedin":
        accepting_applications = job.source_metadata.get("accepting_applications", True)
        if accepting_applications is False:
            return "closed", ["linkedin_closed"], False
        detail_status = str(job.source_metadata.get("detail_quality_status", "") or "").strip().lower()
        if detail_status == "card_only":
            # Card text cannot reliably expose a later repost or closed banner.
            return "card_only", ["linkedin_card_only"], False
        if not str(job.posted_at or "").strip():
            return "missing_posted_at", ["linkedin_missing_posted_at"], False
        return "ok", [], True

    if job.source == "github_repo":
        status = str(job.source_metadata.get("detail_quality_status", "") or "").strip().lower()
        if status != "detail_complete":
            return "summary_only", ["github_repo_summary_only"], False
        return "detail_complete", ["github_repo_detail_complete"], True

    if job.source != "handshake":
        return "ok", [], True

    status = str(job.source_metadata.get("detail_quality_status", "") or "").strip().lower()
    fallback_reason = str(job.source_metadata.get("detail_fallback_reason", "") or "").strip().lower()
    reasons: list[str] = []

    if status:
        reasons.append(f"handshake_{status}")
    if fallback_reason:
        reasons.append(f"handshake_{fallback_reason}")

    notify_allowed = status not in {"card_only", "detail_polluted", "detail_mismatch"}
    if not status:
        return "unknown", reasons, True
    return status, reasons, notify_allowed


def _classify_compensation(title: str, description: str) -> str:
    primary_description = description
    for marker in ("Similar Jobs", "About the employer", "Alumni in similar roles", "Alumni at this employer"):
        if marker in primary_description:
            primary_description = primary_description.split(marker, 1)[0]
    blob = f"{title} {primary_description}".lower()
    if "unpaid" in blob:
        return "unpaid"
    if re.search(r"\$\s*\d", blob) or re.search(r"\b\d+\s*-\s*\d+\s*/\s*(hr|hour|year)\b", blob):
        return "paid"
    if re.search(r"\b(pay|paid|salary|stipend|compensation|hourly)\b", blob):
        return "paid"
    return "unknown"


def _compile_title_blacklist(patterns: list[str]) -> list[re.Pattern[str]]:
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns:
        text = pattern.strip()
        if not text:
            continue
        try:
            compiled.append(re.compile(text, flags=re.IGNORECASE))
        except re.error:
            # fallback to literal matching when an env-supplied pattern is invalid
            compiled.append(re.compile(re.escape(text), flags=re.IGNORECASE))
    return compiled


def _merge_compiled_patterns(*pattern_groups: list[re.Pattern[str]]) -> list[re.Pattern[str]]:
    merged: list[re.Pattern[str]] = []
    seen: set[tuple[str, int]] = set()
    for group in pattern_groups:
        for pattern in group:
            key = (pattern.pattern, pattern.flags)
            if key in seen:
                continue
            seen.add(key)
            merged.append(pattern)
    return merged


def _is_blacklisted_company(job: JobRecord, patterns: list[re.Pattern[str]]) -> bool:
    company = job.company or ""
    if not company:
        return False
    for pattern in patterns:
        if pattern.search(company):
            return True
    return False


def _is_blacklisted_title(job: JobRecord, patterns: list[re.Pattern[str]]) -> bool:
    title = job.title or ""
    if not title:
        return False
    for pattern in patterns:
        if pattern.search(title):
            return True
    return False


def _passes_data_role_gate(
    job: JobRecord,
    data_role_title_regexes: list[re.Pattern[str]],
    non_data_role_title_regexes: list[re.Pattern[str]],
    min_data_signal_count: int,
    full_time_backend_adjacent_title_regexes: list[re.Pattern[str]] | None = None,
) -> bool:
    title = job.title or ""
    desc_blob = (job.description or "").lower()

    positive_title = any(pattern.search(title) for pattern in data_role_title_regexes)
    negative_title = any(pattern.search(title) for pattern in non_data_role_title_regexes)
    if negative_title and not positive_title:
        return False
    if positive_title:
        return True

    backend_adjacent_title = any(pattern.search(title) for pattern in DEFAULT_BACKEND_ADJACENT_TITLE_REGEXES.values())
    if backend_adjacent_title:
        if DEFAULT_BACKEND_ADJACENT_TITLE_REGEXES["software_engineer_intern"].search(title):
            has_backend_or_data_signals = (
                any(p.search(desc_blob) for p in BACKEND_ADJACENT_DESCRIPTION_REGEXES.values())
                or any(p.search(desc_blob) for p in HIGH_SIGNAL_KEYWORD_PATTERNS.values())
            )
            if DEFAULT_NON_DATA_ROLE_TITLE_REGEXES["frontend_mobile_only"].search(desc_blob) and not has_backend_or_data_signals:
                return False
            return True
        if BACKEND_ADJACENT_TITLE_BOOST_REGEX.search(title):
            return True
        backend_signal_hits = 0
        for pattern in BACKEND_ADJACENT_DESCRIPTION_REGEXES.values():
            if pattern.search(desc_blob):
                backend_signal_hits += 1
                if backend_signal_hits >= 2:
                    return True

    if getattr(job, "job_type", "") == "full_time" and full_time_backend_adjacent_title_regexes:
        ft_adjacent = any(pattern.search(title) for pattern in full_time_backend_adjacent_title_regexes)
        if ft_adjacent:
            has_backend_or_data_signals = (
                any(p.search(desc_blob) for p in BACKEND_ADJACENT_DESCRIPTION_REGEXES.values())
                or any(p.search(desc_blob) for p in HIGH_SIGNAL_KEYWORD_PATTERNS.values())
            )
            if DEFAULT_NON_DATA_ROLE_TITLE_REGEXES["frontend_mobile_only"].search(desc_blob) and not has_backend_or_data_signals:
                return False
            return True

    high_signal_hits = 0
    for keyword, pattern in HIGH_SIGNAL_KEYWORD_PATTERNS.items():
        if pattern.search(desc_blob):
            high_signal_hits += 1
            if high_signal_hits >= max(min_data_signal_count, 1):
                return True
    return False


def _fails_policy_gate(job: JobRecord, policy_reject_regexes: list[re.Pattern[str]], is_full_time: bool = False) -> bool:
    blob = " ".join(
        [
            job.title or "",
            job.company or "",
            job.location or "",
            job.description or "",
            job.source_detail or "",
        ]
    )
    if not is_full_time:
        for pattern in BUILTIN_POLICY_REJECT_REGEXES.values():
            if pattern.search(blob):
                return True
    for pattern in policy_reject_regexes:
        if _is_generic_phd_pattern(pattern) and not _is_phd_exclusive(job):
            continue
        if pattern.search(blob):
            return True
    return False


def _is_generic_phd_pattern(pattern: re.Pattern[str]) -> bool:
    normalized = pattern.pattern.lower().replace("\\", "")
    return "ph" in normalized or "doctoral" in normalized


def _is_phd_exclusive(job: JobRecord) -> bool:
    title = job.title or ""
    description = job.description or ""
    return bool(PHD_TITLE_RE.search(title) or PHD_EXCLUSIVE_REQUIREMENT_RE.search(description))


def _role_relevance_reason_codes(job: JobRecord) -> list[str]:
    gate_name = "full_time_gate_pass" if getattr(job, "job_type", "") == "full_time" else "internship_gate_pass"
    reasons = [gate_name, "us_scope_pass", "data_role_gate_pass"]
    title = (job.title or "").lower()
    if any(token in title for token in ("machine learning", "data science", "data engineer", "analytics engineer", "ai/ml")):
        reasons.append("target_title_signal")
    if any(pattern.search((job.description or "").lower()) for pattern in HIGH_SIGNAL_KEYWORD_PATTERNS.values()):
        reasons.append("high_signal_keyword_match")
    return sorted(set(reasons))


def _is_too_old(job: JobRecord, now: datetime, max_days: int) -> bool:
    age_days, age_unknown = _job_age_days(job.posted_at, now)
    job.age_days = age_days
    job.age_unknown = age_unknown
    if max_days <= 0:
        return False
    if age_unknown:
        return False
    if age_days is None:
        return False
    return age_days > max_days


def _job_age_days(posted_at: str | None, now: datetime) -> tuple[float | None, bool]:
    posted_dt = _parse_posted_at(posted_at)
    if posted_dt is None:
        return None, True
    delta = now - posted_dt
    age_days = max(delta.total_seconds() / 86400.0, 0.0)
    return age_days, False


def _parse_posted_at(posted_at: str | None) -> datetime | None:
    if posted_at is None:
        return None
    value = posted_at.strip()
    if not value:
        return None

    if value.isdigit():
        num = int(value)
        if num > 10_000_000_000:
            num = int(num / 1000)
        try:
            return datetime.fromtimestamp(num, tz=timezone.utc)
        except (OSError, ValueError):
            return None

    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _is_internship(job: JobRecord) -> bool:
    title = job.title or ""
    description = job.description or ""
    title_match = any(pattern.search(title) for pattern in INTERNSHIP_TITLE_REGEXES.values())
    description_match = any(pattern.search(description) for pattern in INTERNSHIP_DESCRIPTION_REGEXES.values())
    job.is_internship = bool(title_match or description_match)
    return job.is_internship


def _is_us_scope(job: JobRecord) -> bool:
    if job.url and NON_US_DOMAIN_RE.search(job.url):
        return False

    title = _normalize_scope_text(job.title)
    if NON_US_LOCATION_RE.search(title):
        return False

    location = _normalize_scope_text(job.location)
    if location and US_CITY_STATE_RE.search(location):
        return True
    if location and NON_US_LOCATION_RE.search(location):
        return False
    if job.description and NON_US_REMOTE_RE.search(job.description):
        return False
    if location and US_LOCATION_RE.search(location):
        return True
    if location and "remote" in location:
        return True
    if location and US_MAJOR_CITIES_RE.search(location):
        return True
    if not location:
        desc_start = _normalize_scope_text(job.description[:600]) if job.description else ""
        if NON_US_LOCATION_RE.search(desc_start):
            return False
        return True
    return False


def _normalize_scope_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return ascii_text.lower()


def _evaluate_eligibility(job: JobRecord) -> tuple[str, float, list[str], list[str]]:
    blob = _job_blob(job)
    negative = [name for name, pattern in NEGATIVE_WORK_AUTH_REGEXES.items() if pattern.search(blob)]
    # The configured GitHub internship tracker uses this marker for U.S.
    # citizenship-only roles. Treat it as source metadata, not a general emoji rule.
    if job.source == "github_repo" and "🇺🇸" in job.title:
        negative.append("github_repo_us_citizens_only")
    ambiguous_work_auth = [name for name, pattern in AMBIGUOUS_WORK_AUTH_REGEXES.items() if pattern.search(blob)]
    negated_sponsorship = [name for name, pattern in NEGATED_SPONSORSHIP_REGEXES.items() if pattern.search(blob)]
    if negated_sponsorship:
        negative.extend(negated_sponsorship)
    positive = []
    if not negated_sponsorship:
        positive = [name for name, pattern in POSITIVE_SPONSORSHIP_REGEXES.items() if pattern.search(blob)]

    if negative:
        return "reject", 0.0, negative, positive
    if positive:
        return "sponsorship_friendly", 0.95, ambiguous_work_auth, positive
    return "ambiguous", 0.6, ambiguous_work_auth, positive


def _score_relevance(job: JobRecord) -> tuple[float, list[str]]:
    blob = _job_blob(job)
    score = 0.0
    hits: list[str] = []
    for keyword, weight in ML_DATA_KEYWORDS.items():
        if ML_KEYWORD_PATTERNS[keyword].search(blob):
            adjusted = weight
            if keyword in {"analytics", "python"}:
                adjusted = weight * 0.5
            score += adjusted
            hits.append(keyword)

    if (
        DEFAULT_BACKEND_ADJACENT_TITLE_REGEXES["software_engineer_intern"].search(job.title or "")
        or (
            getattr(job, "job_type", "") == "full_time"
            and DEFAULT_FULL_TIME_BACKEND_ADJACENT_TITLE_REGEXES["software_engineer"].search(job.title or "")
        )
    ):
        score += 3.0
        hits.append("software_engineering")

    if job.age_unknown:
        score -= 0.25
    elif job.age_days is not None:
        if job.age_days <= 1:
            score += 1.0
        elif job.age_days <= 3:
            score += 0.75
        elif job.age_days <= 7:
            score += 0.5
        else:
            score += 0.1

    return max(score, 0.0), sorted(set(hits))


def _canonical_url(url: str) -> str:
    url = url.strip().lower()
    url = re.sub(r"\?.*$", "", url)
    # Greenhouse-hosted boards often expose the same ATS record through a
    # branded careers domain. Preserve the provider job ID rather than host.
    path = urlparse(url).path
    match = re.search(r"/jobs/(\d{6,})(?:[-/]|$)", path)
    if match:
        return f"ats-job:{match.group(1)}"
    return url


def _norm_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _dedupe_key(job: JobRecord) -> str:
    external_apply_url = str(job.source_metadata.get("external_apply_url") or "").strip()
    identity_url = external_apply_url or job.url
    base = "|".join(
        [
            _norm_token(job.company),
            _norm_token(job.title),
            _canonical_url(identity_url),
        ]
    )
    if not base.strip("|"):
        base = "|".join([job.source, job.external_id, job.url])
    return hashlib.sha256(base.encode("utf-8")).hexdigest()
