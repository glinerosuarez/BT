import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_190_ROLES = [
    (4549, "backend"),  # UiPath - Software Engineer Intern
    (4551, "ml_eng_intern"),  # The New York Times - ML Scientist Intern
    (4552, "ml_eng_intern"),  # Persona AI - Humanoid Robotics Software Intern
    (4559, "backend"),  # Keysight Technologies - Embedded Software Engineer Intern
    (4560, "ml_eng_intern"),  # Epic Games - AI Programmer Intern
    (4563, "backend"),  # Biodesix - Software Development Intern
    (4565, "data_intern"),  # 7-Eleven - Data Engineer Intern
    (4566, "backend"),  # Springs Window Fashions - Software Engineering Intern
    (4567, "backend"),  # empirical - Software Engineering Intern
    (4568, "data_intern"),  # Marmon Holdings - AI Technology Solutions Intern
    (4569, "ml_eng_intern"),  # Axiom Consultants - AI Developer Intern
    (4570, "data_intern"),  # T-Mobile - Software Engineer Intern
    (4571, "ml_eng_intern"),  # Moody's - Applied AI & Analytics Intern
    (4573, "backend"),  # T-Mobile - Software Engineer Intern
    (4574, "data_intern"),  # SageSure - Data Science Product Analyst Intern
    (4576, "backend"),  # SageSure - Software Engineer Intern
    (4577, "data_intern"),  # SageSure - Data Science Intern
    (4579, "data_intern"),  # Zipline International - Supply Chain Business Operations Intern (Summer 2027)
    (4587, "data_intern"),  # Danaher Corporation - Computer Science/Data AI Co-op Supply Chain
    (4588, "data_intern"),  # Constellation Brands, Inc. - Intern, AI Innovation
    (4589, "ml_eng_intern"),  # Samsung Research America - (#8927216002) 2027 Summer Intern, Generative AI based Imaging and Video R&D
    (4590, "data_intern"),  # ASML - Internship- Co-Op: AI Engineer
    (4591, "backend"),  # Amazon - Software Development Engineer Intern - Summer 2027
    (4592, "data_intern"),  # PennEngineering® - AI & Data Intern
    (4593, "backend"),  # Tonic.ai - Forward Deployed Engineer, Data De-Identification (Co-op)
    (4594, "data_intern"),  # The J.M. Smucker Co. - Finance Technology Intern, Summer 2027
    (4597, "ml_eng_intern"),  # Power Systems Engineer⚡️/ Network Design / National Grid Electricity Transmission - Summer 2027 Intern Program: Machine Learning Engineering - Brooklyn, NY
    (4598, "ml_eng_intern"),  # UiPath - AI Engineer Intern
    (4600, "ml_eng_intern"),  # ASML - Internship-Co-Op: AI Engineer
    (4601, "ml_eng_intern"),  # Persona AI - Humanoid Robotics Software Internship
    (4602, "backend"),  # Adobe - 2027 Intern - Software Engineer
    (4603, "backend"),  # WEX - Software Engineer Intern
    (4604, "ml_eng_intern"),  # Biodesix, Inc. - Software Development & AI Internship (Undergrad/Graduate)
    (4609, "ml_eng_intern"),  # Adobe - 2027 Intern - Machine Learning Engineer
    (4610, "ml_eng_intern"),  # Fortrea - AIML Rapid Development Studio Internship
    (4611, "ml_eng_intern"),  # At Toyota Research Institute (TRI) - This is a paid 12-week internship opportunity
    (4614, "ml_eng_intern"),  # Kiewit - Machine Learning Intern - Kiewit Data Services (Summer 2027)
    (4616, "backend"),  # WHOOP - Software Engineer I (Backend, Growth)
    (4617, "backend"),  # Build and maintain API integrations - Software Engineer
    (4620, "ml_eng_fulltime"),  # Readily - AI Engineer, Platform
    (4623, "swe_fulltime"),  # Adobe - 2027 University Graduate - Software Engineer
    (4624, "data_eng_fulltime"),  # Infosys - AWS Python Data Engineer
    (4627, "swe_fulltime"),  # Planview - Software Engineer I
    (4628, "data_eng_fulltime"),  # Infosys - AWS Redshift Data Engineer
    (4630, "data_eng_fulltime"),  # Establish a robust business metric framework - Data Engineer
    (4631, "data_eng_fulltime"),  # Blueprint - AI Data Engineer - AI Training Data
    (4632, "data_eng_fulltime"),  # University of Utah - Data Engineers
    (4634, "data_eng_fulltime"),  # Activision Blizzard - Analytics Engineer
    (4635, "data_eng_fulltime"),  # Evlo AI - Data Engineer
    (4639, "ml_eng_fulltime"),  # Adobe - 2027 University Graduate - Machine Learning Engineer
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 190 roles")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of jobs to run")
    parser.add_argument("--job-id", type=int, default=None, help="Run only specific job ID")
    parser.add_argument("--start-idx", type=int, default=1, help="Start from 1-based index")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_190_ROLES
    if args.job_id:
        roles_to_run = [r for r in roles_to_run if r[0] == args.job_id]

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 190 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_190_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_190_run_results.json", flush=True)


if __name__ == "__main__":
    main()
