from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class BrowserApi:
    sync_playwright: Callable[[], Any]
    timeout_error: type[Exception]
    name: str


def normalize_browser_backend(value: str) -> str:
    backend = value.strip().lower()
    if backend in {"", "playwright"}:
        return "playwright"
    if backend == "patchright":
        return backend
    raise ValueError("Browser backend must be 'playwright' or 'patchright'.")


def load_browser_api(backend: str) -> BrowserApi:
    normalized = normalize_browser_backend(backend)
    if normalized == "playwright":
        from playwright.sync_api import TimeoutError, sync_playwright

        return BrowserApi(sync_playwright=sync_playwright, timeout_error=TimeoutError, name=normalized)

    from patchright.sync_api import TimeoutError, sync_playwright

    return BrowserApi(sync_playwright=sync_playwright, timeout_error=TimeoutError, name=normalized)


def wait_for_manual_login(context: Any, provider_name: str) -> None:
    """Wait for the user to finish manual login in an open browser context.

    Falls back to waiting for all browser pages to close when stdin is
    non-interactive (e.g., EOFError from `!` command runners).
    """
    print(
        f"Log in to {provider_name} in that window, then return here and press Enter (or close the browser window)."
    )
    try:
        input()
    except EOFError:
        print("No interactive terminal input detected.")
        print(
            f"Please log in to {provider_name} in the browser window. When finished, simply close the browser window."
        )
        while context.pages:
            try:
                context.pages[0].wait_for_timeout(1000)
            except Exception:
                break
