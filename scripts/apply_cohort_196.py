import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_196_ROLES = [
    (5089, "ml_eng_intern"),     # Paccar - Data Scientist Intern
    (5090, "data_intern"),       # Garmin - Software Engineer Intern, Real Time Aviation Data
    (5091, "backend"),           # Draper - Software Engineering & DevOps Intern
    (5094, "data_intern"),       # Constellation Brands - Data and AI Enablement Intern
    (5096, "data_intern"),       # Acadian Asset Management LLC - Quantitative Investment Internship Program - Summer 2027
    (5097, "backend"),           # Waggoner Financial - Software Engineer Internship
    (5098, "data_intern"),       # Soros Fund Management - Quantitative Strategist Intern
    (5100, "data_intern"),       # Octaura - Intern, Data Engineering
    (5101, "data_intern"),       # Akuna Capital - Software Engineer Intern - Python, Summer 2027
    (5102, "data_intern"),       # NBPA - Data & Analytics Spring Intern
    (5104, "data_intern"),       # Lumentum - Internship - Data Science & Analytics
    (5107, "ml_eng_intern"),     # Hewlett Packard Enterprise - HPE Labs - AI Enablement Intern
    (5108, "data_intern"),       # Micron Technology - Intern - Data Science, SMAI
    (5111, "data_intern"),       # NBPA - Data & Analytics Summer Intern
    (5112, "backend"),           # GitHub - Software Engineer II, Enterprise Server
    (5115, "backend"),           # SpaceX Super Intelligence - Software Engineer, Ads Serving
    (5116, "data_eng_fulltime"), # Customer Care Technical Expert at Toast - Data Engineer
    (5118, "data_eng_fulltime"), # Benchling - Software Engineer, Big Data Infrastructure
    (5119, "swe_fulltime"),      # Tesla - Software Engineer, SI Hardware Infrastructure
    (5120, "swe_fulltime"),      # Microsoft - Software Engineer
    (5121, "ml_eng_fulltime"),   # Google - Software Engineer III, AI/ML GenAI, Google Workspace
    (5123, "swe_fulltime"),      # TikTok USDS Joint Venture - Software Engineer, AI Infrastructure - USDS
    (5125, "data_eng_fulltime"), # Amazon Web Services (AWS) - Data Engineer, Applied AI Solutions
    (5126, "data_eng_fulltime"), # Fabrion - Data Engineer (Founding Team)
    (5127, "data_eng_fulltime"), # Amazon - Data Engineer II, AME-Outbound
    (5128, "data_eng_fulltime"), # Humana - Data Engineer
    (5129, "data_eng_fulltime"), # Amazon Web Services (AWS) - Data Engineer II, AWS Analytics Engineering
    (5130, "data_eng_fulltime"), # Knit Health - Data Engineer II
    (5132, "ml_eng_fulltime"),   # Tesla - Data Statistician
    (5143, "ml_eng_fulltime"),   # Tesla - Software Engineer, Training Performance, SI Infrastructure
    (5144, "ml_eng_fulltime"),   # Google - Software Engineer III, AI Agent Architecture
    (5145, "ml_eng_fulltime"),   # Apple - Software Development Engineer, Vision Products Software
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 196 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_196_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_196_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_196_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 196 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_196_run_results.json")
    results = []
    if results_file.exists():
        try:
            results = json.loads(results_file.read_text())
        except Exception:
            results = []

    for idx, (job_id, target_profile) in enumerate(roles_to_run, 1):
        job = store.get_job_for_application(job_id)
        if not job:
            print(f"[{idx}/{total}] Job {job_id} not found in database. Skipping.", flush=True)
            continue

        company = job["company"]
        title = job["title"]
        source = job["source"]

        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | source={source} | profile={target_profile}", flush=True)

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
            run = service.submit_job(job_id=job_id, profile_name=target_profile, force=True)
            elapsed = time.time() - start_t
            run_id = run.application_run_id
            status = run.status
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
                "profile": target_profile,
                "run_id": run_id,
                "status": status,
                "adapter": adapter,
                "blocker": blocker,
                "elapsed_seconds": round(elapsed, 1),
            })
            results_file.write_text(json.dumps(results, indent=2))
        except Exception as e:
            elapsed = time.time() - start_t
            print(f"  -> Exception after {elapsed:.1f}s: {e}\n", flush=True)

    print("\nExecution finished. Summary recorded to /tmp/cohort_196_run_results.json", flush=True)


if __name__ == "__main__":
    main()
