import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_188_ROLES = [
    (4394, "backend"),  # DwyerOmega - Software Engineer Intern
    (4395, "backend"),  # Zoox - Software Engineer Intern, Software Systems
    (4396, "data_intern"),  # Walmart - Data Science Intern, Last Mile Delivery
    (4397, "backend"),  # Tyler Technologies - Software Development Intern
    (4400, "ml_eng_intern"),  # Lyte AI - Software Engineering Intern
    (4401, "ml_eng_intern"),  # Shield - Software Engineer Co-op
    (4402, "ml_eng_intern"),  # Palantir Technologies - Software Engineer Intern, Sovereign AI Systems
    (4404, "data_intern"),  # NCR Atleos - Data Science Intern
    (4405, "backend"),  # Light & Wonder - Software Engineering Intern
    (4406, "data_intern"),  # JM Family Enterprises - Data Engineering Intern
    (4407, "backend"),  # Hearst - Software Engineer Intern
    (4408, "ml_eng_intern"),  # Golden Analytics - Software Engineer Intern
    (4411, "ml_eng_intern"),  # CrowdStrike - Intelligence Intern
    (4412, "data_intern"),  # Constellation Brands - AI Innovation Intern
    (4413, "ml_eng_intern"),  # Concord Advice - Data Scientist Intern
    (4414, "ml_eng_intern"),  # ASM - Product Intelligence Engineering Intern, AI/ML
    (4416, "ml_eng_intern"),  # APEX Analytix - Data Science Intern
    (4417, "data_intern"),  # APEX Analytix - Data Engineering Intern
    (4418, "data_intern"),  # Tenet Healthcare - Data Engineer Intern
    (4422, "data_intern"),  # JM Family Enterprises - Software Engineer Intern
    (4423, "backend"),  # STARKEY DE MÉXICO - Software Engineering Intern
    (4424, "backend"),  # ViaSat - Software Engineer Intern
    (4425, "data_intern"),  # Noblis - Data Science and Innovation Intern
    (4426, "data_intern"),  # JM Family Enterprises, Inc. - Data Engineering Intern
    (4427, "ml_eng_intern"),  # Daiichi Sankyo - Data Scientist and AI Developer Intern
    (4429, "data_intern"),  # Zoox - Information Technology & Applications Intern [Summer 2027]
    (4431, "ml_eng_intern"),  # Palantir Technologies - Software Engineer, Internship - Sovereign AI Systems
    (4432, "backend"),  # Deltek - Software Engineering Intern
    (4433, "ml_eng_intern"),  # NVIDIA - Deep Learning Scientist Intern, LLM, Multimodal and Agentic AI - Summer 2027
    (4434, "ml_eng_intern"),  # Eluvio - Last Minute AI-Machine Learning Summer Internship (Gen AI - Multimodal)
    (4436, "ml_eng_intern"),  # Nooks - Software Engineer, Intern
    (4437, "backend"),  # Zoox - Software Engineer Intern, Software Systems [Summer 2027]
    (4438, "ml_eng_intern"),  # ASM - Intern, Product Intelligence Engineering (AI/ML)
    (4440, "backend"),  # Zoox - Software Engineer Intern, Software Platforms & Product [Summer 2027]
    (4441, "data_intern"),  # The J.M. Smucker Co. - Data Science Intern, Summer 2027
    (4444, "backend"),  # Air Apps - Backend Engineer - Typescript
    (4446, "swe_fulltime"),  # Stellantis - Software Engineer - Connected Vehicle Data
    (4449, "ml_eng_fulltime"),  # Federal Express Corporation - AI Engineer I
    (4451, "data_eng_fulltime"),  # Torentify - Data Engineer - Remote
    (4452, "data_eng_fulltime"),  # Amazon - Data Engineer, Amazon Security Experience
    (4453, "data_eng_fulltime"),  # Talent Glider - Data Engineer
    (4454, "data_eng_fulltime"),  # HIRECLOUT - Data Engineer
    (4455, "data_eng_fulltime"),  # Responsibilities: - Data Engineer
    (4456, "data_eng_fulltime"),  # Zodiac Solutions, Inc - Supply Chain Data Engineer
    (4457, "data_eng_fulltime"),  # Adept Consulting Services, Inc. - Data Engineer and Insights Analyst
    (4458, "data_eng_fulltime"),  # Alpine Bank - Data Engineer I
    (4459, "ml_eng_fulltime"),  # ADP - Machine Learning Engineer
    (4460, "ml_eng_fulltime"),  # Key Responsibilities - Junior Machine Learning Engineer
    (4461, "ml_eng_fulltime"),  # About AI For Leaders - Machine Learning Engineer (Associate)
    (4463, "ml_eng_fulltime"),  # Job Description: - AI Application Engineer
    (4465, "ml_eng_fulltime"),  # Tesla - Machine Learning Engineer, Maps & Navigation, Robotaxi
    (4469, "ml_eng_fulltime"),  # BioSpace - AI Data Science Analyst
    (4471, "swe_fulltime"),  # Apple - Software Development Engineer
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 188 roles")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of jobs to run")
    parser.add_argument("--job-id", type=int, default=None, help="Run only specific job ID")
    parser.add_argument("--start-idx", type=int, default=1, help="Start from 1-based index")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_188_ROLES
    if args.job_id:
        roles_to_run = [r for r in roles_to_run if r[0] == args.job_id]

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 188 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_188_run_results.json")
    results = []
    if results_file.exists():
        try:
            results = json.loads(results_file.read_text())
        except Exception:
            results = []

    for idx, (job_id, profile) in enumerate(roles_to_run, 1):
        job = store.get_job_for_application(job_id)
        company = job["company"] if job else "Unknown Company"
        title = job["title"] if job else "Unknown Title"
        source = job["source"] if job else "unknown"

        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | source={source} | profile={profile}", flush=True)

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
            run = service.submit_job(job_id=job_id, profile_name=profile, force=True)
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
                "profile": profile,
                "run_id": run_id,
                "status": status,
                "adapter": adapter,
                "blocker": blocker,
                "elapsed": elapsed,
            })
        except Exception as exc:
            print(f"  -> Execution exception for Job {job_id}: {exc}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": profile,
                "run_id": None,
                "status": "error",
                "adapter": "unknown",
                "blocker": str(exc),
                "elapsed": 0,
            })

        results_file.write_text(json.dumps(results, indent=2))

    print(f"\nExecution finished. Summary recorded to {results_file}", flush=True)

if __name__ == "__main__":
    main()
