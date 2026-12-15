import argparse
import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_203_ROLES = [
    (5371, "backend"),          # Signet Jewelers - Software Engineering Intern, Digital Commerce
    (5373, "data_intern"),      # Barclays - Markets Quantitative Analyst Summer Internship Program 2028 New York
    (5375, "ml_eng_intern"),    # Tenet Healthcare - Corporate IT Intern - Summer 2027
    (5376, "data_intern"),      # Tenet Healthcare - Identity & Access Management Intern - Summer 2027
    (5377, "ml_eng_intern"),    # Tenet Healthcare - Cybersecurity Intern - Summer 2027
    (5378, "data_intern"),      # Intuitive - Data Engineering Intern
    (5381, "ml_eng_intern"),    # NVIDIA - Developer Technology Intern, AI - Summer 2027
    (5384, "ml_eng_intern"),    # Neuralink - Machine Learning Engineer Intern
    (5385, "ml_eng_intern"),    # NVIDIA - AI and Quant DevTech Engineering Intern – Summer 2027
    (5386, "ml_eng_intern"),    # SambaNova - ML Infrastructure Engineer Intern
    (5387, "backend"),          # Staples - Full Stack Software Engineer Intern
    (5391, "ml_eng_intern"),    # Jabil - Data Scientist Intern
    (5392, "data_intern"),      # Tombras - Data Science Intern
    (5393, "ml_eng_intern"),    # Microsoft - Research Intern - AI Systems Architecture and Efficient LLM Inference
    (5395, "data_eng_fulltime"), # Visa - Associate Data Engineer, AI Studio
    (5398, "swe_fulltime"),     # XPENG - Software Engineer - Computing Platform (New Graduate)
    (5399, "backend"),          # TikTok - Software Engineer - TikTok Search Engine
    (5403, "data_eng_fulltime"), # Horizon Hobby - Data Engineer
    (5404, "data_eng_fulltime"), # LinkedIn role (5404) - Data Engineer
    (5405, "data_eng_fulltime"), # TikTok USDS Joint Venture - Data Engineer, Video Platform
    (5406, "data_eng_fulltime"), # First American - Data Engineer (Remote)
    (5407, "data_eng_fulltime"), # The Home Depot - Online Data Engineer
    (5408, "data_eng_fulltime"), # CPS Energy - Data Engineer 2
    (5409, "data_eng_fulltime"), # Paylocity role (5409) - Agentic Data Engineer
    (5412, "ml_eng_fulltime"),  # Ayo Semiconductor - Machine Learning Engineer
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 203 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, nargs="*", default=None, help="Run specific job ID(s)")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_203_ROLES
    if args.job_id:
        wanted = set(args.job_id)
        roles_to_run = [(jid, p) for (jid, p) in COHORT_203_ROLES if jid in wanted]
        if not roles_to_run:
            print(f"Job IDs {args.job_id} not found in COHORT_203_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 203 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_203_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_203_run_results.json", flush=True)


if __name__ == "__main__":
    main()
