import json
import sys
import time
from pathlib import Path

from job_hunter.config import load_settings
from job_hunter.storage import JobStore
from job_hunter.apply.service import build_application_service

REPLAY_ROLES = [
    (5210, "backend"),           # Amperity - Software Development Engineer Intern
    (5211, "backend"),           # Snowflake - Software Engineer Intern, Database Engineering
    (5212, "ml_eng_intern"),     # Snowflake - Software Engineer Intern, AI/ML
    (5225, "ml_eng_intern"),     # OpusClip - AI Research Intern
    (5221, "data_intern"),       # Compassion International - 2027 Summer Internship
    (5205, "data_intern"),       # Piper Sandler - Data Engineering Intern
    (5217, "data_intern"),       # Piper Sandler - 2027 Summer Internship Program – Data Engineering
    (5241, "data_eng_fulltime"), # Specialized Bicycle Components - Early Career Data Engineer
]


def main():
    job_ids = set(int(x) for x in sys.argv[1:]) if len(sys.argv) > 1 else None
    roles = [(jid, p) for (jid, p) in REPLAY_ROLES if job_ids is None or jid in job_ids]

    settings = load_settings(load_dotenv=True)
    store = JobStore(settings.db_path)
    service = build_application_service(settings=settings, store=store)

    results = []
    out_file = Path("/tmp/cohort_198_replay_results.json")
    total = len(roles)
    print(f"Replaying {total} fixed Cohort 198 roles...\n", flush=True)

    for idx, (job_id, target_profile) in enumerate(roles, 1):
        job = store.get_job_for_application(job_id)
        if not job:
            continue
        company = job["company"]
        title = job["title"]
        print(f"[{idx}/{total}] Job {job_id} | {company} - {title} | profile={target_profile}", flush=True)
        existing = store._conn.execute(
            "SELECT id FROM application_runs WHERE job_id = ? AND status = 'submitted' ORDER BY id DESC LIMIT 1",
            (job_id,),
        ).fetchone()
        if existing is not None:
            print(f"  -> Already submitted in Run {existing['id']}. Skipping.\n", flush=True)
            continue

        start_t = time.time()
        try:
            run = service.submit_job(job_id=job_id, profile_name=target_profile, force=True)
            elapsed = time.time() - start_t
            db_row = store._conn.execute(
                "SELECT blocked_reason FROM application_runs WHERE id = ?",
                (run.application_run_id,),
            ).fetchone()
            blocker = db_row["blocked_reason"] if db_row else None
            print(f"  -> Run {run.application_run_id} completed in {elapsed:.1f}s: status={run.status}, adapter={run.adapter_name}, blocker={blocker}\n", flush=True)
            results.append({
                "job_id": job_id,
                "company": company,
                "title": title,
                "profile": target_profile,
                "run_id": run.application_run_id,
                "status": run.status,
                "adapter": run.adapter_name,
                "blocker": blocker,
                "elapsed_seconds": round(elapsed, 1),
            })
            out_file.write_text(json.dumps(results, indent=2))
        except Exception as e:
            elapsed = time.time() - start_t
            print(f"  -> Exception after {elapsed:.1f}s: {e}\n", flush=True)

    print("Replay finished. Results in /tmp/cohort_198_replay_results.json", flush=True)


if __name__ == "__main__":
    main()
