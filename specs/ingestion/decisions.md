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

## US Tech-Hub City Scope Expansion

### Decision: Expand `US_MAJOR_CITIES_PATTERN` for Bare US Tech-Hub City Names
- **Context**: Startup sources (e.g., Jack & Jill, Ashby, Work at a Startup) frequently emit bare city names without a state or country suffix (such as `"Palo Alto"`, `"Mountain View"`, `"Menlo Park"`, `"Bellevue"`), causing valid US roles like Goaly AI's *AI Infra Engineer -- Early Career* (`"location": "Palo Alto"`) to be rejected by `rejected_us_scope_count`.
- **Approved Changes**:
  - Expand `US_MAJOR_CITIES_PATTERN` in `job_hunter/keywords.py` to include unambiguously US tech/startup hub cities (Silicon Valley/Bay Area, Greater Seattle, NYC/Boston/LA/Texas/etc.), while keeping `NON_US_LOCATION_PATTERN` precedence intact.
  - Add unit test coverage in `tests/test_startup_sources.py`.
- **Date Approved**: 2026-12-18
- **Rationale**: Approved by user request to prevent false US-scope rejections on bare US city locations.

## Company Blacklist (Defense Contractors)

### Decision: Ingestion-Stage Company Blacklist with Dedicated Run Log Metric
- **Context**: Defense contractors such as BAE Systems frequently require U.S. citizenship / security clearance eligibility on their full career site postings. The user requested a configurable company blacklist to block such postings before they reach the application step.
- **Approved Changes**:
  - Add `DEFAULT_COMPANY_BLACKLIST_PATTERNS` in `job_hunter/config.py`, overridable via `JOB_HUNTER_COMPANY_BLACKLIST_PATTERNS`, seeded with `BAE Systems`, `Lockheed Martin`, `Northrop Grumman`, `Raytheon`, `RTX`, `General Dynamics`, and `L3Harris`.
  - Enforce the blacklist in the **ingestion pipeline only** (`job_hunter/pipeline.py`, Stage 1b via `_is_blacklisted_company`). Apply-step logic remains unchanged.
  - Add `rejected_company_blacklist_count` to `SourceRunStats` (`job_hunter/models.py`), `source_run_logs` and `source_query_run_logs` schema + auto-migrations (`job_hunter/storage.py`), and `job_hunter/funnel_report.py`.
  - Leave existing stored jobs in `job_hunter.db` untouched.
- **Date Approved**: 2026-12-22
- **Rationale**: Approved explicitly by user via `ask_question` governance gate.
