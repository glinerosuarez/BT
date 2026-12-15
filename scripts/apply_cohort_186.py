import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

COHORT_186_ROLES = [
    (4201, "ml_eng_intern"),  # TWG Global - AI Engineering Intern
    (4203, "ml_eng_intern"),  # Trimble - AI Developer Intern
    (4205, "backend"),  # T-Mobile - Software Engineering Intern
    (4206, "backend"),  # T-Mobile - T-Ads Software Engineering Intern
    (4207, "data_intern"),  # Simon Property Group - Data Engineering Intern
    (4208, "data_intern"),  # RGA Reinsurance Company - Data Analyst Intern
    (4210, "ml_eng_intern"),  # Nex - Software Engineer Intern, Sports & Fitness Game Development
    (4213, "ml_eng_intern"),  # JM Family Enterprises - AI & Decision Science Intern
    (4214, "ml_eng_intern"),  # Hewlett Packard (HP) - Software Engineering Intern, Product & Developer Productivity
    (4215, "ml_eng_intern"),  # Hewlett Packard (HP) - Software Engineering Intern, AIML Platform
    (4216, "backend"),  # GreatAmerica Financial Services - Software Engineer Intern
    (4217, "backend"),  # ENFOS - Software Engineer Intern
    (4221, "data_intern"),  # Dairyland Power Cooperative - Energy Data Analyst Intern
    (4224, "ml_eng_intern"),  # JM Family Enterprises - AI Center of Excellence Delivery Team Intern
    (4229, "backend"),  # SWBC - Software Engineering Intern
    (4232, "ml_eng_intern"),  # Shield - Software Engineer Intern
    (4234, "data_intern"),  # Maricopa Association of Governments - Socioeconomic Data Intern
    (4235, "ml_eng_intern"),  # onepot - Research Intern, Machine Learning
    (4236, "ml_eng_intern"),  # NVIDIA - AI Compiler and Kernel Intern
    (4237, "data_intern"),  # Momentive - Data Science Intern, Enterprise Reporting & Analytics
    (4238, "ml_eng_intern"),  # Micron Technology - AI Engineering Intern, SMAI TD
    (4240, "ml_eng_intern"),  # Micron Technology - SSD Firmware Intern, CICD
    (4249, "data_intern"),  # Eurofins - Business Intelligence Intern
    (4253, "backend"),  # CWAN - Software Development Intern
    (4258, "backend"),  # Axos Bank - Software Development Intern
    (4259, "data_intern"),  # Axos Bank - AI Engineer Intern
    (4265, "data_intern"),  # Clean Harbors - Software & Field Technology Intern
    (4269, "data_intern"),  # Arine - Data Services Intern
    (4274, "ml_eng_intern"),  # Trimble Inc. - AI Developer Intern
    (4275, "ml_eng_intern"),  # Trimble Inc. - AI Developer Intern
    (4276, "ml_eng_intern"),  # Engramme - Machine Learning Engineer (Co-op / extended internship)
    (4277, "backend"),  # Engramme - Back-End Software Engineer (Co-op / extended internship)
    (4278, "ml_eng_intern"),  # RoboForce - Machine Learning Engineer Intern, AI & Robotics
    (4281, "data_intern"),  # Resideo - Data Science Intern - Summer 2027
    (4282, "ml_eng_intern"),  # Samsung Research America (SRA) - 2027 Spring/Summer Intern, Agentic AI Solutions
    (4285, "backend"),  # Engramme - Full-Stack Software Engineer (Co-op / extended internship)
    (4287, "ml_eng_intern"),  # Starkey Hearing - Algorithms Intern
    (4288, "backend"),  # Commonwealth Fusion Systems - Intern - Software Engineer - Summer 2027
    (4289, "data_intern"),  # KB Signaling - Intern, Data Scientist (Summer 2027)
    (4292, "ml_eng_intern"),  # Southeast Toyota Distributors, LLC - AI & Decision Science Intern
    (4293, "data_intern"),  # NLP Logix - Summer Intern - AI & Technology
    (4294, "ml_eng_intern"),  # Samsung Research America (SRA) - 2027 Summer Intern, Generative AI based Imaging and Video R&D
    (4297, "ml_eng_fulltime"),  # Tyler Technologies - ML/AI Data and Cloud Engineer
    (4298, "data_eng_fulltime"),  # Toppan Merrill - Data Engineer, AI Backend
    (4299, "backend"),  # BeaconFire is based in Central NJ - Artificial Intelligence Engineer
    (4302, "backend"),  # Infosys - Java Backend Developer
    (4304, "data_eng_fulltime"),  # Backend Software Engineer / Backend Data Engineer (Robotics Start-Up)
    (4305, "data_eng_fulltime"),  # Representante de ventas y servicio en United Airlines - Data Engineer
    (4309, "swe_fulltime"),  # MiniMed - Software Engineer II
    (4310, "data_eng_fulltime"),  # Key Responsibilities - Develop, maintain, and monitor scalable data pipelines
    (4311, "data_eng_fulltime"),  # Junior Data Engineer / Entry-Level Data Engineer
    (4312, "data_eng_fulltime"),  # TikTok - Machine Learning Engineer, Data Mining (Ads Core)
    (4313, "data_eng_fulltime"),  # Discount Tire - Data Engineer I
    (4314, "data_eng_fulltime"),  # Apexon - Data Engineer
    (4316, "data_eng_fulltime"),  # Promantus Inc - Data Engineer
    (4317, "data_eng_fulltime"),  # Prominence Advisors - Data Engineer
    (4318, "data_eng_fulltime"),  # STONEGATE TECHNOLOGIES LLC - AWS Data Engineer with AI Skills
    (4319, "data_eng_fulltime"),  # HCA Healthcare - Data Engineer
    (4320, "data_eng_fulltime"),  # Software Engineer - Crypto Data Foundations
    (4322, "ml_eng_fulltime"),  # Machine Learning Engineer
    (4324, "ml_eng_fulltime"),  # The Home Depot - MACHINE LEARNING ENGIENEER II (REMOTE)
]

def main():
    parser = argparse.ArgumentParser(description="Apply to Cohort 186 roles")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of jobs to run")
    parser.add_argument("--job-id", type=int, default=None, help="Run only specific job ID")
    parser.add_argument("--start-idx", type=int, default=1, help="Start from 1-based index")
    parser.add_argument("--skip-submitted", action="store_true", default=True, help="Skip already submitted jobs")
    args = parser.parse_args()

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    roles_to_run = COHORT_186_ROLES
    if args.job_id:
        roles_to_run = [r for r in roles_to_run if r[0] == args.job_id]

    if args.start_idx > 1:
        roles_to_run = roles_to_run[args.start_idx - 1 :]

    if args.limit:
        roles_to_run = roles_to_run[: args.limit]

    total = len(roles_to_run)
    print(f"Starting Cohort 186 execution for {total} roles...\n", flush=True)

    results_file = Path("/tmp/cohort_186_run_results.json")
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
