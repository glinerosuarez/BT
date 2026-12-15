# Feature Specification: TypeSafe AI Jev (System One) Orchestrator

**Feature Branch**: `feature/002-jev-system-one-orchestrator`

**Created**: 2026-10-02

**Status**: Ready for Implementation

**Input**: Candidate jobs selected from SQLite database (`job_hunter.db`) that have passed initial upstream ingestion/filtering (`stage2_combined_label` in `pass`, `review`), evaluated via TypeSafe AI's **Jev** System One decision model to determine application action (`apply` vs `skip`) and target profile.

---

## Background & Problem Statement

The Job Hunter orchestrator previously relied on autoregressive Large Language Models (LLMs) hosted on NVIDIA NIM (`deepseek-ai/deepseek-v4.1-flash`, `z-ai/glm-5.3-flash`, `nvidia/nemotron-3-ultra-550b-a55b`). While capable of following complex prompts, these models suffer severe operational issues:
1. **Unacceptable Latency & API Unreliability**: NVIDIA NIM endpoints experience frequent timeouts (>90–120s), dropped connections, and HTTP 503 Service Unavailable errors on job descriptions exceeding 6,000 characters. Daily batches of 100–300 roles require hours and frequent operator triage.
2. **Generative Overhead**: The orchestrator's task is essentially a deterministic classification and routing problem: evaluate 5 hard boolean gates and select 1 profile from a fixed candidate list. Generating verbose chain-of-thought text and Markdown JSON blocks introduces parsing fragility and unnecessary computational overhead.

TypeSafe AI's **Jev** is a purpose-built, non-autoregressive "System One" decision model that operates in a single forward pass, providing sub-200ms latency, zero text-generation parsing errors, and calibrated decision confidence via native primitives (`Choice`, `Noul`, `Score`).

---

## User Scenarios & Testing

### User Story 1 - Fast Candidate Evaluation via Jev System One (Priority: P1)

As an autonomous orchestrator, I want to evaluate eligible candidate jobs (`stage2_combined_label` in `pass`, `review`) through the TypeSafe Jev System One API, so that batch decisions complete in milliseconds per job instead of minutes, with zero timeout or connection stalls.

**Why this priority**: Eliminates the primary operational bottleneck in daily job ingestion and pipeline throughput.

**Independent Test**: Invoking `JevOrchestratorAgent.decide(job=..., profile_names=...)` returns a complete `ApplyDecision` in under 500ms.

**Acceptance Scenarios**:
1. **Given** an eligible candidate job and profile names, **When** `JevOrchestratorAgent.decide` is invoked, **Then** it returns an `ApplyDecision` containing `action`, `profile_name` (if apply), `rationale`, and `label_considered`.
2. **Given** batch evaluation of 50 candidates, **When** executed sequentially or with concurrency, **Then** total evaluation completes without API timeouts or 503 connection errors.

---

### User Story 2 - Deterministic Compound Eligibility Gating (Priority: P1)

As an international candidate, I want all candidate availability and eligibility constraints (visa sponsorship, Master's degree eligibility, term/workload, compensation, seniority) evaluated as calibrated `Noul` questions in a single forward pass, so that ineligible roles are strictly skipped without compromising accuracy.

**Why this priority**: Candidate eligibility rules are non-negotiable legal and structural constraints. False positives waste human review and application attempts.

**Independent Test**: Run test fixtures representing known constraint violations (e.g., "no sponsorship", "undergraduate only", "Fall co-op", "unpaid internship", "5+ years SWE") and verify each receives `action='skip'` with the specific failing gate identified.

**Acceptance Scenarios**:
1. **Given** a job posting requiring U.S. citizenship or stating "no visa sponsorship", **When** evaluated, **Then** `is_sponsorship_eligible` returns probability `< 0.50` and the decision is `action='skip'`.
2. **Given** a job posting restricted to "current undergraduate students only", **When** evaluated, **Then** `is_degree_eligible` returns `< 0.50` and the decision is `action='skip'`.
3. **Given** a full-time co-op explicitly scheduled for Fall, **When** evaluated, **Then** `is_term_and_workload_eligible` returns `< 0.50` and the decision is `action='skip'`.
4. **Given** a posting with unspecified term and unspecified compensation, **When** evaluated, **Then** policy defaults (assume Summer, assume Paid) are respected and the gates pass.

---

### User Story 3 - Optimal Profile Selection via Jev Choice Primitive (Priority: P1)

As an operator, I want eligible jobs to be routed to the single most relevant candidate profile (`Choice`) using calibrated multi-class probability scoring, so that tailored resumes and cover letters match the specific domain (Backend, SWE, ML, Data).

**Why this priority**: Accurate profile selection ensures downstream tailoring agents generate targeted application materials.

**Independent Test**: Evaluate roles across SWE, ML, and Data Engineering domains against candidate profiles `['backend', 'swe_fulltime', 'ml_eng_intern', 'data_intern']` and verify appropriate profile selection.

**Acceptance Scenarios**:
1. **Given** a Machine Learning Engineer job posting, **When** evaluated, **Then** `target_profile` selects an ML profile (e.g., `ml_eng_intern` or `ml_eng_fulltime`) with high confidence.
2. **Given** an approved job, **When** inspecting the decision, **Then** `ApplyDecision.profile_name` matches one of the provided available profile names.

---

### User Story 4 - Auditability, Phoenix Tracing, and Fail-Closed Resilience (Priority: P2)

As a system administrator, I want each Jev evaluation to log granular question probabilities and Phoenix traces, and to fail closed with clean task queuing if TypeSafe API is unavailable, so that the pipeline is observable and never silently falls back to unapproved endpoints.

**Why this priority**: Adheres to the Architectural Decision Governance Gate and enables continuous monitoring of decision quality in Arize Phoenix.

**Independent Test**: Verify Arize Phoenix span captures `questions`, `probabilities`, and `model`, and simulate API outage to verify fail-closed queuing.

**Acceptance Scenarios**:
1. **Given** an evaluated role, **When** Phoenix tracing is active, **Then** an OpenInference span records the Jev state, question inputs, and answer probabilities.
2. **Given** an invalid or exhausted `TYPESAFE_API_KEY`, **When** the orchestrator runs, **Then** it raises an explicit error and queues candidate jobs for retry without silent fallback.

---

## Functional Requirements

- **FR-001**: System MUST integrate the official `typesafe-sdk` Python client (`TypeSafeClient`, `Choice`, `Noul`, `Score`).
- **FR-002**: System MUST implement `JevOrchestratorAgent` complying with the standard `decide(*, job, profile_names) -> ApplyDecision` interface.
- **FR-003**: System MUST execute evaluation via a single compound `client.system_one(state=..., questions=...)` call combining all eligibility `Noul`s and profile `Choice`.
- **FR-004**: System MUST evaluate the following 5 hard eligibility gates:
  1. `is_sponsorship_eligible`: Candidate requires future sponsorship; skip explicit negative sponsorship/citizenship restrictions. Standard survey questions are NOT negative.
  2. `is_degree_eligible`: Candidate is a Master's student; skip undergraduate-exclusive listings.
  3. `is_term_and_workload_eligible`: Full-time internships must be Summer (unspecified defaults to Summer). Part-time roles must be Remote or LA-area.
  4. `is_compensation_eligible`: Must be paid; skip unpaid/credit-only (unspecified defaults to Paid).
  5. `is_seniority_eligible`: SWE/ML full-time roles must be New Grad / Early Career (0–2 yrs); Data Engineering roles accept any seniority level.
- **FR-005**: System MUST enforce a decision threshold of `0.50` on all eligibility `Noul` probabilities. If any gate has probability `< 0.50`, the role MUST be marked `action='skip'`.
- **FR-006**: System MUST construct an informative, auditable `rationale` string summarizing the probability breakdown of all gates and profile selection confidence.
- **FR-007**: System MUST support configuration via environment variables: `JOB_HUNTER_ORCHESTRATOR_PROVIDER=typesafe_ai` and `TYPESAFE_API_KEY`.
- **FR-008**: System MUST fail closed upon unrecoverable API errors after exponential retry, leaving items in a retryable state in `job_hunter.db`.

---

## Success Criteria

- **SC-001**: Single candidate evaluation latency is `< 500ms` (p95 `< 300ms`), down from 25–60 seconds on NVIDIA NIM.
- **SC-002**: 100% adherence to candidate eligibility rules on historical test benchmarks (0 false positives on sponsorship or undergraduate-exclusive roles).
- **SC-003**: 0% JSON parsing or markdown extraction errors (native typed primitives eliminate schema parsing failures).
- **SC-004**: Full auditability: 100% of decisions record per-question confidence scores in `workflow_events` / `rationale`.
