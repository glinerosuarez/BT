import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_194_ROLES = [
    (4927, "ml_eng_intern"),  # Trace3 - Security Intern
    (4928, "data_intern"),  # NexusOne - Data Engineering Intern
    (4929, "backend"),  # NextEra Energy - Software Engineering Intern, Technical
    (4930, "backend"),  # NetApp - Software Engineer Intern, Cloud
    (4931, "backend"),  # NetApp - Software Engineer Intern, Systems
    (4935, "backend"),  # IPConfigure - Software Development Intern, Video Surveillance Software
    (4937, "ml_eng_intern"),  # Horizon3.ai - Research Intern, Adversarial Intelligence
    (4938, "ml_eng_intern"),  # Envita Solutions - Software Engineering Intern, Applied AI
    (4939, "data_intern"),  # Envita Solutions - Data Scientist Intern, Applied AI
    (4940, "data_intern"),  # ASML - EUV Data Science and Analytics Intern
    (4941, "backend"),  # Valeo - Software Engineer Intern
    (4942, "ml_eng_intern"),  # Samsung Semiconductor - Compiler Engineer Intern
    (4948, "data_intern"),  # PODS - Operations Data Science Intern
    (4959, "ml_eng_intern"),  # Microsoft - Applied Science: Internship Opportunities - Redmond
    (4960, "data_intern"),  # Micron Technology - Intern - IT Software Engineer
    (4961, "backend"),  # IDEMIA Public Security - Full Stack Software Engineering Internship
    (4963, "data_intern"),  # Lockheed Martin - Software Engineering Intern - Summer 2027
    (4964, "ml_eng_intern"),  # Postman - AI Engineer, Intern
    (4965, "data_intern"),  # Walmart - Summer 2027 Corporate Intern: Last Mile Delivery Data Science Intern
    (4966, "backend"),  # Shield - Summer 2027 - Software Engineer Intern
    (4967, "backend"),  # Shield - June 2027 Co-Op - Software Engineer Intern
    (4968, "backend"),  # PulseSync Pte Ltd - Intern (Software Development) – SG
    (4969, "backend"),  # IDEMIA Public Security - Software Engineering Internship - Enrollment and Credentialing Services
    (4971, "ml_eng_intern"),  # Samsung Semiconductor - Intern, ML Compiler (Kernel Auto-Tuning)
    (4972, "ml_eng_intern"),  # Horizon3.ai - Research Intern, Adversarial Intelligence
    (4973, "ml_eng_intern"),  # Milestone Technologies, Inc. - Intern
    (4974, "data_intern"),  # ASML - Internship - EUV Data Science and Analytics
    (4976, "backend"),  # Nothing - Applied AI Engineer
    (4977, "backend"),  # Twitch - Software Engineer I, Payments
    (4978, "data_eng_fulltime"),  # CCC Intelligent Solutions - Software Engineer (AI Data Engineering)
    (4980, "data_eng_fulltime"),  # Triumph - Data Engineer
    (4983, "swe_fulltime"),  # Healthcare - Software Engineer I
    (4984, "ml_eng_fulltime"),  # TSP Talent - AI Engineer
    (4986, "data_eng_fulltime"),  # Healthcare - Data Engineer II
    (4987, "data_eng_fulltime"),  # Ocient - Data Engineer II
    (4989, "data_eng_fulltime"),  # Zifo - Data Engineer (Scientific Data Foundation)
    (4990, "data_eng_fulltime"),  # Personify Health - Data Engineer l
    (4991, "data_eng_fulltime"),  # Wayve - Data Engineer, Security Analytics
    (4993, "data_eng_fulltime"),  # Mindex - Data Engineer - Remote
    (4994, "data_eng_fulltime"),  # Evlo AI - Data Engineer
    (4996, "ml_eng_fulltime"),  # Early-stage AI - Machine Learning Engineer - LLMs / RL / AI Infra
    (4998, "ml_eng_fulltime"),  # Empire State Realty Trust - Applied AI Engineer
    (4999, "ml_eng_fulltime"),  # Junior AI Engineer
    (5002, "data_eng_fulltime"),  # Apple - ML Data Operations Engineer
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 194 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_194_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_194_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_194_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 194 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_194_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_194_run_results.json", flush=True)


if __name__ == "__main__":
    main()
