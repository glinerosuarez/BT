import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_ROLES = [
    (2580, "swe_fulltime"),
    (2583, "ml_eng_intern"),
    (2584, "ml_eng_intern"),
    (2588, "data_intern"),
    (2589, "data_intern"),
    (2590, "data_intern"),
    (2591, "data_intern"),
    (2593, "ml_eng_intern"),
    (2594, "data_intern"),
    (2596, "data_intern"),
    (2597, "ml_eng_intern"),
    (2598, "data_intern"),
    (2599, "ml_eng_intern"),
    (2601, "data_intern"),
    (2602, "data_intern"),
    (2603, "ml_eng_intern"),
    (2604, "backend"),
    (2606, "ml_eng_intern"),
    (2610, "backend"),
    (2615, "backend"),
    (2616, "backend"),
    (2646, "ml_eng_fulltime"),
    (2647, "data_eng_fulltime"),
    (2650, "data_eng_fulltime"),
    (2651, "data_eng_fulltime"),
    (2652, "data_eng_fulltime"),
    (2653, "data_eng_fulltime"),
    (2654, "data_eng_fulltime"),
    (2655, "data_eng_fulltime"),
    (2656, "data_eng_fulltime"),
    (2657, "data_eng_fulltime"),
    (2658, "data_eng_fulltime"),
    (2659, "data_eng_fulltime"),
]

def main():
    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    total = len(COHORT_ROLES)
    results = []

    print(f"Starting cohort application execution for {total} approved roles...\n", flush=True)

    for idx, (job_id, profile) in enumerate(COHORT_ROLES, 1):
        job = store.get_job_for_application(job_id)
        company = job["company"] if job else "Unknown Company"
        title = job["title"] if job else "Unknown Title"
        source = job["source"] if job else "unknown"

        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | source={source} | profile={profile}", flush=True)

        # Check if already processed
        existing = store._conn.execute(
            "SELECT id, status, adapter_name, blocked_reason FROM application_runs WHERE job_id = ? ORDER BY id DESC LIMIT 1",
            (job_id,),
        ).fetchone()

        if existing is not None:
            status = existing["status"]
            run_id = existing["id"]
            adapter = existing["adapter_name"]
            blocker = existing["blocked_reason"]
            print(f"  -> Already evaluated: Run {run_id}, status={status}, adapter={adapter}, blocker={blocker}\n", flush=True)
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
            blocker = run.blocked_reason
            print(f"  -> Run {run_id} completed in {elapsed:.1f}s: status={status}, adapter={adapter}, blocker={blocker}\n", flush=True)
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

    # Summary
    submitted_count = sum(1 for r in results if r["status"] == "submitted")
    blocked_count = sum(1 for r in results if r["status"] == "blocked")
    error_count = sum(1 for r in results if r["status"] == "error")

    print("========================================", flush=True)
    print("COHORT EXECUTION SUMMARY", flush=True)
    print(f"Total Roles: {total}", flush=True)
    print(f"Submitted:   {submitted_count}", flush=True)
    print(f"Blocked:     {blocked_count}", flush=True)
    print(f"Errors:      {error_count}", flush=True)
    print("========================================", flush=True)

if __name__ == "__main__":
    main()
