# Quickstart: TypeSafe AI Jev Orchestrator

## 1. Prerequisites
- Python 3.11+
- Working directory: `/Users/gabriel.linero/repos/job-hunter-orchestrator`
- Valid `TYPESAFE_API_KEY` set in your `.env` file.

## 2. Install Dependencies
```bash
uv pip install typesafe-sdk
```

## 3. Environment Configuration
Ensure `.env` contains:
```ini
TYPESAFE_API_KEY=your_typesafe_api_key_here
JOB_HUNTER_ORCHESTRATOR_PROVIDER=typesafe_ai
JOB_HUNTER_JEV_MODEL=jev-v1
```

## 4. Run Candidate Decisioning Cycle
To run a batch evaluation of candidate jobs using the Jev System One orchestrator:
```bash
uv run python -m job_hunter.orchestrator.cli evaluate-candidates --date 2026-09-30
```

## 5. Verify Output
Decisions are persisted into `job_hunter.db`. Inspect the decisions:
```bash
sqlite3 job_hunter.db "SELECT j.id, j.title, w.status, w.selected_profile, w.decision_rationale FROM workflow_items w JOIN jobs j ON w.job_id = j.id ORDER BY w.updated_at DESC LIMIT 10;"
```

## 6. Run Unit Tests
```bash
uv run pytest tests/test_jev_orchestrator.py -v
```
