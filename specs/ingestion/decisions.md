# Architectural & Policy Decisions: Ingestion

## Run ID Foreign Key on Jobs

### Decision: Ingestion Run Identification on Jobs Table
- **Context**: The user requested a direct foreign key / run ID column on the `jobs` table to quickly filter persisted jobs by their ingestion run without relying on timestamp intervals or subqueries.
- **Approved Schema Change**:
  - Add `run_id INTEGER REFERENCES run_logs(id)` to the `jobs` table schema.
  - Create index `idx_jobs_run_id ON jobs(run_id)`.
  - Maintain automatic schema migration in `Storage._ensure_column("jobs", "run_id", "INTEGER REFERENCES run_logs(id)")`.
  - Update `pipeline.py` to tag persisted jobs with the newly generated `run_log_id` when `store.log_run(outcome)` completes.
- **Approved Backfill**:
  - Backfill `run_id = 167` for the last 97 ingested jobs (IDs 2580 to 2676).
- **Date Approved**: 2026-10-02
- **Rationale**: Approved directly by user request to simplify filtering and analytical queries across ingestion cycles.

## LinkedIn Search Page Right-Pane Repost Detection & Purge

### Decision: Scoped Right-Pane Metadata Detection & Purging Reposted Jobs
- **Context**: Ingested LinkedIn jobs (e.g. IDs 2588, 2594, 2596) displayed as fresh on search cards and unauthenticated guest view ("Posted 20 hours ago"), but in authenticated search details pane displayed "Reposted 20 hours ago". The scraper's previous repost check only inspected the first 60 lines of the full search page body, missing the right-hand details pane.
- **Approved Changes**:
  - Add `SEARCH_PANE_STATUS_SCRIPT` in `job_hunter/sources/linkedin.py` evaluating the right-hand details container (`minLeft = window.innerWidth * 0.3`) for both reposted and closed indicators.
  - Skip jobs during `_fetch_search_page` if `SEARCH_PANE_STATUS_SCRIPT` reports `is_reposted` or `is_closed`.
  - Add unit test coverage in `tests/test_linkedin_source.py`.
  - Purge 32 identified reposted jobs from run 167 along with their associated child records in `workflow_items`, `application_runs`, and `tailoring_artifacts`.
- **Date Approved**: 2026-10-03
- **Rationale**: Enforces existing repost gating policy during search card click inspection, ensuring reposted roles are not ingested or queued.
