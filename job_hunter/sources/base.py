from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass(slots=True)
class SourceConnector:
    name: str

    def fetch(self, timeout_seconds: int) -> list[dict]:
        raise NotImplementedError

    def get_fetch_meta(self) -> dict[str, object]:
        return {}


USER_AGENT = "job-hunter/0.1 (+internship-sourcing)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
DEFAULT_BULK_SOURCE_HTTP_TIMEOUT_SECONDS = 8


def clamp_bulk_source_timeout(timeout_seconds: int, *, cap_seconds: int = DEFAULT_BULK_SOURCE_HTTP_TIMEOUT_SECONDS) -> int:
    safe_timeout = max(int(timeout_seconds), 1)
    return min(safe_timeout, cap_seconds)


def get_text(
    url: str,
    timeout_seconds: int,
    headers: dict[str, str] | None = None,
) -> str:
    """Fetch a URL and return its decoded UTF-8 response body."""
    req_headers = {"User-Agent": BROWSER_USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        return resp.read().decode("utf-8", errors="replace")


def get_json(
    url: str,
    timeout_seconds: int,
    params: dict | None = None,
    headers: dict[str, str] | None = None,
) -> dict:
    if params:
        query = urllib.parse.urlencode(params)
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}{query}"

    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        payload = resp.read().decode("utf-8")
    return json.loads(payload)
