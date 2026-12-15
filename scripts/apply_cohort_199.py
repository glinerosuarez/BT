import argparse
import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_199_ROLES = [
    (5256, "data_intern"),       # Calamos Investments - Data Engineering Intern
    (5258, "backend"),           # TCOM - Software Engineer Intern
    (5260, "ml_eng_intern"),     # Lucid Motors - AI/ML Intern, Vehicle Infotainment
    (5261, "ml_eng_intern"),     # Smule - Machine Learning Engineer Intern
    (5262, "ml_eng_intern"),     # Rivian - Software Engineering Intern, AI Platform, Autonomy
    (5263, "backend"),           # Garmin - Software Engineer Intern, Web/Mobile
    (5265, "backend"),           # Illinois Tool Works - Software Engineering Intern
    (5268, "ml_eng_intern"),     # Cadence - Software Engineering Intern
    (5269, "data_intern"),       # Bombardier - Software Engineering Intern
    (5271, "ml_eng_intern"),     # Sezzle - A.I. Engineering Intern
    (5273, "ml_eng_intern"),     # KLA - Software Applications Engineering Intern
    (5276, "data_intern"),       # National Interstate Insurance - Data Engineer Developer Intern
    (5277, "ml_eng_intern"),     # EP Wealth Advisors - Data AI Engineering Intern
    (5278, "data_intern"),       # Wurl - Data Engineering Intern (Remote)
    (5279, "data_intern"),       # Teradata - Software Engineering Intern - Data Platforms
    (5280, "backend"),           # Rivian - Software Engineering Intern - AI Platform, Autonomy (Summer 2027)
    (5281, "data_intern"),       # EP Wealth Advisors - Data AI Engineering Intern
    (5282, "backend"),           # Snowflake - Software Engineer Intern (Database Engineering) - Summer 2027
    (5283, "ml_eng_intern"),     # Teradata - Tera Agents Software Engineering Intern
    (5284, "data_intern"),       # NOV - Forward Deployed Engineer Intern
    (5285, "data_intern"),       # Mom's Meals / A Purfoods Company - Data Analytics Intern
    (5286, "ml_eng_intern"),     # Teradata - AI Engineering Intern
    (5287, "ml_eng_intern"),     # Snowflake - Software Engineer Intern (AI / ML) - Summer 2027
    (5288, "data_intern"),       # Otis Elevator Co. - Data Science & Analytics Intern
    (5289, "ml_eng_intern"),     # Cerion Consulting Partners - Artificial Intelligence Intern
    (5290, "ml_eng_intern"),     # Lucid Motors - Intern, AI/ML, Vehicle Infotainment, Summer 2027
    (5291, "backend"),           # T-Mobile - Summer 2027 Software Engineering Internship
    (5292, "data_intern"),       # eBay - 2027 Data Science & Analytics Internship
    (5293, "backend"),           # Teradata - Software Engineer Intern — Agentic Database
    (5294, "data_intern"),       # State Street - Data Intelligence - 2027 Summer Internship
    (5295, "data_intern"),       # Data Science Analyst II (Intern)
    (5296, "data_intern"),       # T-Mobile - Summer 2027 Data Analyst Internship
    (5301, "swe_fulltime"),      # Chewy - Software Engineer I
    (5306, "data_eng_fulltime"), # CVS Health - Software Development - Data Engineer
    (5309, "data_eng_fulltime"), # Data Engineer I
    (5311, "data_eng_fulltime"), # Rhombus Power Inc. - Data Engineer, Palo Alto
    (5312, "data_eng_fulltime"), # Weyerhaeuser - Data Engineer
    (5318, "ml_eng_fulltime"),   # Ventura Foods - Associate AI Engineer
    (5321, "ml_eng_fulltime"),   # Mercury Insurance - AI Engineer I
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 199 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, nargs="*", default=None, help="Run specific job ID(s)")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_199_ROLES
    if args.job_id:
        wanted = set(args.job_id)
        roles_to_run = [(jid, p) for (jid, p) in COHORT_199_ROLES if jid in wanted]
        if not roles_to_run:
            print(f"Job IDs {args.job_id} not found in COHORT_199_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 199 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_199_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_199_run_results.json", flush=True)


if __name__ == "__main__":
    main()
