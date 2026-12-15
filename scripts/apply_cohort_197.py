import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_197_ROLES = [
    (5146, "ml_eng_intern"),     # Syngenta Group - Data Science Intern
    (5147, "backend"),           # HERE Technologies - Software Engineer Intern
    (5148, "ml_eng_intern"),     # Camping World - Junior AI Engineering Intern
    (5152, "backend"),           # Sallie Mae - Software Engineer Intern
    (5153, "data_intern"),       # Cresilon Inc - 2027 Summer Biotechnology Internship
    (5154, "ml_eng_intern"),     # Syngenta - Data Science Intern
    (5155, "ml_eng_intern"),     # SkyTruth - Geospatial Internship
    (5158, "data_intern"),       # Fehr & Peers - Transportation Internship (Engineer or Planner)
    (5160, "data_intern"),       # Clean Harbors - Compliance Specialist Intern
    (5161, "data_intern"),       # Great American Insurance Group - Data Engineer Developer Intern – Summer 2027
    (5167, "ml_eng_intern"),     # Vibrantz Technologies Inc. - Applied AI & Automation Intern
    (5172, "swe_fulltime"),      # Capgemini - Software Engineer
    (5177, "swe_fulltime"),      # Craftbridge Digital - Software Engineer
    (5178, "swe_fulltime"),      # Lockheed Martin - Software Engineer Asc - Early Career
    (5179, "ml_eng_fulltime"),   # Tesla - Software Engineer, Machine Learning Operations, Manufacturing Quality
    (5180, "data_eng_fulltime"), # Claritas Rx - Data Engineer
    (5181, "data_eng_fulltime"), # Tesla - Data Engineer, Demand Planning
    (5183, "data_eng_fulltime"), # Security & Risk Management / Amazon - Data Engineer II, APM Insights
    (5184, "data_eng_fulltime"), # A2Z - Data Engineer
    (5185, "data_eng_fulltime"), # Axos Bank - Databricks Data Engineer
    (5186, "data_eng_fulltime"), # Pocket (YC W26) - Data Engineer
    (5187, "data_eng_fulltime"), # Trinzic - Data Engineer (SETA)
    (5188, "data_eng_fulltime"), # EOG Resources - Data Engineer II
    (5189, "data_eng_fulltime"), # GoEngineer - Data & Analytics Engineer
    (5190, "data_eng_fulltime"), # Avnet - Business Intelligence Analyst
    (5193, "ml_eng_fulltime"),   # Google - Software Engineer III, AI/ML, Google Cloud Compute Infrastructure
    (5201, "swe_fulltime"),      # Apple - Graphics Software Engineer
    (5202, "swe_fulltime"),      # Apple - Graphics Software Engineer
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 197 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_197_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_197_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_197_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 197 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_197_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_197_run_results.json", flush=True)


if __name__ == "__main__":
    main()
