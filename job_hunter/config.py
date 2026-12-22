from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


DEFAULT_HANDSHAKE_RECALL_QUERIES = [
    "ai engineering",
    "ai fellow",
    "software engineer intern",
    "software engineering intern",
    "software engineer internship",
]


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_csv(name: str, default: list[str]) -> list[str]:
    value = os.getenv(name)
    if value is None:
        return default
    items = [item.strip() for item in value.split(",")]
    return [item for item in items if item]


def _derive_quarantine_file(path_value: str | None, fallback: str) -> str:
    base = Path(path_value or fallback).expanduser()
    suffix = base.suffix
    if suffix:
        return str(base.with_name(f"{base.stem}.quarantine{suffix}"))
    return str(base.with_name(f"{base.name}.quarantine"))


DEFAULT_GREENHOUSE_BOARDS = ["airbnb", "databricks", "discord", "stripe"]
DEFAULT_LEVER_COMPANIES = ["atlassian", "lever", "plaid"]
DEFAULT_RSS_FEEDS = [
    "https://remoteok.com/remote-internship-jobs.rss",
    "https://weworkremotely.com/categories/remote-programming-jobs.rss",
]
DEFAULT_GITHUB_REPO_READMES = [
    "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/README.md",
]
DEFAULT_GITHUB_NEW_GRAD_READMES = [
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/README.md",
]
DEFAULT_HANDSHAKE_FULL_TIME_RECALL_QUERIES = [
    "software engineer",
    "backend engineer",
    "data engineer",
    "machine learning engineer",
    "ai engineer",
]
DEFAULT_LINKEDIN_FULL_TIME_SEARCH_URLS = [
    "https://www.linkedin.com/jobs/search-results/?keywords=backend+engineer&f_TPR=r86400&f_JT=F&sortBy=DD",
    "https://www.linkedin.com/jobs/search-results/?keywords=software+engineer&f_TPR=r86400&f_JT=F&sortBy=DD",
    "https://www.linkedin.com/jobs/search-results/?keywords=data+engineer&f_TPR=r86400&f_JT=F&sortBy=DD",
    "https://www.linkedin.com/jobs/search-results/?keywords=machine+learning+engineer&f_TPR=r86400&f_JT=F&sortBy=DD",
    "https://www.linkedin.com/jobs/search-results/?keywords=ai+engineer&f_TPR=r86400&f_JT=F&sortBy=DD",
]
DEFAULT_APPLE_FULL_TIME_QUERIES = [
    "software engineer",
    "backend engineer",
    "data engineer",
    "machine learning engineer",
    "ai engineer",
    "applied scientist",
]
DEFAULT_HIRING_CAFE_FULL_TIME_SEARCH_URLS = [
    "https://hiring.cafe/jobs/software-engineer-united-states",
    "https://hiring.cafe/jobs/backend-engineer-united-states",
    "https://hiring.cafe/jobs/data-engineer-united-states",
    "https://hiring.cafe/jobs/machine-learning-engineer-united-states",
    "https://hiring.cafe/jobs/ai-engineer-united-states",
]
DEFAULT_MANAGEMENT_TITLE_PATTERNS = [
    r"\bmanager\b",
    r"\bdirector\b",
    r"\bvp\b",
    r"\bvice\s+president\b",
    r"\bhead\s+of\b",
    r"\bprincipal\b",
    r"\bstaff\b",
    r"\bchief\b",
    r"\barchitect\b",
]
DEFAULT_ASHBY_BOARDS = [
    "Etched",
    "apex-technology-inc",
    "homebase",
]
DEFAULT_HANDSHAKE_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".handshake-profile")
DEFAULT_LINKEDIN_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".linkedin-profile")
DEFAULT_EIGHTFOLD_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".eightfold-profile")
DEFAULT_INTERSTRIDE_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".interstride-profile")
DEFAULT_INTERSTRIDE_SEARCH_URLS = ["https://student.interstride.com/jobs/search"]
DEFAULT_WORKATASTARTUP_SEARCH_URLS = [
    "https://www.workatastartup.com/jobs/l/software-engineer",
    "https://www.workatastartup.com/jobs/l/science",
]
DEFAULT_VC_BOARD_URLS = [
    "https://jobs.khoslaventures.com/jobs",
    "https://jobs.accel.com/jobs",
    "https://jobs.generalcatalyst.com/jobs",
]
DEFAULT_BUILTIN_SEARCH_URLS = [
    "https://builtin.com/jobs/dev-engineering/software-engineer",
    "https://builtin.com/jobs/dev-engineering/data-engineer",
    "https://builtin.com/jobs/data-analytics/machine-learning",
    "https://builtin.com/jobs/internships",
]
DEFAULT_WELLFOUND_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".wellfound-profile")
DEFAULT_WELLFOUND_SEARCH_URLS = [
    "https://wellfound.com/role/r/software-engineer",
    "https://wellfound.com/role/r/data-engineer",
    "https://wellfound.com/role/r/machine-learning-engineer",
]
DEFAULT_JACKANDJILL_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".jackandjill-profile")
DEFAULT_JACKANDJILL_SEARCH_URLS = [
    "https://app.jackandjill.ai/jack/dashboard/inbox",
]
DEFAULT_WAYMO_SEARCH_URLS = [
    "https://careers.withwaymo.com/jobs/search",
]
DEFAULT_RIPPLEMATCH_PROFILE_DIR = str(Path(__file__).resolve().parent.parent / ".ripplematch-profile")
DEFAULT_RIPPLEMATCH_URLS = [
    "https://app.ripplematch.com/v2/student/recommendations/role/43258c3e",
]
DEFAULT_APPLE_QUERIES = [
    "machine learning and artificial intelligence masters internships",
    "machine learning and artificial intelligence undergrad internships",
    "data engineer intern",
    "data science intern",
    "ai ml intern",
    "software engineer intern",
    "backend engineer intern",
    "applied scientist intern",
    "data platform intern",
]
DEFAULT_HIRING_CAFE_SEARCH_URLS = [
    "https://hiring.cafe/jobs/machine-learning-intern-united-states",
    "https://hiring.cafe/jobs/ai-research-intern-united-states",
    "https://hiring.cafe/jobs/applied-ml-intern-united-states",
    "https://hiring.cafe/jobs/data-engineer-intern-united-states",
    "https://hiring.cafe/jobs/data-intern-united-states",
    "https://hiring.cafe/jobs/analytics-engineer-intern-united-states",
    "https://hiring.cafe/jobs/software-engineer-intern-ai-united-states",
    "https://hiring.cafe/jobs/backend-engineer-intern-united-states",
    "https://hiring.cafe/jobs/ml-intern-united-states",
    "https://hiring.cafe/jobs/data-platform-intern-united-states",
]
DEFAULT_COMPANY_BLACKLIST_PATTERNS = [
    r"\bbae systems\b",
    r"\blockheed martin\b",
    r"\bnorthrop grumman\b",
    r"\braytheon\b",
    r"\brtx\b",
    r"\bgeneral dynamics\b",
    r"\bl3harris\b",
]
DEFAULT_TITLE_BLACKLIST_PATTERNS = [
    r"\brecruiter\b",
    r"\brecruiting\b",
    r"\btalent\b",
    r"\bhuman resources\b",
    r"\bhr\b",
    r"\bpeople operations\b",
    r"\bmanager\b",
    r"\bdirector\b",
]
DEFAULT_DATA_ROLE_TITLE_PATTERNS = [
    r"\b(machine learning|ml)\b",
    r"\bdata (science|scientist)\b",
    r"\bdata engineer(ing)?\b",
    r"\banalytics engineer\b",
    r"\b(applied|research) scientist\b",
    r"\bquant(itative)?\b",
]
DEFAULT_NON_DATA_TITLE_PATTERNS = [
    r"\bdeveloper advocacy\b",
    r"\bgo[- ]to[- ]market\b",
    r"\b(content|video content|editorial)\b",
    r"\b(sales|marketing|partnerships?)\b",
    r"\bcustomer success\b",
]
DEFAULT_POLICY_REJECT_PATTERNS = [
    r"\bph\.?d\.?\b",
    r"\bdoctoral\b",
]
DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_GREENHOUSE_TOKEN_FILE = str(DEFAULT_DATA_DIR / "greenhouse_tokens.txt")
DEFAULT_LEVER_TOKEN_FILE = str(DEFAULT_DATA_DIR / "lever_tokens.txt")
DEFAULT_RSS_FEED_FILE = str(DEFAULT_DATA_DIR / "rss_feeds.txt")


def _read_list_file(path_value: str | None) -> list[str]:
    if not path_value:
        return []
    path = Path(path_value).expanduser()
    if not path.exists() or not path.is_file():
        return []

    items: list[str] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            items.append(text)
    return items


def _merge_unique(primary: list[str], secondary: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for value in [*primary, *secondary]:
        key = value.strip()
        if not key:
            continue
        lowered = key.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        merged.append(key)
    return merged


def _add_handshake_recall_queries(search_urls: list[str], query_terms: list[str]) -> list[str]:
    if not search_urls or not query_terms:
        return search_urls
    parsed = urlparse(search_urls[0])
    base_pairs = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key not in {"query", "page"}]
    generated = [
        urlunparse(parsed._replace(query=urlencode([*base_pairs, ("query", term), ("page", "1")], doseq=True)))
        for term in query_terms
        if term.strip()
    ]
    return _merge_unique(search_urls, generated)


@dataclass(frozen=True)
class Settings:
    db_path: str
    poll_interval_minutes: int
    request_timeout_seconds: int

    use_arbeitnow: bool
    use_remotive: bool
    use_themuse: bool
    use_greenhouse: bool
    use_lever: bool
    use_rss: bool
    use_github_repos: bool
    use_ashby: bool
    use_handshake: bool
    use_usajobs: bool
    use_adzuna: bool

    min_relevance_score: float
    min_eligibility_confidence: float
    notify_on_ambiguous_eligibility: bool
    max_posting_age_days: int

    telegram_bot_token: str | None
    telegram_chat_id: str | None
    themuse_pages: int

    greenhouse_boards: list[str]
    lever_companies: list[str]
    rss_feeds: list[str]
    github_repo_readmes: list[str]
    ashby_boards: list[str]
    handshake_search_urls: list[str]
    company_blacklist_patterns: list[str]
    title_blacklist_patterns: list[str]
    data_role_title_patterns: list[str]
    non_data_title_patterns: list[str]
    policy_reject_patterns: list[str]
    min_data_signal_count: int
    greenhouse_token_file: str | None
    lever_token_file: str | None
    rss_feed_file: str | None
    greenhouse_quarantine_file: str | None
    lever_quarantine_file: str | None
    rss_quarantine_file: str | None
    source_failure_quarantine_threshold: int
    source_restore_success_threshold: int
    source_probe_limit_per_run: int
    handshake_profile_dir: str
    handshake_headless: bool
    handshake_max_results: int
    handshake_page_timeout_seconds: int
    handshake_fetch_details: bool

    usajobs_user_agent: str | None
    usajobs_auth_key: str | None
    usajobs_results_per_page: int

    adzuna_app_id: str | None
    adzuna_app_key: str | None
    adzuna_country: str
    adzuna_pages: int

    tailoring_profile_root: str = "profiles"
    tailoring_output_root: str = "artifacts/tailoring"
    tailoring_provider: str = "anthropic"
    tailoring_anthropic_model: str | None = None
    tailoring_batch_default_limit: int = 10
    apply_provider: str = "anthropic"
    apply_anthropic_model: str | None = None
    apply_browser_profile_dir: str = ".job-apply-profile"
    eightfold_profile_dir: str = DEFAULT_EIGHTFOLD_PROFILE_DIR
    apply_headless: bool = True
    apply_page_timeout_seconds: int = 30
    apply_batch_default_limit: int = 5
    apply_output_root: str = "artifacts/applications"
    apply_gmail_verification_enabled: bool = False
    apply_gmail_access_token: str | None = None
    apply_gmail_refresh_token: str | None = None
    apply_gmail_client_id: str | None = None
    apply_gmail_client_secret: str | None = None
    apply_gmail_poll_timeout_seconds: int = 120
    apply_gmail_poll_interval_seconds: int = 5
    apply_gmail_sender_filter: str = "greenhouse"
    apply_default_account_password: str | None = None
    use_linkedin: bool = False
    linkedin_search_urls: list[str] = field(default_factory=list)
    linkedin_profile_dir: str = DEFAULT_LINKEDIN_PROFILE_DIR
    linkedin_headless: bool = True
    linkedin_max_results: int = 25
    linkedin_page_timeout_seconds: int = 30
    linkedin_fetch_details: bool = True
    use_interstride: bool = False
    interstride_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_INTERSTRIDE_SEARCH_URLS))
    interstride_profile_dir: str = DEFAULT_INTERSTRIDE_PROFILE_DIR
    interstride_headless: bool = True
    interstride_max_results: int = 25
    interstride_page_timeout_seconds: int = 30
    interstride_fetch_details: bool = True
    use_ripplematch: bool = False
    ripplematch_urls: list[str] = field(default_factory=lambda: list(DEFAULT_RIPPLEMATCH_URLS))
    ripplematch_profile_dir: str = DEFAULT_RIPPLEMATCH_PROFILE_DIR
    ripplematch_headless: bool = True
    ripplematch_max_results: int = 25
    ripplematch_page_timeout_seconds: int = 30
    ripplematch_fetch_details: bool = True
    use_apple: bool = False
    apple_queries: list[str] = field(default_factory=lambda: list(DEFAULT_APPLE_QUERIES))
    apple_max_results: int = 25
    apple_headless: bool = True
    apple_page_timeout_seconds: int = 30
    use_hiring_cafe: bool = False
    hiring_cafe_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_HIRING_CAFE_SEARCH_URLS))
    hiring_cafe_max_results: int = 20
    handshake_recent_pages: int = 10
    handshake_use_keyword_supplemental: bool = False
    handshake_direct_job_urls: list[str] = field(default_factory=list)
    handshake_recall_queries: list[str] = field(default_factory=lambda: list(DEFAULT_HANDSHAKE_RECALL_QUERIES))
    github_repo_headless: bool = True
    github_repo_browser_fallback: bool = True
    github_repo_page_timeout_seconds: int = 15
    browser_backend: str = "playwright"
    job_target_type: str = "all"
    use_github_new_grad_repos: bool = True
    github_new_grad_repo_readmes: list[str] = field(default_factory=lambda: list(DEFAULT_GITHUB_NEW_GRAD_READMES))
    linkedin_full_time_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_LINKEDIN_FULL_TIME_SEARCH_URLS))
    handshake_full_time_recall_queries: list[str] = field(default_factory=lambda: list(DEFAULT_HANDSHAKE_FULL_TIME_RECALL_QUERIES))
    apple_full_time_queries: list[str] = field(default_factory=lambda: list(DEFAULT_APPLE_FULL_TIME_QUERIES))
    hiring_cafe_full_time_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_HIRING_CAFE_FULL_TIME_SEARCH_URLS))
    management_title_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_MANAGEMENT_TITLE_PATTERNS))
    use_workatastartup: bool = False
    workatastartup_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_WORKATASTARTUP_SEARCH_URLS))
    workatastartup_max_results: int = 50
    workatastartup_fetch_details: bool = True
    use_vc_boards: bool = False
    vc_board_urls: list[str] = field(default_factory=lambda: list(DEFAULT_VC_BOARD_URLS))
    vc_boards_max_results: int = 25
    use_builtin: bool = False
    builtin_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_BUILTIN_SEARCH_URLS))
    builtin_max_results: int = 20
    use_wellfound: bool = False
    wellfound_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_WELLFOUND_SEARCH_URLS))
    wellfound_profile_dir: str = DEFAULT_WELLFOUND_PROFILE_DIR
    wellfound_headless: bool = True
    wellfound_max_results: int = 25
    wellfound_page_timeout_seconds: int = 30
    use_jackandjill: bool = False
    jackandjill_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_JACKANDJILL_SEARCH_URLS))
    jackandjill_profile_dir: str = DEFAULT_JACKANDJILL_PROFILE_DIR
    jackandjill_headless: bool = True
    jackandjill_max_results: int = 150
    jackandjill_page_timeout_seconds: int = 30
    use_waymo: bool = False
    waymo_search_urls: list[str] = field(default_factory=lambda: list(DEFAULT_WAYMO_SEARCH_URLS))
    waymo_headless: bool = True
    waymo_max_pages: int = 5
    waymo_max_results: int = 100
    waymo_page_timeout_seconds: int = 30
    waymo_fetch_details: bool = True


DEFAULT_DB_PATH = "job_hunter.db"


def _load_dotenv_file(path_value: str = ".env") -> None:
    path = Path(path_value).expanduser()
    if not path.exists() or not path.is_file():
        return

    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key or key in os.environ:
                continue
            parsed = value.strip()
            if parsed:
                try:
                    parsed = shlex.split(parsed, comments=False)[0]
                except ValueError:
                    parsed = parsed.strip("\"'")
            os.environ[key] = parsed


def load_settings(*, load_dotenv: bool = False, dotenv_path: str = ".env") -> Settings:
    if load_dotenv:
        _load_dotenv_file(dotenv_path)
    greenhouse_token_file = os.getenv("JOB_HUNTER_GREENHOUSE_TOKEN_FILE", DEFAULT_GREENHOUSE_TOKEN_FILE)
    lever_token_file = os.getenv("JOB_HUNTER_LEVER_TOKEN_FILE", DEFAULT_LEVER_TOKEN_FILE)
    rss_feed_file = os.getenv("JOB_HUNTER_RSS_FEED_FILE", DEFAULT_RSS_FEED_FILE)
    linkedin_search_urls = _env_csv("JOB_HUNTER_LINKEDIN_SEARCH_URLS", [])
    interstride_search_urls = _env_csv("JOB_HUNTER_INTERSTRIDE_SEARCH_URLS", DEFAULT_INTERSTRIDE_SEARCH_URLS)
    ripplematch_urls = _env_csv("JOB_HUNTER_RIPPLEMATCH_URLS", DEFAULT_RIPPLEMATCH_URLS)
    apple_queries = _env_csv("JOB_HUNTER_APPLE_QUERIES", DEFAULT_APPLE_QUERIES)
    greenhouse_quarantine_file = os.getenv(
        "JOB_HUNTER_GREENHOUSE_QUARANTINE_FILE",
        _derive_quarantine_file(greenhouse_token_file, DEFAULT_GREENHOUSE_TOKEN_FILE),
    )
    lever_quarantine_file = os.getenv(
        "JOB_HUNTER_LEVER_QUARANTINE_FILE",
        _derive_quarantine_file(lever_token_file, DEFAULT_LEVER_TOKEN_FILE),
    )
    rss_quarantine_file = os.getenv(
        "JOB_HUNTER_RSS_QUARANTINE_FILE",
        _derive_quarantine_file(rss_feed_file, DEFAULT_RSS_FEED_FILE),
    )

    greenhouse_boards = _merge_unique(
        _read_list_file(greenhouse_token_file),
        _env_csv("JOB_HUNTER_GREENHOUSE_BOARDS", DEFAULT_GREENHOUSE_BOARDS),
    )
    lever_companies = _merge_unique(
        _read_list_file(lever_token_file),
        _env_csv("JOB_HUNTER_LEVER_COMPANIES", DEFAULT_LEVER_COMPANIES),
    )
    rss_feeds = _merge_unique(
        _read_list_file(rss_feed_file),
        _env_csv("JOB_HUNTER_RSS_FEEDS", DEFAULT_RSS_FEEDS),
    )
    github_repo_readmes = _env_csv("JOB_HUNTER_GITHUB_REPO_READMES", DEFAULT_GITHUB_REPO_READMES)
    ashby_boards = _env_csv("JOB_HUNTER_ASHBY_BOARDS", DEFAULT_ASHBY_BOARDS)
    handshake_search_urls = _env_csv("JOB_HUNTER_HANDSHAKE_SEARCH_URLS", [])
    handshake_recall_queries = _env_csv("JOB_HUNTER_HANDSHAKE_RECALL_QUERIES", DEFAULT_HANDSHAKE_RECALL_QUERIES)
    handshake_search_urls = _add_handshake_recall_queries(handshake_search_urls, handshake_recall_queries)
    handshake_direct_job_urls = _env_csv("JOB_HUNTER_HANDSHAKE_DIRECT_JOB_URLS", [])
    hiring_cafe_search_urls = _env_csv("JOB_HUNTER_HIRING_CAFE_SEARCH_URLS", DEFAULT_HIRING_CAFE_SEARCH_URLS)

    return Settings(
        db_path=os.getenv("JOB_HUNTER_DB_PATH", DEFAULT_DB_PATH),
        poll_interval_minutes=_env_int("JOB_HUNTER_POLL_INTERVAL_MINUTES", 15),
        request_timeout_seconds=_env_int("JOB_HUNTER_REQUEST_TIMEOUT_SECONDS", 20),
        use_arbeitnow=_env_bool("JOB_HUNTER_SOURCE_ARBEITNOW", False),
        use_remotive=_env_bool("JOB_HUNTER_SOURCE_REMOTIVE", True),
        use_themuse=_env_bool("JOB_HUNTER_SOURCE_THEMUSE", True),
        use_greenhouse=_env_bool("JOB_HUNTER_SOURCE_GREENHOUSE", True),
        use_lever=_env_bool("JOB_HUNTER_SOURCE_LEVER", True),
        use_rss=_env_bool("JOB_HUNTER_SOURCE_RSS", True),
        use_github_repos=_env_bool("JOB_HUNTER_SOURCE_GITHUB_REPOS", False),
        use_ashby=_env_bool("JOB_HUNTER_SOURCE_ASHBY", True),
        use_handshake=_env_bool("JOB_HUNTER_SOURCE_HANDSHAKE", False),
        use_usajobs=_env_bool("JOB_HUNTER_SOURCE_USAJOBS", False),
        use_adzuna=_env_bool("JOB_HUNTER_SOURCE_ADZUNA", False),
        min_relevance_score=_env_float("JOB_HUNTER_MIN_RELEVANCE_SCORE", 3.0),
        min_eligibility_confidence=_env_float("JOB_HUNTER_MIN_ELIGIBILITY_CONFIDENCE", 0.4),
        notify_on_ambiguous_eligibility=_env_bool("JOB_HUNTER_NOTIFY_AMBIGUOUS", True),
        max_posting_age_days=_env_int("JOB_HUNTER_MAX_POSTING_AGE_DAYS", 7),
        telegram_bot_token=os.getenv("JOB_HUNTER_TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=os.getenv("JOB_HUNTER_TELEGRAM_CHAT_ID"),
        themuse_pages=_env_int("JOB_HUNTER_THEMUSE_PAGES", 2),
        greenhouse_boards=greenhouse_boards,
        lever_companies=lever_companies,
        rss_feeds=rss_feeds,
        github_repo_readmes=github_repo_readmes,
        ashby_boards=ashby_boards,
        handshake_search_urls=handshake_search_urls,
        company_blacklist_patterns=_env_csv("JOB_HUNTER_COMPANY_BLACKLIST_PATTERNS", DEFAULT_COMPANY_BLACKLIST_PATTERNS),
        title_blacklist_patterns=_env_csv("JOB_HUNTER_TITLE_BLACKLIST_PATTERNS", DEFAULT_TITLE_BLACKLIST_PATTERNS),
        data_role_title_patterns=_env_csv("JOB_HUNTER_DATA_ROLE_TITLE_PATTERNS", DEFAULT_DATA_ROLE_TITLE_PATTERNS),
        non_data_title_patterns=_env_csv("JOB_HUNTER_NON_DATA_TITLE_PATTERNS", DEFAULT_NON_DATA_TITLE_PATTERNS),
        policy_reject_patterns=_env_csv("JOB_HUNTER_POLICY_REJECT_PATTERNS", DEFAULT_POLICY_REJECT_PATTERNS),
        min_data_signal_count=_env_int("JOB_HUNTER_MIN_DATA_SIGNAL_COUNT", 2),
        greenhouse_token_file=greenhouse_token_file,
        lever_token_file=lever_token_file,
        rss_feed_file=rss_feed_file,
        greenhouse_quarantine_file=greenhouse_quarantine_file,
        lever_quarantine_file=lever_quarantine_file,
        rss_quarantine_file=rss_quarantine_file,
        source_failure_quarantine_threshold=_env_int("JOB_HUNTER_SOURCE_FAILURE_QUARANTINE_THRESHOLD", 2),
        source_restore_success_threshold=_env_int("JOB_HUNTER_SOURCE_RESTORE_SUCCESS_THRESHOLD", 2),
        source_probe_limit_per_run=_env_int("JOB_HUNTER_SOURCE_PROBE_LIMIT_PER_RUN", 5),
        handshake_profile_dir=os.getenv("JOB_HUNTER_HANDSHAKE_PROFILE_DIR", DEFAULT_HANDSHAKE_PROFILE_DIR),
        handshake_headless=_env_bool("JOB_HUNTER_HANDSHAKE_HEADLESS", True),
        handshake_max_results=_env_int("JOB_HUNTER_HANDSHAKE_MAX_RESULTS", 25),
        handshake_page_timeout_seconds=_env_int("JOB_HUNTER_HANDSHAKE_PAGE_TIMEOUT_SECONDS", 30),
        handshake_fetch_details=_env_bool("JOB_HUNTER_HANDSHAKE_FETCH_DETAILS", True),
        usajobs_user_agent=os.getenv("JOB_HUNTER_USAJOBS_USER_AGENT"),
        usajobs_auth_key=os.getenv("JOB_HUNTER_USAJOBS_AUTH_KEY"),
        usajobs_results_per_page=_env_int("JOB_HUNTER_USAJOBS_RESULTS_PER_PAGE", 250),
        adzuna_app_id=os.getenv("JOB_HUNTER_ADZUNA_APP_ID"),
        adzuna_app_key=os.getenv("JOB_HUNTER_ADZUNA_APP_KEY"),
        adzuna_country=os.getenv("JOB_HUNTER_ADZUNA_COUNTRY", "us"),
        adzuna_pages=_env_int("JOB_HUNTER_ADZUNA_PAGES", 2),
        tailoring_profile_root=os.getenv("JOB_HUNTER_TAILORING_PROFILE_ROOT", "profiles"),
        tailoring_output_root=os.getenv("JOB_HUNTER_TAILORING_OUTPUT_ROOT", "artifacts/tailoring"),
        tailoring_provider=os.getenv("JOB_HUNTER_TAILORING_PROVIDER", "anthropic"),
        tailoring_anthropic_model=os.getenv("JOB_HUNTER_TAILORING_ANTHROPIC_MODEL"),
        tailoring_batch_default_limit=_env_int("JOB_HUNTER_TAILORING_BATCH_DEFAULT_LIMIT", 10),
        apply_provider=os.getenv("JOB_HUNTER_APPLY_PROVIDER", "anthropic"),
        apply_anthropic_model=os.getenv("JOB_HUNTER_APPLY_ANTHROPIC_MODEL"),
        apply_browser_profile_dir=os.getenv("JOB_HUNTER_APPLY_BROWSER_PROFILE_DIR", ".job-apply-profile"),
        eightfold_profile_dir=os.getenv("JOB_HUNTER_EIGHTFOLD_PROFILE_DIR", DEFAULT_EIGHTFOLD_PROFILE_DIR),
        apply_headless=_env_bool("JOB_HUNTER_APPLY_HEADLESS", True),
        apply_page_timeout_seconds=_env_int("JOB_HUNTER_APPLY_PAGE_TIMEOUT_SECONDS", 30),
        apply_batch_default_limit=_env_int("JOB_HUNTER_APPLY_BATCH_DEFAULT_LIMIT", 5),
        apply_output_root=os.getenv("JOB_HUNTER_APPLY_OUTPUT_ROOT", "artifacts/applications"),
        apply_gmail_verification_enabled=_env_bool("JOB_HUNTER_APPLY_GMAIL_VERIFICATION_ENABLED", False),
        apply_gmail_access_token=os.getenv("JOB_HUNTER_APPLY_GMAIL_ACCESS_TOKEN"),
        apply_gmail_refresh_token=os.getenv("JOB_HUNTER_APPLY_GMAIL_REFRESH_TOKEN"),
        apply_gmail_client_id=os.getenv("JOB_HUNTER_APPLY_GMAIL_CLIENT_ID"),
        apply_gmail_client_secret=os.getenv("JOB_HUNTER_APPLY_GMAIL_CLIENT_SECRET"),
        apply_gmail_poll_timeout_seconds=_env_int("JOB_HUNTER_APPLY_GMAIL_POLL_TIMEOUT_SECONDS", 120),
        apply_gmail_poll_interval_seconds=_env_int("JOB_HUNTER_APPLY_GMAIL_POLL_INTERVAL_SECONDS", 5),
        apply_gmail_sender_filter=os.getenv("JOB_HUNTER_APPLY_GMAIL_SENDER_FILTER", "greenhouse"),
        apply_default_account_password=os.getenv("JOB_HUNTER_APPLY_DEFAULT_ACCOUNT_PASSWORD"),
        use_linkedin=_env_bool("JOB_HUNTER_SOURCE_LINKEDIN", False),
        linkedin_search_urls=linkedin_search_urls,
        linkedin_profile_dir=os.getenv("JOB_HUNTER_LINKEDIN_PROFILE_DIR", DEFAULT_LINKEDIN_PROFILE_DIR),
        linkedin_headless=_env_bool("JOB_HUNTER_LINKEDIN_HEADLESS", True),
        linkedin_max_results=_env_int("JOB_HUNTER_LINKEDIN_MAX_RESULTS", 25),
        linkedin_page_timeout_seconds=_env_int("JOB_HUNTER_LINKEDIN_PAGE_TIMEOUT_SECONDS", 30),
        linkedin_fetch_details=_env_bool("JOB_HUNTER_LINKEDIN_FETCH_DETAILS", True),
        use_interstride=_env_bool("JOB_HUNTER_SOURCE_INTERSTRIDE", False),
        interstride_search_urls=interstride_search_urls,
        interstride_profile_dir=os.getenv("JOB_HUNTER_INTERSTRIDE_PROFILE_DIR", DEFAULT_INTERSTRIDE_PROFILE_DIR),
        interstride_headless=_env_bool("JOB_HUNTER_INTERSTRIDE_HEADLESS", True),
        interstride_max_results=_env_int("JOB_HUNTER_INTERSTRIDE_MAX_RESULTS", 25),
        interstride_page_timeout_seconds=_env_int("JOB_HUNTER_INTERSTRIDE_PAGE_TIMEOUT_SECONDS", 30),
        interstride_fetch_details=_env_bool("JOB_HUNTER_INTERSTRIDE_FETCH_DETAILS", True),
        use_ripplematch=_env_bool("JOB_HUNTER_SOURCE_RIPPLEMATCH", False),
        ripplematch_urls=ripplematch_urls,
        ripplematch_profile_dir=os.getenv("JOB_HUNTER_RIPPLEMATCH_PROFILE_DIR", DEFAULT_RIPPLEMATCH_PROFILE_DIR),
        ripplematch_headless=_env_bool("JOB_HUNTER_RIPPLEMATCH_HEADLESS", True),
        ripplematch_max_results=_env_int("JOB_HUNTER_RIPPLEMATCH_MAX_RESULTS", 25),
        ripplematch_page_timeout_seconds=_env_int("JOB_HUNTER_RIPPLEMATCH_PAGE_TIMEOUT_SECONDS", 30),
        ripplematch_fetch_details=_env_bool("JOB_HUNTER_RIPPLEMATCH_FETCH_DETAILS", True),
        use_apple=_env_bool("JOB_HUNTER_SOURCE_APPLE", False),
        apple_queries=apple_queries,
        apple_max_results=_env_int("JOB_HUNTER_APPLE_MAX_RESULTS", 25),
        apple_headless=_env_bool("JOB_HUNTER_APPLE_HEADLESS", True),
        apple_page_timeout_seconds=_env_int("JOB_HUNTER_APPLE_PAGE_TIMEOUT_SECONDS", 30),
        use_hiring_cafe=_env_bool("JOB_HUNTER_SOURCE_HIRING_CAFE", False),
        hiring_cafe_search_urls=hiring_cafe_search_urls,
        hiring_cafe_max_results=_env_int("JOB_HUNTER_HIRING_CAFE_MAX_RESULTS", 20),
        handshake_recent_pages=_env_int("JOB_HUNTER_HANDSHAKE_RECENT_PAGES", 10),
        handshake_use_keyword_supplemental=_env_bool("JOB_HUNTER_HANDSHAKE_USE_KEYWORD_SUPPLEMENTAL", False),
        handshake_direct_job_urls=handshake_direct_job_urls,
        handshake_recall_queries=handshake_recall_queries,
        github_repo_headless=_env_bool("JOB_HUNTER_GITHUB_REPO_HEADLESS", True),
        github_repo_browser_fallback=_env_bool("JOB_HUNTER_GITHUB_REPO_BROWSER_FALLBACK", True),
        github_repo_page_timeout_seconds=_env_int("JOB_HUNTER_GITHUB_REPO_PAGE_TIMEOUT_SECONDS", 15),
        browser_backend=os.getenv("JOB_HUNTER_BROWSER_BACKEND", "playwright"),
        job_target_type=os.getenv("JOB_HUNTER_JOB_TARGET_TYPE", "all").strip().lower(),
        use_github_new_grad_repos=_env_bool("JOB_HUNTER_SOURCE_GITHUB_NEW_GRAD_REPOS", True),
        github_new_grad_repo_readmes=_env_csv("JOB_HUNTER_GITHUB_NEW_GRAD_REPO_README", DEFAULT_GITHUB_NEW_GRAD_READMES),
        linkedin_full_time_search_urls=_env_csv("JOB_HUNTER_LINKEDIN_FULL_TIME_SEARCH_URLS", DEFAULT_LINKEDIN_FULL_TIME_SEARCH_URLS),
        handshake_full_time_recall_queries=_env_csv("JOB_HUNTER_HANDSHAKE_FULL_TIME_RECALL_QUERIES", DEFAULT_HANDSHAKE_FULL_TIME_RECALL_QUERIES),
        apple_full_time_queries=_env_csv("JOB_HUNTER_APPLE_FULL_TIME_QUERIES", DEFAULT_APPLE_FULL_TIME_QUERIES),
        hiring_cafe_full_time_search_urls=_env_csv("JOB_HUNTER_HIRING_CAFE_FULL_TIME_SEARCH_URLS", DEFAULT_HIRING_CAFE_FULL_TIME_SEARCH_URLS),
        management_title_patterns=_env_csv("JOB_HUNTER_MANAGEMENT_TITLE_PATTERNS", DEFAULT_MANAGEMENT_TITLE_PATTERNS),
        use_workatastartup=_env_bool("JOB_HUNTER_SOURCE_WORKATASTARTUP", False),
        workatastartup_search_urls=_env_csv("JOB_HUNTER_WORKATASTARTUP_SEARCH_URLS", DEFAULT_WORKATASTARTUP_SEARCH_URLS),
        workatastartup_max_results=_env_int("JOB_HUNTER_WORKATASTARTUP_MAX_RESULTS", 50),
        workatastartup_fetch_details=_env_bool("JOB_HUNTER_WORKATASTARTUP_FETCH_DETAILS", True),
        use_vc_boards=_env_bool("JOB_HUNTER_SOURCE_VC_BOARDS", False),
        vc_board_urls=_env_csv("JOB_HUNTER_VC_BOARD_URLS", DEFAULT_VC_BOARD_URLS),
        vc_boards_max_results=_env_int("JOB_HUNTER_VC_BOARDS_MAX_RESULTS", 25),
        use_builtin=_env_bool("JOB_HUNTER_SOURCE_BUILTIN", False),
        builtin_search_urls=_env_csv("JOB_HUNTER_BUILTIN_SEARCH_URLS", DEFAULT_BUILTIN_SEARCH_URLS),
        builtin_max_results=_env_int("JOB_HUNTER_BUILTIN_MAX_RESULTS", 20),
        use_wellfound=_env_bool("JOB_HUNTER_SOURCE_WELLFOUND", False),
        wellfound_search_urls=_env_csv("JOB_HUNTER_WELLFOUND_SEARCH_URLS", DEFAULT_WELLFOUND_SEARCH_URLS),
        wellfound_profile_dir=os.getenv("JOB_HUNTER_WELLFOUND_PROFILE_DIR", DEFAULT_WELLFOUND_PROFILE_DIR),
        wellfound_headless=_env_bool("JOB_HUNTER_WELLFOUND_HEADLESS", True),
        wellfound_max_results=_env_int("JOB_HUNTER_WELLFOUND_MAX_RESULTS", 25),
        wellfound_page_timeout_seconds=_env_int("JOB_HUNTER_WELLFOUND_PAGE_TIMEOUT_SECONDS", 30),
        use_jackandjill=_env_bool("JOB_HUNTER_SOURCE_JACKANDJILL", False),
        jackandjill_search_urls=_env_csv("JOB_HUNTER_JACKANDJILL_SEARCH_URLS", DEFAULT_JACKANDJILL_SEARCH_URLS),
        jackandjill_profile_dir=os.getenv("JOB_HUNTER_JACKANDJILL_PROFILE_DIR", DEFAULT_JACKANDJILL_PROFILE_DIR),
        jackandjill_headless=_env_bool("JOB_HUNTER_JACKANDJILL_HEADLESS", True),
        jackandjill_max_results=_env_int("JOB_HUNTER_JACKANDJILL_MAX_RESULTS", 150),
        jackandjill_page_timeout_seconds=_env_int("JOB_HUNTER_JACKANDJILL_PAGE_TIMEOUT_SECONDS", 30),
        use_waymo=_env_bool("JOB_HUNTER_SOURCE_WAYMO", False),
        waymo_search_urls=_env_csv("JOB_HUNTER_WAYMO_SEARCH_URLS", DEFAULT_WAYMO_SEARCH_URLS),
        waymo_headless=_env_bool("JOB_HUNTER_WAYMO_HEADLESS", True),
        waymo_max_pages=_env_int("JOB_HUNTER_WAYMO_MAX_PAGES", 5),
        waymo_max_results=_env_int("JOB_HUNTER_WAYMO_MAX_RESULTS", 100),
        waymo_page_timeout_seconds=_env_int("JOB_HUNTER_WAYMO_PAGE_TIMEOUT_SECONDS", 30),
        waymo_fetch_details=_env_bool("JOB_HUNTER_WAYMO_FETCH_DETAILS", True),
    )
