import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_191_ROLES = [
    (4651, "backend"),  # Western Digital - Software Engineering Intern
    (4652, "data_intern"),  # Art of Problem Solving - Data Science Intern
    (4653, "data_intern"),  # Welltower - Cyber Security Intern
    (4654, "ml_eng_intern"),  # Vooma - Software Engineering Intern
    (4655, "backend"),  # Uplimit - Software Engineer Intern
    (4658, "ml_eng_intern"),  # SRC, Inc - Machine Learning Engineer Intern
    (4659, "backend"),  # Skydio - Middleware Software Engineer Intern
    (4660, "backend"),  # SimVentions - Software Development Intern
    (4662, "data_intern"),  # SemiAnalysis - Data Engineer Intern
    (4663, "backend"),  # Palantir Technologies - Software Engineer Intern, Data Connectors
    (4664, "backend"),  # Operio - Software Engineering Intern
    (4665, "backend"),  # Operio - Software Engineering Intern
    (4666, "ml_eng_intern"),  # Jabil - AI Agent Developer Intern, Supply Chain IT - AI & Enablement
    (4667, "backend"),  # North Texas Family Health - Software Engineering Intern
    (4668, "backend"),  # Mindsmith - Software Engineering Intern
    (4669, "backend"),  # Ixana - Embedded Software Engineer Intern, Wearables and IoT
    (4670, "backend"),  # Invitation-charter - Software Engineer Intern
    (4671, "ml_eng_intern"),  # International - Artificial Intelligence/Machine Learning Intern
    (4672, "ml_eng_intern"),  # Hook Music - Machine Learning Engineering Intern, Recommendation Systems
    (4673, "ml_eng_intern"),  # Headstarter - Software Engineering Intern, Agents & FE
    (4674, "data_intern"),  # Grey State Apparel - Data Analyst Intern
    (4675, "ml_eng_intern"),  # General Motors - Machine Learning Engineer Intern, Embodied AI
    (4676, "ml_eng_intern"),  # Elas - Data Science Intern
    (4677, "backend"),  # REGENT - Embedded Software Engineering Intern
    (4678, "ml_eng_intern"),  # Diffuse Bio - Software Engineering Intern
    (4683, "backend"),  # Waymo - Software Engineer Intern, Multiverse
    (4684, "data_intern"),  # Walmart - Data Science & Data Analytics Intern, Last Mile Delivery
    (4685, "backend"),  # T-Mobile - Software Engineer Intern, T-Ads
    (4686, "backend"),  # T-Mobile - Software Engineer Intern
    (4687, "ml_eng_intern"),  # Roche - Assay Bioinformatics Intern, CSI
    (4691, "ml_eng_intern"),  # Kiewit - Machine Learning Intern, Kiewit Data Services
    (4692, "ml_eng_intern"),  # Johns Hopkins APL - AI & Data Science Intern, Analytic Capabilities
    (4694, "data_intern"),  # Philadelphia Gas Works - Data and Analytics Intern
    (4695, "backend"),  # National Information Solutions Cooperative - Software Development Intern
    (4696, "backend"),  # National Information Solutions Cooperative - Software Development Intern
    (4697, "data_intern"),  # Invesco - Real Estate Intern, Data Science
    (4700, "backend"),  # Palantir Technologies - Software Engineer Intern, Connectivity Platform and Product
    (4701, "backend"),  # Atoms - Robotics Software Engineer Intern
    (4702, "backend"),  # Altheros Capital - Tech Team Lead Intern
    (4704, "data_intern"),  # Kenworth Truck Co. - Data Engineering Intern
    (4705, "backend"),  # Palantir Technologies - Software Engineer, Internship - Data Connectors
    (4707, "swe_fulltime"),  # As AI scales, so does data. Every interaction, every model, every system generates data that must be stored, managed, and made accessible over time. That’s where we come in. - WD is building the infrastructure behind the AI-driven data economy.
    (4708, "ml_eng_intern"),  # Seagate Technology - Generative AI & Machine Learning Engineering Intern (Summer 2027)
    (4709, "data_intern"),  # Rambus - Product Engineering Intern
    (4710, "ml_eng_intern"),  # Roche - 2027 Summer Intern - CSI-Assay Bioinformatics
    (4711, "data_intern"),  # WEP Clinical - IT Intern - AI & Transformation
    (4712, "ml_eng_intern"),  # General Motors - 2027 Summer Intern - Machine Learning Engineer, Embodied AI
    (4713, "backend"),  # Palantir Technologies - Software Engineer, Intern - Connectivity Platform and Product
    (4714, "backend"),  # Palantir Technologies - Software Engineer, Intern - Connectivity Platform and Product
    (4716, "backend"),  # Epic - Software Development Intern
    (4717, "ml_eng_intern"),  # Artmac - Agentic AI Engineering Intern
    (4718, "ml_eng_intern"),  # Jabil - AI Agent Developer Intern (Supply Chain IT - AI & Enablement)
    (4720, "ml_eng_intern"),  # Braintrust - AI Software Development Intern, Internship-to-Hire (Remote, Iowa-Based)
    (4721, "backend"),  # T-Mobile - Summer 2027 T-Ads Software Engineering Internship
    (4722, "data_intern"),  # Enveda - Data Science Intern
    (4724, "ml_eng_fulltime"),  # Job Title: Data Scientist - The ideal candidate will have strong analytical and problem-solving skills, hands-on experience with data science tools, and the ability to transform complex datasets into actionable business insights.
    (4727, "ml_eng_intern"),  # Artmac - Computer Vision Engineering Intern
    (4729, "backend"),  # Affirm - Software Engineer II, Backend
    (4732, "backend"),  # Uber - Software Engineer II
    (4734, "backend"),  # Flowcode - Applied AI Engineer: Solutions & Infrastructure
    (4739, "ml_eng_fulltime"),  # Backed by top-tier VCs with 8-figure funding, the business already works with frontier labs and Fortune 500 companies and is scaling profitably. The team is around 25 people, made up of researchers, engineers and operators from Google DeepMind, Meta, AWS and leading AI startups. - A fast-growing AI data infrastructure startup in San Francisco is hiring a Research Engineer. The company builds the environments, tasks and evaluations that frontier AI labs use to train and test AI agents.
    (4740, "swe_fulltime"),  # Eloquent AI - AI Engineer, Platform
    (4741, "ml_eng_fulltime"),  # OneClick.ai - Software Developer-Artificial Intelligent/Machine Learning
    (4742, "data_eng_fulltime"),  # Capital Partners is based in Fairbanks, Alaska, and is known for its mentoring approach and supportive work environment. The company emphasizes employee development, team collaboration, and flexibility. - Data Engineer - Remote
    (4745, "data_eng_fulltime"),  # Northwestern Mutual - Data Engineer
    (4746, "data_eng_fulltime"),  # Experience: 3+ Years - Job Title: Cloud Data Engineer
    (4747, "data_eng_fulltime"),  # Climate First Bank - Data Engineer
    (4749, "data_eng_fulltime"),  # Comcast - Data Engineer 2 - Freewheel
    (4751, "data_eng_fulltime"),  # Pacific Gas and Electric Company - Data Platform Engineer
    (4758, "ml_eng_fulltime"),  # Circadia Health - Forward Deployed AI Engineer
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 191 approved roles")
    parser.add_argument("--start-idx", type=int, default=1, help="1-based index to start running from")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of roles to run")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    parser.add_argument("--job-id", type=int, default=None, help="Run a single job by its ID")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_191_ROLES
    if args.job_id:
        roles_to_run = [(jid, p) for (jid, p) in COHORT_191_ROLES if jid == args.job_id]
        if not roles_to_run:
            print(f"Job ID {args.job_id} not found in COHORT_191_ROLES. Exiting.")
            sys.exit(1)

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 191 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_191_run_results.json")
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

    print("\nExecution finished. Summary recorded to /tmp/cohort_191_run_results.json", flush=True)


if __name__ == "__main__":
    main()
