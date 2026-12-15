import os
import sys
import time
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.apply.browser import BrowserManager

def run_meta_apply(headless: bool = False):
    settings = load_settings(load_dotenv=True)
    bm = BrowserManager(settings)
    session = bm.open(adapter_name="default", headless=headless)
    output_dir = Path("artifacts/applications/data_eng_fulltime/657")
    output_dir.mkdir(parents=True, exist_ok=True)
    
    try:
        page = session.new_page()
        print("Navigating to Meta Careers application form...")
        page.goto("https://www.metacareers.com/profile/create_application/4647361298838627/", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        
        # 1. Resume upload
        resume_path = os.path.abspath("artifacts/tailoring/data_eng_fulltime/1479-meta-data-engineer-analytics-ranking-ai/resume.pdf")
        file_input = page.locator("input[type=file]").first
        file_input.set_input_files(resume_path)
        print("Tailored resume attached:", resume_path)
        page.wait_for_timeout(2000)
        
        # 2. Locations
        for loc in ["Bellevue, WA", "Menlo Park, CA", "Seattle, WA", "Sunnyvale, CA"]:
            cb = page.locator(f"label:has-text(\"{loc}\") input[type=checkbox]")
            if cb.count() > 0:
                cb.check()
        print("Selected locations: Bellevue, WA; Menlo Park, CA; Seattle, WA; Sunnyvale, CA")
        
        # 3. Name, Email, Phone, Website
        all_texts = page.locator("input[type=text]")
        all_texts.nth(0).fill("Gabriel")
        all_texts.nth(1).fill("Linero")
        all_texts.nth(2).fill("linero@usc.edu")
        all_texts.nth(3).fill("2137741818")
        all_texts.nth(4).fill("https://www.linkedin.com/in/glinero/")
        print("Filled personal details, contact info, and LinkedIn profile")
        
        # 4. Location combobox
        loc_btn = page.locator("button[aria-label=\"Current location\"]").first
        loc_btn.click()
        page.wait_for_timeout(1000)
        search_input = page.locator("input[placeholder=\"Search\"]").first
        search_input.fill("Los Angeles")
        page.wait_for_timeout(1000)
        opt = page.locator("div:text-is(\"Los Angeles, CA\")").first
        opt.click()
        print("Selected current location: Los Angeles, CA")
        page.wait_for_timeout(1000)
        
        # 5. Demographics
        page.locator("input[type=radio][value=\"male\"]").check()
        page.locator("input[type=radio][value=\"hispanic\"]").check()
        page.locator("input[type=radio][value=\"no\"]").check()
        print("Selected self-identification: Male, Hispanic or Latino, Not a protected veteran")
        
        # 6. Account creation
        acc_btn = page.locator("text=\"Already have an account\"").first
        acc_btn.click()
        print("Selected 'Already have an account'")
        page.wait_for_timeout(1000)
        
        # Capture prefill screenshot
        page.screenshot(path=str(output_dir / "prefilled.png"), full_page=False)
        print(f"Prefill screenshot saved to {output_dir / 'prefilled.png'}")
        
        print("\n=======================================================")
        print(">>> Form pre-filled successfully in visible browser! <<<")
        print("Please review the fields in the browser window and click 'Submit'.")
        print("Monitoring for submission completion...")
        print("=======================================================\n")
        
        # Watch for submission: either URL change away from create_application,
        # or appearance of confirmation text / dialog, or up to 180 seconds.
        start_time = time.time()
        submitted = False
        while time.time() - start_time < 180:
            current_url = page.url
            if "/create_application/" not in current_url:
                print(f"URL changed to: {current_url}")
                submitted = True
                break
                
            # Check for success indicators on page
            success_indicators = page.locator("text=Thank you, text=Application submitted, text=received your application, text=Application Received")
            if success_indicators.count() > 0:
                print("Success confirmation text detected on page!")
                submitted = True
                break
                
            page.wait_for_timeout(2000)
            
        if submitted:
            page.wait_for_timeout(3000)
            conf_path = output_dir / "final_confirmation.png"
            page.screenshot(path=str(conf_path))
            html_path = output_dir / "page.html"
            html_path.write_text(page.content(), encoding="utf-8")
            print(f"Confirmation screenshot captured at {conf_path}")
            
            # Update database
            now_iso = datetime.now(timezone.utc).isoformat()
            conn = sqlite3.connect("job_hunter.db")
            cur = conn.cursor()
            cur.execute("""
                UPDATE application_runs
                SET status = 'submitted',
                    submitted_at = ?,
                    blocked_reason = NULL,
                    current_url = ?,
                    updated_at = ?
                WHERE id = 657
            """, (now_iso, page.url, now_iso))
            conn.commit()
            conn.close()
            print("Database updated: Application run 657 marked 'submitted'!")
            
            # Save run.json
            run_json_path = output_dir / "run.json"
            run_data = {
                "application_id": 657,
                "job_id": 1479,
                "status": "submitted",
                "submitted_at": now_iso,
                "current_url": page.url,
                "output_dir": str(output_dir),
                "profile_name": "data_eng_fulltime",
                "adapter_name": "meta_assisted",
            }
            run_json_path.write_text(json.dumps(run_data, indent=2), encoding="utf-8")
            print("Updated run.json successfully.")
        else:
            print("Timed out waiting for submission after 180s.")
            
    finally:
        session.close()

if __name__ == "__main__":
    headless_arg = "--headless" in sys.argv
    run_meta_apply(headless=headless_arg)
