# Tasks: TypeSafe AI Jev (System One) Orchestrator

**Prerequisites**: Approved spec, decisions, research, and plan.

Every task must name an exact path, map to a user story or requirement, and be
independently verifiable. Mark paid calls and external writes explicitly.

## Foundation

- [x] T001 [FR-001] [US1] Add `typesafe-sdk>=0.1.0` dependency to `pyproject.toml` and verify installation in virtualenv.
- [x] T002 [FR-007] [US1] Add `typesafe_api_key` and `typesafe_ai` provider support to `job_hunter/config.py` and `job_hunter/orchestrator/types.py`.
- [x] T003 [FR-001] [US4] Define JSON contracts for question payloads and decisions in `specs/002-jev-system-one-orchestrator/contracts/`.

## Core behavior

- [x] T004 [FR-003, FR-004] [US2] Implement question builder `_build_jev_questions(job, profile_names)` in `job_hunter/orchestrator/agents.py` constructing `is_sponsorship_eligible`, `is_degree_eligible`, `is_term_and_workload_eligible`, `is_compensation_eligible`, `is_seniority_eligible`, `is_publication_eligible` (`Noul`), and `target_profile` (`Choice`).
- [x] T005 [FR-002, FR-005, FR-006] [US1, US2, US3] Implement `JevOrchestratorAgent` class in `job_hunter/orchestrator/agents.py` with `decide(*, job, profile_names) -> ApplyDecision` enforcing 0.50 probability threshold and rich audit rationale.
- [x] T006 [FR-008] [US4] Implement exponential retry (up to 3 attempts) and fail-closed error handling in `JevOrchestratorAgent.decide`.
- [x] T007 [FR-007] [US1] Update `build_default_agents` factory and service candidate evaluation in `job_hunter/orchestrator/agents.py` and `job_hunter/orchestrator/service.py` to instantiate `JevOrchestratorAgent` when `provider == "typesafe_ai"`.

## Verification

- [x] T008 [P] [US1, US2, US3] [Paid call: None - MOCKED] Author unit test suite in `tests/test_jev_orchestrator.py` verifying approval path, each eligibility gate failure path, and exception handling.
- [x] T009 [P] [US1, US4] [Paid call: TypeSafe API] Run live test evaluation against sample candidate roles from 2026-09-30 cohort verifying sub-500ms latency and exact gate adherence.

## Completion

- [x] Run focused tests: `uv run pytest tests/test_jev_orchestrator.py -v` (10/10 passed).
- [x] Run the complete relevant suite: `uv run pytest tests/test_orchestrator.py tests/test_jev_orchestrator.py -v` (29/29 passed).
- [x] Perform convergence review against spec, decisions, plan, and tasks in `convergence.md`.
