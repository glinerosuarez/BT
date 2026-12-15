# Planning Decisions: TypeSafe AI Jev (System One) Orchestrator

**Feature**: [spec.md](./spec.md)
**Created**: 2026-10-02
**Status**: Approved
**Approved**: 2026-10-02

> Planning remains provisional until every material decision is resolved and this
> record is explicitly approved.

## Decision Summary

| ID | Topic | Status |
|---|---|---|
| D019 | Migration from Autoregressive LLMs to TypeSafe AI Jev (System One) | Approved |
| D020 | Compound Single Forward-Pass Question Structure | Approved |
| D021 | Fail-Closed Error Handling & Queuing Policy | Approved |
| D022 | Calibrated 0.50 Probability Threshold for Eligibility Gates | Approved |
| D023 | Mandatory Minimum Job Description Gate (>= 300 Characters) | Approved |

---

## D019 — Migration from Autoregressive LLMs to TypeSafe AI Jev (System One)

**Status**: Approved

**Question**: Which model architecture and provider should power the orchestrator's candidate evaluation and profile routing?

**Why this matters**:
The candidate orchestrator acts as a high-throughput deterministic decision gate and profile selector rather than a generative text engine. Autoregressive LLMs hosted on NVIDIA NIM (such as `deepseek-ai/deepseek-v4.1-flash`, `z-ai/glm-5.3-flash`, and `nvidia/nemotron-3-ultra-550b-a55b`) have proven unreliable and costly:
- Severe API timeouts (>90–120s per candidate role) and dropped connections.
- Frequent HTTP 503 Service Unavailable outages on extended contexts (>6,000 characters).
- High inference latency (20s to 60s per call), making daily intake batches (100–300 roles) take hours to finish.
- Generation overhead: formatting long JSON schemas and verbose reasoning strings is unnecessary for classification and routing decisions.

TypeSafe AI's **Jev** is a purpose-built, non-autoregressive "System One" decision model that outputs typed classification primitives (`Choice`, `Noul`, `Score`) in a single forward pass with sub-200ms latency and native probability calibration.

**Recommendation**: Migrate the orchestrator decisioning core to `typesafe-sdk`. Evaluate candidate eligibility and profile selection using calibrated `Noul` and `Choice` primitives.

**Alternatives and trade-offs**:
- **Continue with NVIDIA NIM**: Persist with `nvidia/nemotron-3-ultra-550b-a55b` or attempt other NIM endpoints despite severe latency (~50s) and frequent upstream 503 errors.
- **Switch to Anthropic / OpenAI**: High per-token cost and rate limit overhead for bulk daily ingestion (hundreds of roles daily).

**Stakeholder decision**: Approved on 2026-10-02 by user directive and consultation. Migrate the orchestrator evaluation engine to TypeSafe AI Jev via `typesafe-sdk`.

**Stakeholder constraints or rationale**:
- Eliminates reliance on the unstable NVIDIA NIM infrastructure.
- Slashes evaluation latency from 25–60s down to <200ms per candidate.
- Preserves all mandatory eligibility constraints (sponsorship, degree level, term/workload, compensation, seniority).

---

## D020 — Compound Single Forward-Pass Question Structure

**Status**: Approved

**Question**: How should the orchestrator structure Jev System One questions during candidate evaluation?

**Why this matters**:
Evaluating candidates requires verifying multiple independent eligibility criteria (visa sponsorship, Master's degree eligibility, term/workload, compensation, seniority) and selecting the optimal application profile. Jev supports bundling multiple question types in a single request against a shared input `state`.

**Recommendation**: Submit all 5 eligibility `Noul` questions and the profile selection `Choice` question in a single `client.system_one(state=..., questions=...)` call.

**Alternatives and trade-offs**:
- **Two-Stage Sequential Pipeline**: Issue a first call with only the eligibility `Noul` questions; if all pass, issue a second call with the `Choice` profile question. Costs extra latency round-trips with zero gain in accuracy.

**Stakeholder decision**: Approved on 2026-10-02 via user consultation. Single compound invocation.

**Stakeholder constraints or rationale**:
- Jev natively computes multiple heads across a single encoded state in one forward pass. Sequential calls would double API round-trips with zero accuracy advantage.
- A single call returns complete auditable diagnostics: even if a role is skipped, we know whether it failed on sponsorship, degree, or term, and what profile it would have mapped to.

---

## D021 — Fail-Closed Error Handling & Queuing Policy

**Status**: Approved

**Question**: What fallback and error handling strategy should be enforced if the TypeSafe Jev API experiences outages, rate limits, or transient connection errors?

**Why this matters**:
Per the Architectural Decision Governance Gate (Rule 4), the orchestrator must never silently fall back to an unapproved model or alternate provider upon encountering API errors or rate limits.

**Recommendation**: Attempt up to 3 retries with exponential backoff (2s, 4s, 8s). If the TypeSafe API remains unreachable, fail closed: log the error in `workflow_events`, leave the candidate in a retryable/queued state, and halt the batch without silent fallback to slow/unreliable LLMs.

**Alternatives and trade-offs**:
- **Tiered Fallback to NVIDIA NIM**: Attempt TypeSafe Jev first, and silently fall back to `nvidia/nemotron-3-ultra-550b-a55b` when TypeSafe fails. Risks silent degradation and long timeouts.

**Stakeholder decision**: Approved on 2026-10-02 via user consultation. Fail-closed with exponential retry and task queuing.

**Stakeholder constraints or rationale**:
- Silent fallbacks violate governance gate rule #4 and reintroduce the exact NVIDIA NIM hangs/timeouts that prompted this migration.
- Clean error recording allows safe batch resumption once provider availability is restored.

---

## D022 — Calibrated 0.50 Probability Threshold for Eligibility Gates

**Status**: Approved

**Question**: What probability threshold should govern Jev `Noul` boolean answers for hard eligibility gating?

**Why this matters**:
Jev `Noul` returns a calibrated probability `noul: float` between `0.0` (definitive NO) and `1.0` (definitive YES). Hard eligibility constraints dictate that candidates must not be submitted to roles they are legally or structurally ineligible for.

**Recommendation**: For each hard eligibility question (`is_sponsorship_eligible`, `is_degree_eligible`, `is_term_and_workload_eligible`, `is_compensation_eligible`, `is_seniority_eligible`), a probability `< 0.50` constitutes a hard gate failure. The role is marked `action='skip'` with the specific failing gate identified in the rationale.

**Alternatives and trade-offs**:
- **Conservative 0.60 Threshold**: Require `>= 0.60` probability to approve, skipping any roles with slight ambiguity.
- **Differentiated Threshold**: Strict 0.50 for `pass` candidates, but lower 0.40 threshold for `review` candidates.

**Stakeholder decision**: Approved on 2026-10-02 via user consultation. Standard 0.50 probability threshold across all hard gates.

**Stakeholder constraints or rationale**:
- Jev outputs well-calibrated probabilities. A threshold of 0.50 represents balanced, unskewed decisioning.
- Explicit instructions within each `Noul` criteria enforce the policy nuances (e.g., standard intake survey questions are NOT negative disclaimers; unspecified term defaults to Summer; unspecified salary defaults to Paid).

---

## D023 — Mandatory Minimum Job Description Gate (>= 300 Characters)

**Status**: Approved

**Question**: How should the orchestrator handle job postings with truncated metadata stubs (< 300 characters)?

**Why this matters**:
Certain ingestion adapters (such as Ashby board scrapers or stubbed postings) may store only lightweight metadata stubs (e.g., `"Employment type: FullTime. Workplace type: OnSite."` with 50 characters) rather than the full job description. Because negative disclaimers (e.g., export control, US person status, clearance, degree exclusivity) are absent in stubs, evaluators would default to approving them erroneously (such as Job #2580).

**Recommendation**: Enforce a mandatory hard gate `orchestrator_min_description_length: int = 300` by default. Any job with fewer than 300 characters in its description is automatically skipped before model invocation with rationale `'Hard gate rejected: description too short (< 300 chars stub)'`.

**Alternatives and trade-offs**:
- **Allow Zero/Unbounded Descriptions**: Pass stubs directly to Jev. Results in false positive approvals for roles with hidden restrictions.
- **Dynamic Web Scraping on the Fly**: Fetch full HTML at orchestrator evaluation time. Adds latency and breaks decoupling between ingestion and orchestrator stages.

**Stakeholder decision**: Approved on 2026-10-03 via user consultation. Enforce default 300-char gate and update affected database items.

**Stakeholder constraints or rationale**:
- Protects candidate eligibility policy from incomplete data stubs.
- Unifies configuration across settings (`Settings.orchestrator_min_description_length`) and CLI defaults.

---

## Approval

**Stakeholder approval**: Approved

**Approval statement**: Approved on 2026-10-03 by stakeholder. All 5 material decisions (D019–D023) are resolved and explicitly approved.
