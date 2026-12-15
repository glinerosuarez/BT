import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_195_ROLES = [
    (5003, "ml_eng_intern"),  # Toyota Research Institute - Robotics Intern, World Models, Multimodal Sensing
    (5005, "data_intern"),  # Octaura - Data Engineer Intern
    (5010, "data_intern"),  # Disney - Data Engineering Intern
    (5016, "data_intern"),  # Carnival Corporation - Revenue Data Science Intern
    (5018, "data_intern"),  # CrowdStrike - Insider Risk Engineering Intern
    (5019, "ml_eng_intern"),  # Camping World - AI Security Intern
    (5021, "backend"),  # SprintRay Inc. - Software Development Intern
    (5024, "data_intern"),  # Constellation Brands - Intern, Data and AI Enablement
    (5028, "backend"),  # Irradiant Technologies - Software Engineering Intern
    (5029, "data_intern"),  # Lightmatter - Data & AI Platform, Intern - Summer 2027
    (5033, "ml_eng_intern"),  # Boehringer Ingelheim - MLOps Engineer Co-Op
    (5034, "ml_eng_intern"),  # T-Mobile - Summer 2027 Software Engineering AI Intern
    (5040, "ml_eng_intern"),  # Carnegie Mellon University / SEI - AI Engineer Intern - Mission Innovation Lab
    (5041, "backend"),  # T-Mobile - Summer 2027 Software Engineer Internship
    (5042, "backend"),  # Hewlett Packard Enterprise - Software Engineer Intern
    (5044, "backend"),  # Michaels Stores - Intern - Software Engineering
    (5045, "backend"),  # Michaels Stores - Intern - Digital Software Engineering
    (5046, "ml_eng_intern"),  # Artmac - Full-Stack AI Engineering Intern
    (5048, "ml_eng_intern"),  # ServiceNow - Forward Deployed Solution Engineer Intern (Masters Summer 2027)
    (5049, "ml_eng_intern"),  # Carnegie Mellon University - AI Engineer Intern - Mission Innovation Lab
    (5050, "data_intern"),  # Cognizant - Software Engineering Internship
    (5051, "data_intern"),  # Hewlett Packard Enterprise - Data Science Intern
    (5053, "data_intern"),  # Constellation Brands - Intern, Data Science
    (5054, "ml_eng_intern"),  # ASML - Internship - Integrate GUI and LLM
    (5055, "ml_eng_intern"),  # NVIDIA - Applied Research Scientist Intern, Agentic Biology
    (5056, "ml_eng_intern"),  # Toyota Research Institute - 12-week internship
    (5063, "backend"),  # Verkada - Backend Engineer - Connectivity
    (5068, "data_eng_fulltime"),  # First Resonance - Data Engineer
    (5069, "swe_fulltime"),  # Hewlett Packard Enterprise - Software Engineer Graduate
    (5071, "data_eng_fulltime"),  # Tesla - Data Engineer, Field Reliability
    (5073, "data_eng_fulltime"),  # Optum - Data Engineer - Remote
    (5074, "data_eng_fulltime"),  # General Motors - Data Analytics Engineer - TRP
    (5076, "data_eng_fulltime"),  # Danone - Data Engineer, AI (Nutricia + Kate Farms)
    (5079, "ml_eng_fulltime"),  # Trace Labs - Physical AI data infrastructure
    (5081, "ml_eng_fulltime"),  # Machine Learning Engineer (Remote)
    (5082, "ml_eng_fulltime"),  # Weidmann Electrical Technology - AI Engineer
    (5083, "ml_eng_fulltime"),  # TikTok USDS Joint Venture - Machine Learning Engineer
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 195 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_195_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_195_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_195_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 195 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_195_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_195_run_results.json", flush=True)


if __name__ == "__main__":
    main()
