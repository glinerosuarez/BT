import argparse
import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_204_ROLES = [
    (5419, "data_eng_fulltime"),  # anthropic - Accounting Analytics & BI Engineer
    (5435, "data_eng_fulltime"),  # anthropic - Data Engineer, Billing & Payments
    (5436, "data_eng_fulltime"),  # anthropic - Data Engineer, Product
    (5437, "data_eng_fulltime"),  # anthropic - Data Foundations, GTM Systems
    (5486, "data_eng_fulltime"),  # anthropic - Security Data Engineer
    (5503, "ml_eng_intern"),      # Solidigm - AI Software Engineer Intern
    (5505, "data_intern"),        # PatientPoint - Data Governance Engineer Intern
    (5506, "backend"),            # Paccar - Advanced Controls Intern, Automated Vehicle Diagnostics
    (5507, "data_intern"),        # Cisco - Data Engineer I Intern
    (5508, "backend"),            # Blacksmith - Software Engineering Intern
    (5509, "data_intern"),        # Anduril - Business Systems Engineer Intern, AES
    (5510, "data_intern"),        # Sallie Mae - Analytics Intern
    (5511, "ml_eng_intern"),      # Netic - Software Engineer Intern
    (5512, "backend"),            # Member Solutions - Software Engineer Intern
    (5513, "ml_eng_intern"),      # KLA - Engineering AI Analytics for Robotics Intern
    (5515, "backend"),            # Dairyland Power Cooperative - Software Engineering Intern
    (5518, "ml_eng_intern"),      # Citi - Markets Analyst Intern, Quantitative Analysis
    (5521, "backend"),            # Atoms - Software Engineering Intern
    (5522, "backend"),            # ASML - Software Engineer Intern
    (5526, "data_intern"),        # Genentech - Service Data and Analytics Intern
    (5527, "data_intern"),        # Barclays - Markets Quantitative Analyst Intern
    (5560, "data_intern"),        # Sallie Mae - Analytics Summer Internship
    (5561, "ml_eng_intern"),      # Boston Children's Hospital - CHIP Summer 2027 Internship in Computational Health Informatics & AI
    (5562, "backend"),            # SpaceJobs.Now - Summer 2027 - Software Engineering Internship at CesiumAstro
    (5564, "backend"),            # SpaceJobs.Now - Software Engineering, Operating Systems Internship (Summer 2027) at Apex
    (5565, "backend"),            # SpaceJobs.Now - Flight Software Engineering Internship (Summer 2027) at Apex
    (5571, "backend"),            # Volaren - Software Engineer
    (5572, "ml_eng_intern"),      # Neuromorphic - Robotics Learning Intern
    (5574, "data_eng_fulltime"),  # Aktoria Robotics - Data Infrastructure Engineer
    (5578, "ml_eng_intern"),      # CTGT - Research Intern: Interpretability & Reliability (Summer 2027)
    (5595, "data_eng_fulltime"),  # Zscaler - Software Development Engineer
    (5596, "swe_fulltime"),       # Air Space Intelligence - Fullstack Engineer
    (5604, "ml_eng_fulltime"),    # Comcast - Machine Learning Engineer 2 - Freewheel
    (5605, "backend"),            # Blacksmith - Software Engineering Intern
    (5606, "data_intern"),        # Revantage, a Blackstone Portfolio Company - Insurance Technology & AI Analytics Intern, Summer 2027
    (5607, "ml_eng_intern"),      # CrowdStrike - AI Research Launch Intern
]


def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 204 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, nargs="*", default=None, help="Run specific job ID(s)")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_204_ROLES
    if args.job_id:
        wanted = set(args.job_id)
        roles_to_run = [(jid, p) for (jid, p) in COHORT_204_ROLES if jid in wanted]
        if not roles_to_run:
            print(f"Job IDs {args.job_id} not found in COHORT_204_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 204 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_204_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_204_run_results.json", flush=True)


if __name__ == "__main__":
    main()
