import argparse
import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_198_ROLES = [
    (5204, "backend"),           # Ralliant - Software Engineer Intern
    (5205, "data_intern"),       # Piper Sandler - Data Engineering Intern
    (5206, "ml_eng_intern"),     # Lucid Motors - AI & Data Intern, Applied AI/Machine Learning
    (5208, "backend"),           # Garmin - Software Engineering Intern
    (5210, "backend"),           # Amperity - Software Development Engineer Intern
    (5211, "backend"),           # Snowflake - Software Engineer Intern, Database Engineering
    (5212, "ml_eng_intern"),     # Snowflake - Software Engineer Intern, AI/ML
    (5213, "backend"),           # Lucid Motors - Software Engineer Intern, SDET
    (5214, "data_intern"),       # American Airlines - Intern, Integrated Operations
    (5216, "data_intern"),       # J. Goldman & Co., L.P. - Quantitative Programmer Intern - Spring Semester 2027
    (5217, "data_intern"),       # Piper Sandler - 2027 Summer Internship Program – Data Engineering
    (5218, "ml_eng_intern"),     # Lucid Motors - Intern, AI & Data (Applied AI/Machine Learning), Summer 2027
    (5219, "data_intern"),       # Mapfre - Intern (IT Data Engineering)
    (5220, "ml_eng_intern"),     # AI/ML Engineer Intern, Master's - Summer 2027 (Mountain View, CA)
    (5221, "data_intern"),       # Compassion International - 2027 Summer Internship - Data and Software Engineering
    (5223, "data_intern"),       # Holland America Line - Intern, Crew Operations BI Report Developer
    (5224, "ml_eng_intern"),     # AI Engineering Technical Intern
    (5225, "ml_eng_intern"),     # OpusClip - AI Research Intern
    (5227, "ml_eng_intern"),     # HERE Technologies - Intern - RESEARCH
    (5229, "data_eng_fulltime"), # Spotify - Backend Engineer - Data Infrastructure
    (5231, "backend"),           # Roche - Software Engineer I
    (5236, "swe_fulltime"),      # Google - Software Engineer, Engineering Productivity
    (5237, "data_eng_fulltime"), # 7-Eleven - Software Engineer II - Data Engineering
    (5240, "data_eng_fulltime"), # Equinox - Engineer I, Data
    (5241, "data_eng_fulltime"), # Specialized Bicycle Components - Early Career Data Engineer
    (5242, "data_eng_fulltime"), # Data Engineer II, Global Logistics, Exports
    (5248, "ml_eng_fulltime"),   # Google - Machine Leaning Engineer, Google Image Search Modeling
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 198 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_198_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_198_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_198_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 198 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_198_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_198_run_results.json", flush=True)


if __name__ == "__main__":
    main()
