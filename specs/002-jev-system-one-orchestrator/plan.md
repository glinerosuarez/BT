# Implementation Plan: TypeSafe AI Jev (System One) Orchestrator

**Spec**: [spec.md](./spec.md)
**Decision record**: [decisions.md](./decisions.md)
**Research**: [research.md](./research.md)

**Plan Status**: Approved
**Plan Approved**: 2026-10-02

## Summary

Migrate the Job Hunter candidate orchestrator from slow, fragile autoregressive LLMs hosted on NVIDIA NIM to TypeSafe AI's **Jev** non-autoregressive System One decision model using `typesafe-sdk`. The engine evaluates all candidate eligibility gates (`Noul`s) and selects the application profile (`Choice`) in a single compound forward pass under 200ms with fail-closed error handling and complete auditability.

```mermaid
flowchart LR
    JobStore[("SQLite job_hunter.db")] --> Ingestion["Daily Intake Cohort"]
    Ingestion --> GateFilter["Deterministic Filter<br/>(stage2 in pass, review)"]
    GateFilter --> JevAgent["JevOrchestratorAgent<br/>(typesafe-sdk)"]
    
    subgraph JevEngine["TypeSafe AI System One Engine (<200ms)"]
        JevAgent --> ForwardPass["Single Forward Pass"]
        ForwardPass --> N1["Noul: sponsorship"]
        ForwardPass --> N2["Noul: degree"]
        ForwardPass --> N3["Noul: term_workload"]
        ForwardPass --> N4["Noul: compensation"]
        ForwardPass --> N5["Noul: seniority"]
        ForwardPass --> C1["Choice: target_profile"]
    end
    
    JevEngine --> DecisionBuilder["ApplyDecision Builder"]
    DecisionBuilder --> WorkflowStore["Persist in workflow_items & events"]
    WorkflowStore --> Phoenix["Arize Phoenix Telemetry"]
```

---

## Constitution check

- **Trustworthiness**: PASS. Grounded on approved decisions D019–D022. All eligibility gates are explicitly enforced with calibrated 0.50 probability thresholds.
- **Source integrity**: PASS. Input job descriptions and candidate metadata are preserved without truncation or fabrication.
- **Privacy**: PASS. Only public job posting details and candidate profile identifiers are sent to the TypeSafe API; no PII or sensitive keys are leaked.
- **Observability and reproducibility**: PASS. Per-gate probabilities, chosen profiles, and execution latency are captured in Arize Phoenix spans and persisted in `workflow_events`.
- **Cost control**: PASS. Eliminates high token costs and lengthy timeouts on NVIDIA NIM; non-autoregressive forward passes are significantly cheaper and faster.
- **Human-reviewable delivery**: PASS. Every decision outputs a detailed rationale breakdown (`rationale`) stored in `workflow_items` and viewable via CLI or database inspection.

---

## Structure

### Files to Add / Modify

- `pyproject.toml`: Add `typesafe-sdk` dependency.
- `job_hunter/config.py`: Add `typesafe_api_key` and `orchestrator_provider` settings.
- `job_hunter/orchestrator/agents.py`: Implement `JevOrchestratorAgent` and update agent factory `build_orchestrator_agents`.
- `job_hunter/orchestrator/types.py`: Support `typesafe_ai` as a valid `AgentProvider`.
- `job_hunter/orchestrator/service.py`: Verify compatibility with `JevOrchestratorAgent`.
- `tests/test_jev_orchestrator.py`: Unit tests with mock `TypeSafeClient`.
- `specs/002-jev-system-one-orchestrator/`: Specification artifacts, contracts, checklists, and convergence record.

---

## Implementation flow

1. **Foundational contract**:
   - Add `typesafe-sdk` dependency to `pyproject.toml`.
   - Define contracts in `specs/002-jev-system-one-orchestrator/contracts/`.
   - Update `AgentProvider` type literal in `job_hunter/orchestrator/types.py`.

2. **Core implementation**:
   - Implement `_build_jev_questions` helper in `job_hunter/orchestrator/agents.py`.
   - Implement `JevOrchestratorAgent` class conforming to `decide(*, job, profile_names) -> ApplyDecision`.
   - Implement fail-closed retry with exponential backoff.
   - Update `build_orchestrator_agents` factory to construct `JevOrchestratorAgent` when provider is `typesafe_ai`.

3. **Integration & Telemetry**:
   - Verify environment loading (`TYPESAFE_API_KEY`) in `job_hunter/config.py`.
   - Wire Arize Phoenix tracing to record gate probabilities.

4. **Tests, Documentation, and Convergence**:
   - Write comprehensive unit tests in `tests/test_jev_orchestrator.py`.
   - Execute focused test suite and verify 100% pass rate.
   - Create `convergence.md` and complete requirements checklist.

---

## Approval gate

**Stakeholder approval**: Approved on 2026-10-02 by stakeholder directive. Decisions D019–D022 approved and validated. Proceed with task creation and implementation.
