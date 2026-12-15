import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_187_ROLES = [
    (4337, "data_intern"),  # Paccar - Data Engineer Intern
    (4338, "ml_eng_intern"),  # Terranova - AI Intern
    (4339, "backend"),  # L3Harris Technologies - Software Engineer Intern
    (4340, "data_intern"),  # Constellation Brands - AI & Automation Engineering Intern
    (4341, "data_intern"),  # BorgWarner - Software Engineering Intern
    (4342, "ml_eng_intern"),  # ASML - Machine Learning and Image-Based EUV System Setup Intern
    (4343, "ml_eng_intern"),  # Prologis - IT Customer Experience Technologies Intern
    (4344, "backend"),  # CNA Insurance - Software Engineering Intern, Technology
    (4345, "backend"),  # Workshop - Software Engineer Intern
    (4346, "ml_eng_intern"),  # Etched - IA Research Engineer Intern
    (4347, "data_intern"),  # Reinsurance Group of America - Summer Intern - Data Analyst
    (4349, "data_intern"),  # Peterbilt Motors Company - 2027 Summer Internship: Data Engineer
    (4350, "data_intern"),  # Itron, Inc. - Intern - Data Analytics and Automation, Finance
    (4351, "ml_eng_intern"),  # Bose Corporation - DSP/ML Research Engineer Intern / Summer 2027
    (4352, "ml_eng_intern"),  # Quadric - Deep Learning Compiler Intern
    (4353, "ml_eng_intern"),  # Toyota Research Institute - Summer 2027 paid 12-week internship
    (4358, "data_intern"),  # Datacenter Security - Software Engineer, Teamwork Experiences
    (4359, "data_intern"),  # Constellation Brands - Intern, AI & Automation Engineering
    (4363, "backend"),  # BeaconFire Inc. - AI Engineer - Backend
    (4366, "data_eng_fulltime"),  # Guidewire Software - Software Engineer
    (4369, "swe_fulltime"),  # Nooks - Software Engineer
    (4372, "ml_eng_fulltime"),  # Junior AI Engineer
    (4374, "data_eng_fulltime"),  # Meet the hiring team - Data Engineer
    (4375, "data_eng_fulltime"),  # TikTok - Data Engineer, E-Commerce
    (4376, "data_eng_fulltime"),  # Detroit Pistons - Data Engineer
    (4377, "data_eng_fulltime"),  # Charles Schwab - Data Engineer
    (4378, "data_eng_fulltime"),  # Industry: Banking - Data Engineer I - Data Platform
    (4379, "data_eng_fulltime"),  # Fundraising technology - Data Engineer
    (4380, "data_eng_fulltime"),  # Financial Services - Data Engineer
    (4381, "data_eng_fulltime"),  # AI Data Engineer
    (4382, "data_eng_fulltime"),  # V-Soft Consulting Group - data engineer II
    (4383, "data_eng_fulltime"),  # Capital Health (US) - IT Data Engineer I
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 187 roles")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of jobs to run")
    parser.add_argument("--job-id", type=int, default=None, help="Run only specific job ID")
    parser.add_argument("--start-idx", type=int, default=1, help="Start from 1-based index")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_187_ROLES
    if args.job_id:
        roles_to_run = [r for r in roles_to_run if r[0] == args.job_id]

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 187 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_187_run_results.json")
    results = []
    if results_file.exists():
        try:
            results = json.loads(results_file.read_text())
        except Exception:
            results = []

    for idx, (job_id, profile) in enumerate(roles_to_run, 1):
        job = store.get_job_for_application(job_id)
        company = job["company"] if job else "Unknown Company"
        title = job["title"] if job else "Unknown Title"
        source = job["source"] if job else "unknown"

        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | source={source} | profile={profile}", flush=True)

        if args.skip_submitted:
            existing = store._conn.execute(
                "SELECT id, status, adapter_name, blocked_reason FROM application_runs WHERE job_id = ? AND status = 'submitted' ORDER BY id DESC LIMIT 1",
                (job_id,),
            ).fetchone()
            if existing is not None:
                print(f"  -> Already submitted in Run {existing['id']}. Skipping.\n", flush=True)
                continue

        try:
            start_t = time.time()
            run = service.submit_job(job_id=job_id, profile_name=profile, force=True)
            elapsed = time.time() - start_t
            status = run.status
            run_id = run.application_run_id
            adapter = run.adapter_name
            db_row = store._conn.execute(
                "SELECT blocked_reason FROM application_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            blocker = db_row["blocked_reason"] if db_row else None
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
                "elapsed": elapsed,
            })
        except Exception as exc:
            print(f"  -> Execution exception for Job {job_id}: {exc}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": profile,
                "run_id": None,
                "status": "error",
                "adapter": "unknown",
                "blocker": str(exc),
                "elapsed": 0,
            })

        results_file.write_text(json.dumps(results, indent=2))

    print(f"\nExecution finished. Summary recorded to {results_file}", flush=True)

if __name__ == "__main__":
    main()
