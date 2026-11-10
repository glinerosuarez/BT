from __future__ import annotations

import argparse
import json
from pathlib import Path
import urllib.error
import urllib.request

from job_hunter.browser_api import load_browser_api
from job_hunter.config import load_settings


def verify_token_via_api(token: str) -> tuple[bool, str, int]:
    endpoint = "https://web.production.interstride.com/api/v1/jobs/search"
    payload = json.dumps({
        "sort": "date",
        "job_region": "us",
        "country": "us",
        "visa": "all_sponsored_companies",
        "job_type": ["internship"],
        "job_search_type": "approx",
        "page": 1,
    }).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json;charset=utf-8",
            "Authorization": token,
            "User-Agent": "Mozilla/5.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        jobs = data.get("data", {}).get("jobs", [])
        return True, "Token verified successfully.", len(jobs)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
            err = body.get("errors") or body.get("error") or f"HTTP {exc.code}"
        except Exception:
            err = f"HTTP {exc.code}"
        return False, f"API verification failed: {err}", 0
    except Exception as exc:
        return False, f"API verification error: {exc}", 0


def save_token_to_profile(profile_path: Path, token: str, settings) -> None:
    profile_path.mkdir(parents=True, exist_ok=True)
    with load_browser_api(settings.browser_backend).sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_path),
            channel="chrome",
            headless=True,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://student.interstride.com/", wait_until="domcontentloaded")
            page.evaluate("(t) => { localStorage.setItem('authToken', t); }", token)
        finally:
            context.close()


def verify_interstride_session(page) -> tuple[bool, str]:
    verify_js = """async () => {
      try {
        let token = localStorage.getItem('authToken');
        let userInfo = null;
        const raw = localStorage.getItem('persist:interstride_student');
        if (raw) {
          try {
            const parsed = JSON.parse(raw);
            const userStore = JSON.parse(parsed.userStore || '{}');
            const user = userStore?.users || userStore?.users_local;
            if (user) {
              token = token || user.authentication_token;
              userInfo = {
                email: user.email || user.school_user_email || '',
                school: user.school_name || '',
                expires: user.auth_token_expiration || '',
              };
            }
          } catch (e) {}
        }
        if (!token) {
          return { ok: false, error: 'No authentication token found in browser storage. Make sure you are fully logged in.' };
        }
        try { localStorage.setItem('authToken', token); } catch (e) {}

        const res = await fetch('https://web.production.interstride.com/api/v1/jobs/search', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json;charset=utf-8',
            'Authorization': token
          },
          body: JSON.stringify({
            sort: 'date',
            job_region: 'us',
            country: 'us',
            visa: 'all_sponsored_companies',
            job_type: ['internship'],
            job_search_type: 'approx',
            page: 1
          })
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 200) {
          return {
            ok: true,
            email: userInfo?.email || '',
            school: userInfo?.school || '',
            jobs_count: data?.data?.jobs ? data.data.jobs.length : 0,
          };
        }
        const errMsg = data?.errors || data?.error || ('HTTP ' + res.status);
        return { ok: false, error: 'Interstride API returned: ' + errMsg };
      } catch (err) {
        return { ok: false, error: String(err) };
      }
    }"""
    try:
        res = page.evaluate(verify_js)
    except Exception as exc:
        return False, f"Failed to execute verification script: {exc}"

    if not isinstance(res, dict):
        return False, "Unexpected response from verification script."

    if res.get("ok"):
        email = res.get("email") or "unknown"
        school = res.get("school") or "unknown"
        jobs_count = res.get("jobs_count", 0)
        return True, f"Authenticated as {email} ({school}). Test query returned {jobs_count} jobs."
    return False, str(res.get("error") or "Unknown error")


def main() -> int:
    parser = argparse.ArgumentParser(description="Open a persistent Interstride browser session for login")
    parser.add_argument("--url", default="https://student.interstride.com/login", help="URL to open for login bootstrap")
    parser.add_argument("--token", help="Directly set an authentication token extracted from your normal browser")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    profile_path = Path(settings.interstride_profile_dir).expanduser()
    profile_path.mkdir(parents=True, exist_ok=True)

    if args.token:
        token = args.token.strip().strip('"').strip("'")
        ok, msg, jobs_count = verify_token_via_api(token)
        if not ok:
            print(f"[ERROR] {msg}")
            return 1
        save_token_to_profile(profile_path, token, settings)
        print(f"[SUCCESS] {msg} ({jobs_count} test jobs verified)")
        print(f"Token saved to profile: {profile_path}")
        return 0

    with load_browser_api(settings.browser_backend).sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_path),
            channel="chrome",
            headless=False,
            ignore_default_args=["--enable-automation"],
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded")
            print("=" * 72)
            print("Interstride Login Bootstrap")
            print(f"Profile: {profile_path}")
            print(f"URL: {args.url}")
            print("=" * 72)
            print("OPTION 1 (In the Chrome window that just opened):")
            print("  1. Enter your university email in the browser window.")
            print("  2. Complete SSO and Duo 2FA when prompted.")
            print("  3. Reach the Interstride student dashboard.")
            print("  4. Return here and press Enter to verify.")
            print()
            print("OPTION 2 (If Duo/USC SSO gets stuck in the automated window):")
            print("  1. In your regular Chrome browser, open https://student.interstride.com and log in.")
            print("  2. Press Cmd+Option+J (or F12) to open the DevTools Console.")
            print("  3. Run this one-liner to copy your auth token:")
            print("     copy(localStorage.getItem('authToken') || JSON.parse(JSON.parse(localStorage.getItem('persist:interstride_student')||'{}').userStore||'{}')?.users?.authentication_token)")
            print("  4. In this terminal, type 'p' and press Enter to paste the token.")
            print("=" * 72)

            while True:
                choice = input("\nPress Enter to verify session, or type 'p' to paste token, or Ctrl+C to cancel: ").strip()
                if choice.lower() == "p":
                    token_input = input("Paste your token here: ").strip().strip('"').strip("'")
                    if not token_input:
                        print("No token provided.")
                        continue
                    ok, msg, jobs_count = verify_token_via_api(token_input)
                    if ok:
                        page.evaluate("(t) => { localStorage.setItem('authToken', t); }", token_input)
                        print(f"\n[SUCCESS] {msg} ({jobs_count} test jobs verified)")
                        print(f"Session saved to {profile_path}.")
                        return 0
                    else:
                        print(f"\n[WARNING] {msg}")
                        continue

                success, msg = verify_interstride_session(page)
                if success:
                    print(f"\n[SUCCESS] {msg}")
                    print(f"Session saved to {profile_path}.")
                    return 0
                else:
                    print(f"\n[WARNING] {msg}")
                    try:
                        retry = input("Would you like to retry verification? [y/N]: ").strip().lower()
                    except EOFError:
                        return 1
                    if retry != "y":
                        return 1
        finally:
            context.close()


if __name__ == "__main__":
    raise SystemExit(main())
