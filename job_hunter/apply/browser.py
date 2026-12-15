from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from job_hunter.browser_api import load_browser_api
from job_hunter.config import Settings

_DEFAULT_CHROME_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)


class BrowserProfileInUseError(RuntimeError):
    """Raised when a live Chromium instance owns an application profile."""


class BrowserPage(Protocol):
    url: str

    def goto(self, url: str, *, wait_until: str = "domcontentloaded") -> None: ...

    def screenshot(self, *, path: str, full_page: bool = True) -> None: ...

    def content(self) -> str: ...


class BrowserSession(Protocol):
    def new_page(self) -> BrowserPage: ...

    def close(self) -> None: ...


class PlaywrightBrowserSession:
    def __init__(self, context) -> None:
        self._context = context
        self._closed = False

    def new_page(self):
        if hasattr(self._context, "pages") and self._context.pages:
            return self._context.pages[0]
        return self._context.new_page()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._context.close()


class AttachedBrowserSession:
    """A browser session controlled through an existing local CDP endpoint."""

    def __init__(self, context) -> None:
        self._context = context

    def new_page(self):
        if hasattr(self._context, "pages") and self._context.pages:
            for p in self._context.pages:
                url = str(getattr(p, "url", "") or "")
                if url.startswith("http://") or url.startswith("https://"):
                    return p
            return self._context.pages[0]
        return self._context.new_page()

    def close(self) -> None:
        # The user owns this browser process; only detach Playwright from it.
        return None



class BrowserManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def open(self, *, adapter_name: str, headless: bool | None = None) -> BrowserSession:
        browser_api = load_browser_api(self.settings.browser_backend)
        playwright = browser_api.sync_playwright().start()
        cdp_url = os.getenv("JOB_HUNTER_APPLY_CDP_URL", "").strip()
        if cdp_url:
            browser = playwright.chromium.connect_over_cdp(cdp_url)
            if not browser.contexts:
                playwright.stop()
                raise RuntimeError(f"No browser context is available at {cdp_url}.")
            context = browser.contexts[0]
            context.set_default_timeout(self.settings.apply_page_timeout_seconds * 1000)
            session = AttachedBrowserSession(context)

            def _close_attached() -> None:
                playwright.stop()

            session.close = _close_attached  # type: ignore[method-assign]
            return session

        profile_dir = self._profile_dir(adapter_name)
        profile_dir.mkdir(parents=True, exist_ok=True)
        temp_profile_dir: Path | None = None
        try:
            context = self._launch_context(playwright, profile_dir, headless=headless)
        except Exception as exc:
            if self._is_profile_lock_error(exc):
                if self._profile_is_in_use(profile_dir):
                    playwright.stop()
                    raise BrowserProfileInUseError(
                        f"Browser profile is already in use: {profile_dir}. "
                        "Close the existing Job Hunter browser window before retrying."
                    ) from exc
                self._clear_singleton_artifacts(profile_dir)
                try:
                    context = self._launch_context(playwright, profile_dir, headless=headless)
                except Exception:
                    playwright.stop()
                    raise
            elif adapter_name not in {"handshake", "handshake_fellow"}:
                playwright.stop()
                raise
            else:
                temp_profile_dir = Path(tempfile.mkdtemp(prefix="job-hunter-handshake-", dir="/tmp"))
                self._clone_profile_dir(profile_dir, temp_profile_dir)
                try:
                    context = self._launch_context(playwright, temp_profile_dir, headless=headless)
                except Exception:
                    playwright.stop()
                    raise
        context.set_default_timeout(self.settings.apply_page_timeout_seconds * 1000)
        context.add_init_script(
            """
            Object.defineProperty(navigator, 'language', { get: () => 'en-US' });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
            """
        )
        session = PlaywrightBrowserSession(context)
        original_close = session.close

        def _close() -> None:
            try:
                original_close()
            finally:
                if temp_profile_dir is not None:
                    shutil.rmtree(temp_profile_dir, ignore_errors=True)
                playwright.stop()

        session.close = _close  # type: ignore[method-assign]
        return session

    def _launch_context(self, playwright, profile_dir: Path, *, headless: bool | None = None):
        return playwright.chromium.launch_persistent_context(
            str(profile_dir),
            channel="chrome",
            headless=self.settings.apply_headless if headless is None else headless,
            user_agent=_DEFAULT_CHROME_USER_AGENT,
            ignore_default_args=["--no-sandbox"],
            args=[
                "--lang=en-US",
                "--disable-translate",
                "--disable-features=Translate,TranslateUI",
                "--translate-script-url=",
            ],
            locale="en-US",
            timezone_id="America/Bogota",
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
        )

    def _clone_profile_dir(self, source: Path, destination: Path) -> None:
        for child in source.iterdir():
            target = destination / child.name
            if child.is_dir():
                shutil.copytree(child, target, dirs_exist_ok=True)
            elif child.is_file():
                shutil.copy2(child, target)

    def _profile_dir(self, adapter_name: str) -> Path:
        if adapter_name == "linkedin":
            return Path(self.settings.linkedin_profile_dir).expanduser()
        if adapter_name in {"handshake", "handshake_fellow"}:
            return Path(self.settings.handshake_profile_dir).expanduser()
        if adapter_name == "eightfold":
            return Path(self.settings.eightfold_profile_dir).expanduser()
        return Path(self.settings.apply_browser_profile_dir).expanduser()

    def _is_profile_lock_error(self, exc: Exception) -> bool:
        message = str(exc)
        return (
            "ProcessSingleton" in message
            or "SingletonLock" in message
            or "Opening in existing browser session" in message
        )

    def _profile_is_in_use(self, profile_dir: Path) -> bool:
        """Avoid removing Chromium's singleton files while a browser owns them."""
        try:
            result = subprocess.run(
                ["ps", "-axo", "pid=,command="],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            # If process inspection is unavailable, fail closed and preserve
            # the profile rather than risk corrupting an active browser.
            return True
        profile_flag = f"--user-data-dir={profile_dir}"
        return any(profile_flag in line for line in result.stdout.splitlines())

    def _clear_singleton_artifacts(self, profile_dir: Path) -> None:
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            target = profile_dir / name
            try:
                if target.is_symlink() or target.exists():
                    target.unlink()
            except FileNotFoundError:
                continue
