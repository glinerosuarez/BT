import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_193_ROLES = [
    (4829, "backend"),  # VITAL LYFE - Software Engineering Intern
    (4830, "ml_eng_intern"),  # TikTok - Machine Learning Engineer Intern, Data-Global E-Commerce-Search
    (4831, "data_intern"),  # T-Mobile - Data Product Intern
    (4837, "ml_eng_intern"),  # Intermountain Healthcare - AI/ML Engineer Intern
    (4838, "ml_eng_intern"),  # Intermountain Healthcare - Machine Learning Operations (MLOps) Intern
    (4839, "backend"),  # Keysight Technologies - Software Development Intern
    (4844, "backend"),  # Cintas - IT OT Software Engineer Intern
    (4845, "backend"),  # CareSource - Software Engineer Intern
    (4847, "ml_eng_intern"),  # Bask Health - Machine Learning Engineer Intern
    (4848, "ml_eng_intern"),  # Bask Health - AI Engineering Intern
    (4849, "ml_eng_intern"),  # Bask - Machine Learning Engineering Intern
    (4850, "ml_eng_intern"),  # Bask - AI Engineering Intern
    (4852, "backend"),  # Wolters Kluwer - Product Software Engineer Intern
    (4853, "data_intern"),  # SharkNinja - Data Science Intern
    (4854, "data_intern"),  # Paccar - Data Engineering Intern
    (4856, "data_intern"),  # Medpace - Clinical Informatics Co-op
    (4858, "ml_eng_intern"),  # Ingersoll Rand - AI Engineer Intern
    (4861, "data_intern"),  # CarGurus - Data Platform Engineer Intern
    (4869, "ml_eng_intern"),  # StepStone Group LP - 2027 AI Quant Summer Analyst
    (4871, "data_intern"),  # Microsoft - Data Scientist, CoreAI
    (4874, "data_intern"),  # Stealth Startup - Data Engineering Intern – US
    (4876, "ml_eng_intern"),  # Pedigo Staffing Services - Artificial Intelligence Intern/Consultant for TxDOT, Austin
    (4877, "ml_eng_intern"),  # Intermountain Health - AI/ML Engineer Intern
    (4878, "data_intern"),  # Zoox - Data Scientist Intern [Summer 2027]
    (4879, "data_intern"),  # SharkNinja - Summer 2027: Data Science Intern (May to August)
    (4880, "ml_eng_intern"),  # Intermountain Health - Machine Learning Operations (MLOps) Intern
    (4884, "backend"),  # Vital Lyfe - Software Engineering Internship - Summer 2027
    (4885, "backend"),  # College Software Engineer Intern - Land Shark CRM
    (4891, "data_intern"),  # T-Mobile - Summer 2027 Data Product Internship
    (4892, "ml_eng_intern"),  # Fresenius Medical Care - Agentic AI Analytics Co-op
    (4894, "data_intern"),  # SharkNinja France - SUMMER 2027: DATA SCIENCE INTERN (MAY TO AUGUST)
    (4895, "data_eng_fulltime"),  # Abnormal AI - Software Engineer I, Data Platforms
    (4903, "ml_eng_fulltime"),  # Senseye, Inc. - AI Engineer
    (4905, "backend"),  # Affirm - Software Engineer I, Backend (Continuous Delivery)
    (4906, "data_eng_fulltime"),  # Federal Express Corporation - Data Engineer II
    (4907, "data_eng_fulltime"),  # Circle - Data Engineer - Risk & Compliance
    (4910, "data_eng_fulltime"),  # Curve Dental - Data Engineer
    (4912, "data_eng_fulltime"),  # BeaconFire - Junior Data Engineer
    (4913, "data_eng_fulltime"),  # Clear Capital - Data Engineer
    (4914, "data_eng_fulltime"),  # NASCAR - Data Engineer
    (4915, "ml_eng_fulltime"),  # Comcast - Machine Learning Engineer 2
    (4923, "ml_eng_fulltime"),  # Entry-Level Generative AI Engineer / AI Engineer
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 193 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_193_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_193_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_193_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 193 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_193_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_193_run_results.json", flush=True)


if __name__ == "__main__":
    main()
