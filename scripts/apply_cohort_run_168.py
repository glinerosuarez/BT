import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_168_ROLES = [
    (2683, "ml_eng_intern"),   # Fox Corporation (Handshake)
    (2684, "ml_eng_intern"),   # Fox Corporation (Handshake)
    (2685, "ml_eng_intern"),   # Fox Corporation (Handshake)
    (2686, "data_intern"),     # Jain Global (Workday)
    (2692, "ml_eng_intern"),   # Intel (Workday)
    (2695, "backend"),         # TensorWave (Ashby)
    (2696, "backend"),         # Haystack (haystackapp.io)
    (2697, "backend"),         # Chenega MIOS SBU (jibeapply)
    (2699, "backend"),         # Symphony (Greenhouse)
    (2700, "ml_eng_intern"),   # CustomerInsights.AI (LinkedIn Easy Apply)
    (2701, "ml_eng_intern"),   # Munich Re Automation Solutions (Munich Re / Phenom)
    (2702, "backend"),         # TikTok USDS Joint Venture (TikTok USDS)
    (2704, "data_intern"),     # Liberty Mutual Insurance (searchjobs)
    (2721, "ml_eng_fulltime"), # Autonomize AI (keka)
    (2728, "data_eng_fulltime"),# Avance Consulting (wisestep)
    (2733, "data_eng_fulltime"),# Ascii Group, LLC (LinkedIn Easy Apply)
    (2734, "data_eng_fulltime"),# Reach Velocity - Emerging Technology 🇺🇸 🇵🇹 (LinkedIn Easy Apply)
    (2736, "data_eng_fulltime"),# Versant Media (SmartRecruiters)
    (2737, "data_eng_fulltime"),# Amtex Systems Inc (LinkedIn Easy Apply)
    (2738, "data_eng_fulltime"),# Aegis Worldwide (LinkedIn Easy Apply)
    (2739, "data_eng_fulltime"),# dentsu (Workday)
    (2740, "data_eng_fulltime"),# CipherHealth (Greenhouse)
    (2741, "data_eng_fulltime"),# Resilience (LinkedIn Easy Apply)
]

def main():
    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    total = len(COHORT_168_ROLES)
    results = []

    print(f"Starting Cohort 168 execution for {total} approved roles...\n", flush=True)

    for idx, (job_id, profile) in enumerate(COHORT_168_ROLES, 1):
        job = store.get_job_for_application(job_id)
        company = job["company"] if job else "Unknown Company"
        title = job["title"] if job else "Unknown Title"
        source = job["source"] if job else "unknown"

        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | source={source} | profile={profile}", flush=True)

        existing = store._conn.execute(
            "SELECT id, status, adapter_name, blocked_reason FROM application_runs WHERE job_id = ? ORDER BY id DESC LIMIT 1",
            (job_id,),
        ).fetchone()

        if existing is not None and existing["status"] == "submitted":
            status = existing["status"]
            run_id = existing["id"]
            adapter = existing["adapter_name"]
            blocker = existing["blocked_reason"]
            print(f"  -> Already submitted: Run {run_id}, status={status}, adapter={adapter}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": profile,
                "run_id": run_id,
                "status": status,
                "adapter": adapter,
                "blocker": blocker,
            })
            continue

        try:
            start_t = time.time()
            run = service.submit_job(job_id=job_id, profile_name=profile, force=True)
            elapsed = time.time() - start_t
            status = run.status
            run_id = run.application_run_id
            adapter = run.adapter_name
            run_row = store.get_application_run(run_id)
            blocker = run_row["blocked_reason"] if run_row else None
            print(f"  -> Run {run_id} finished in {elapsed:.1f}s: status={status}, adapter={adapter}, blocker={blocker}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": profile,
                "run_id": run_id,
                "status": status,
                "adapter": adapter,
                "blocker": blocker,
            })
        except Exception as exc:
            print(f"  -> EXCEPTION while submitting Job {job_id}: {exc}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": profile,
                "run_id": None,
                "status": "error",
                "adapter": None,
                "blocker": str(exc),
            })

    submitted_count = sum(1 for r in results if r["status"] == "submitted")
    blocked_count = sum(1 for r in results if r["status"] == "blocked")
    error_count = sum(1 for r in results if r["status"] == "error")

    print("========================================", flush=True)
    print("COHORT 168 EXECUTION SUMMARY", flush=True)
    print(f"Total Roles: {total}", flush=True)
    print(f"Submitted:   {submitted_count}", flush=True)
    print(f"Blocked:     {blocked_count}", flush=True)
    print(f"Errors:      {error_count}", flush=True)
    print("========================================", flush=True)

if __name__ == "__main__":
    main()
