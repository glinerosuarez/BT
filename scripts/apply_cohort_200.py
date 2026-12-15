import argparse
import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_200_ROLES = [
    (5324, "ml_eng_intern"), # Shield - Software Engineering Intern
    (5325, "backend"),       # Oscar Health - Software Engineering Intern
    (5326, "data_intern"),   # Federal Home Loan Bank of Indianapolis - Data Platform Engineer Intern
    (5327, "backend"),       # Akuna Capital OCI - Quantitative Development & Strategy Intern
    (5328, "backend"),       # Benchling - Software Engineer Intern
    (5330, "ml_eng_intern"), # Artefact - AI Engineer Intern
    (5331, "backend"),       # Garmin - Software Engineer Intern, Aviation Web Development
    (5332, "data_intern"),   # Garmin - Data Scientist Intern
    (5338, "data_intern"),   # Worthington Enterprises - AI Intern
    (5339, "data_intern"),   # Intuitive - Data Engineering Intern
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 200 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, nargs="*", default=None, help="Run specific job ID(s)")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_200_ROLES
    if args.job_id:
        wanted = set(args.job_id)
        roles_to_run = [(jid, p) for (jid, p) in COHORT_200_ROLES if jid in wanted]
        if not roles_to_run:
            print(f"Job IDs {args.job_id} not found in COHORT_200_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 200 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_200_run_results.json")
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

        start_t = time.time()
        try:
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_200_run_results.json", flush=True)


if __name__ == "__main__":
    main()
