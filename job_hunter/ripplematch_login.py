from __future__ import annotations

import argparse
from pathlib import Path

from job_hunter.browser_api import load_browser_api
from job_hunter.config import load_settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Open a persistent RippleMatch browser session for login")
    parser.add_argument(
        "--url",
        default="https://app.ripplematch.com/v2/student/recommendations/role/43258c3e",
        help="URL to open for login bootstrap",
    )
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    profile_path = Path(settings.ripplematch_profile_dir).expanduser()
    profile_path.mkdir(parents=True, exist_ok=True)
    with load_browser_api(settings.browser_backend).sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(str(profile_path), channel="chrome", headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded")
            print(f"RippleMatch browser opened with profile: {profile_path}")
            print("Log in to RippleMatch in that window, then return here and press Enter (or close the browser window).")
            try:
                input()
            except EOFError:
                print("No interactive terminal input detected.")
                print("Please log in to RippleMatch in the browser window. When finished, simply close the browser window.")
                while context.pages:
                    try:
                        context.pages[0].wait_for_timeout(1000)
                    except Exception:
                        break
            return 0
        finally:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
