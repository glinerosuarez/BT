from __future__ import annotations

import argparse
from pathlib import Path

from job_hunter.browser_api import load_browser_api, wait_for_manual_login
from job_hunter.config import load_settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Open a persistent Jack & Jill browser session for login")
    parser.add_argument(
        "--url",
        default="https://app.jackandjill.ai/sign-in",
        help="URL to open for login bootstrap",
    )
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    profile_path = Path(settings.jackandjill_profile_dir).expanduser()
    profile_path.mkdir(parents=True, exist_ok=True)

    with load_browser_api(settings.browser_backend).sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_path),
            channel="chrome",
            headless=False,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded")
            print(f"Jack & Jill browser opened with profile: {profile_path}")
            wait_for_manual_login(context, "Jack & Jill")
            return 0
        finally:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
