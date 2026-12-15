import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_189_ROLES = [
    (4472, "data_intern"),  # Zoox - Data Science Intern
    (4473, "ml_eng_intern"),  # Trimble - AI Automation Intern
    (4474, "backend"),  # The New York Times - Backend Engineering Intern
    (4475, "data_intern"),  # T-Mobile - Data Engineering Intern
    (4476, "backend"),  # Shure - Application Software Development Intern 🛂
    (4477, "ml_eng_intern"),  # Alaska Airlines - Software Engineer Intern
    (4478, "backend"),  # Shure - Cloud Software Engineering Intern 🛂
    (4480, "ml_eng_intern"),  # Rivian - ML AI Motor Controls Algorithm Intern
    (4481, "ml_eng_intern"),  # Parspec - Applied AI Engineer Intern
    (4482, "data_intern"),  # Invitation-charter - Data Science Intern
    (4483, "backend"),  # Invitation-charter - Software Engineer Intern
    (4484, "backend"),  # Intercontinental Exchange, Inc. - Software Engineering Intern
    (4485, "ml_eng_intern"),  # Enovation Controls - Embedded Machine Learning Engineer Intern
    (4486, "backend"),  # Enovation Controls - Manufacturing Software Engineer Intern
    (4487, "backend"),  # DocuSign - Software Engineering Intern, Self-Service Directory Diagnostics 🛂
    (4489, "backend"),  # T-Mobile - Software Engineering Intern
    (4490, "backend"),  # Match Group - Backend Engineer Intern
    (4491, "data_intern"),  # Match Group - Data Scientist Intern
    (4492, "ml_eng_intern"),  # Match Group - Machine Learning Engineer Intern
    (4494, "backend"),  # Talos - Software Engineer Intern, RFQ
    (4495, "backend"),  # Talos - Software Engineer Intern, Dealer
    (4496, "backend"),  # AfterQuery - Software Engineering Intern
    (4497, "data_intern"),  # T-Mobile - Summer 2027 Data Engineering Internship
    (4498, "data_intern"),  # Tenet Healthcare - Data Engineer Intern – Summer 2027 – Onsite in Dallas, TX
    (4499, "ml_eng_intern"),  # Job Overview - We are seeking an enthusiastic and motivated Artificial Intelligence / Machine Learning Engineer 2 – Intern to support the State of Texas
    (4500, "data_intern"),  # Atlas Copco Group - Business Intelligence Intern - Rock Hill, SC
    (4501, "ml_eng_intern"),  # Trimble Inc. - AI Automation Intern
    (4503, "backend"),  # Tinder - Backend Engineer Intern
    (4505, "ml_eng_intern"),  # Tinder - Machine Learning Engineer Intern
    (4506, "ml_eng_intern"),  # T-Mobile - Summer 2027 AI Engineering Internship
    (4507, "backend"),  # DataRobot - Software Design Engineer Intern
    (4508, "backend"),  # T-Mobile - Summer 2027 Software Engineering Internship
    (4509, "ml_eng_intern"),  # SPX Technologies - Software Engineering Generative AI Intern
    (4510, "data_intern"),  # Tinder - Data Scientist Intern
    (4511, "data_intern"),  # Schneider - Data Science Intern - Summer 2027
    (4514, "ml_eng_intern"),  # Moody's Corporation - Applied AI & Analytics Summer Intern
    (4515, "backend"),  # Torentify - Software Engineer - 100% Remote
    (4518, "swe_fulltime"),  # Torentify - Software Engineer (Entry-Level) - Remote Opportunity
    (4520, "data_eng_fulltime"),  # Ovative Group - Analyst, Data & Software Engineer
    (4524, "swe_fulltime"),  # Nationwide - Engineer, Software Engineer
    (4525, "data_eng_fulltime"),  # Talent Acquisition Specialist Americas & US. - AI Data Engineer
    (4526, "ml_eng_fulltime"),  # Federal Express Corporation - AI Engineer I
    (4528, "swe_fulltime"),  # About Keyfactor - Our mission is to securely connect the world: humans, machines, and AI. Keyfactor is the leader in trust infrastructure for AI and machines, helping the world's largest enterprises and government agencies take control of the cryptographic identities that safeguard every digital interaction. Behind the platform is a global team of people who care deeply about the work and each other. We move fast, think big, and show up for one another every day. If you're looking for work that matters and a team that brings out your best, we hope you'll trust your future with Keyfactor!
    (4530, "ml_eng_fulltime"),  # Smart Circle International - AI Engineer
    (4531, "data_eng_fulltime"),  # Gotham Technology Group - Junior Data Engineer
    (4532, "data_eng_fulltime"),  # Department: IT – Enterprise Data & Analytics - Data Engineer
    (4533, "data_eng_fulltime"),  # Numerator - Data Engineer II
    (4534, "data_eng_fulltime"),  # Amazon - Data Engineer I, Secure Third Party Tools (S3T)
    (4535, "data_eng_fulltime"),  # Mod Op - Mid-Level Data Engineer
    (4536, "data_eng_fulltime"),  # Chubb - Data Engineer
    (4537, "data_eng_fulltime"),  # Capgemini - Data Engineer - Snowflake
    (4538, "data_eng_fulltime"),  # Responsibilities: - Resource 1’s client is in need of a Data Engineer for a permanent position with our client in the North Suburbs. Individual will need to be local and able to work onsite in Glenview, IL. Position will focus on developing and supporting ETL pipelines using AWS services. Individual will interact with other departments within the organization so strong communication skills are required.
    (4539, "data_eng_fulltime"),  # Rowan Digital Infrastructure - Data Engineer, Operations Analytics
    (4540, "data_eng_fulltime"),  # FIS - Data Engineer
    (4544, "ml_eng_fulltime"),  # Orbital - AI Ops Engineer (GTM)
    (4545, "ml_eng_fulltime"),  # We are looking for a motivated Junior AI Engineer to join our team in Atlanta, GA. If you have hands-on experience with Python, Generative AI, cloud technologies, and data engineering, this is a great opportunity to work on innovative AI-powered solutions! - Position: Junior AI Engineer
    (4546, "ml_eng_fulltime"),  # Tekgence Inc - Junior AI Application Engineer
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 189 roles")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of jobs to run")
    parser.add_argument("--job-id", type=int, default=None, help="Run only specific job ID")
    parser.add_argument("--start-idx", type=int, default=1, help="Start from 1-based index")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_189_ROLES
    if args.job_id:
        roles_to_run = [r for r in roles_to_run if r[0] == args.job_id]

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 189 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_189_run_results.json")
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
