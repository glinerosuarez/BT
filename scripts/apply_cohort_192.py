import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_192_ROLES = [
    (4763, "backend"),  # Motorola - Software Engineering Intern
    (4765, "ml_eng_intern"),  # GlobalFoundries - AI Processor Hardware/Software Integration Engineer Intern
    (4767, "backend"),  # Brex - Software Engineer Intern
    (4769, "backend"),  # Bask - Backend Engineering Intern
    (4771, "backend"),  # Bask Health - Software Engineer Intern
    (4772, "backend"),  # Bask Health - Backend Engineer Intern
    (4773, "backend"),  # Bask - Software Engineering Intern
    (4775, "backend"),  # Zotec Partners - Software Engineer Intern, RCI
    (4776, "backend"),  # Zotec Partners - Software Engineer Intern
    (4777, "backend"),  # Unisys - Software Engineer Intern
    (4779, "data_intern"),  # Panera Bread - Data Science & AI Analytics Intern
    (4780, "ml_eng_intern"),  # Kiewit - Machine Learning Intern, Kiewit Data Services
    (4781, "backend"),  # Cisco - Software Engineer Intern, Embedded Systems I
    (4783, "backend"),  # Microsoft - Software Engineer: Security & Identity Intern Opportunities for University Students, Cambridge
    (4784, "ml_eng_intern"),  # Microsoft - Software Engineer, Teamwork Experiences Internship Opportunities
    (4785, "backend"),  # Microsoft - Software Engineer: Security & Identity Intern Opportunities for University Students, Redmond
    (4789, "ml_eng_intern"),  # TGS - Data Science Intern (R&T)
    (4790, "ml_eng_intern"),  # NeuroSpark AI - AI Inference & Training Framework Engineer Intern
    (4791, "backend"),  # Brex - Software Engineer, Intern (Summer 2027)
    (4792, "backend"),  # Epic - Software Development Intern
    (4793, "ml_eng_intern"),  # Tacit - Data Scientist Intern
    (4796, "data_intern"),  # Airbnb - Advanced Analytics Intern
    (4801, "swe_fulltime"),  # Rubrik - Software Engineer - Virtual Platform
    (4803, "backend"),  # The Home Depot - Software Engineer II - Backend (Remote)
    (4804, "ml_eng_fulltime"),  # Annapurna Labs - Software Development Engineer I, Inference models optimization, AWS Neuron Inference
    (4807, "data_eng_fulltime"),  # Itility - Software Engineer
    (4808, "ml_eng_fulltime"),  # Univera Healthcare - AI Engineer
    (4809, "data_eng_fulltime"),  # PubMatic - Data Engineer – Mobile Monetization – Big Data, GenAI & Mobile AdTech
    (4810, "data_eng_fulltime"),  # Richemont - Associate Analytics Engineer
    (4811, "data_eng_fulltime"),  # Mecka - Data & Infrastructure Engineer
    (4812, "data_eng_fulltime"),  # Velosio - Data Engineer
    (4813, "data_eng_fulltime"),  # Monster Energy - AI Data Engineer
    (4814, "data_eng_fulltime"),  # Calix - Data & AI Engineer
    (4815, "data_eng_fulltime"),  # SynergisticIT - Junior Software Engineer/Data Scientist (Remote)
    (4817, "data_eng_fulltime"),  # Employment Type: Full-Time - Data Engineer
    (4819, "ml_eng_fulltime"),  # Data Scientist
    (4821, "ml_eng_fulltime"),  # Parallel Web Systems - Early Career Research Engineer
    (4823, "data_eng_fulltime"),  # RADcube - Data & AI Engineer
    (4824, "ml_eng_fulltime"),  # Software AI Engineer
    (4825, "ml_eng_fulltime"),  # CVS Health - Data Scientist - Pharmacy Benefits
    (4826, "ml_eng_fulltime"),  # Excellus BCBS - AI Engineer
    (4828, "ml_eng_fulltime"),  # Apple - Software Development Engineer, Vision Products Software
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 192 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_192_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_192_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_192_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 192 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_192_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_192_run_results.json", flush=True)


if __name__ == "__main__":
    main()
