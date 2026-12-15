# Research: TypeSafe AI Jev (System One) Orchestrator

**Authoritative input**: [decisions.md](./decisions.md), approved 2026-10-02.

## Findings

### Finding 1: Autoregressive LLM Bottlenecks on NVIDIA NIM Endpoints

**Evidence**: Production cohort logs for 2026-09-25, 2026-09-29, and 2026-09-30 in `job_hunter.db` and evaluation batch reports.

During evaluation of ~380 candidate jobs:
- `deepseek-ai/deepseek-v4.1-flash`: 20–35s average latency, frequent connection hangs and timeouts (>90s) on NVIDIA NIM.
- `z-ai/glm-5.3-flash`: 22–30s latency, frequent HTTP 503 Service Unavailable errors on job descriptions >6,000 characters.
- `nvidia/nemotron-3-ultra-550b-a55b`: 45–65s latency, compute-heavy, prone to batch stalling on high-volume runs.
- `moonshotai/kimi-k3`: Returned 404 (account unentitled).

**Decision consequence**: [D019] Mandates migrating from autoregressive generative LLMs to TypeSafe AI's non-autoregressive Jev System One decision model.

---

### Finding 2: Non-Autoregressive Forward-Pass Latency and Probability Calibration

**Evidence**: Official TypeSafe SDK documentation (`/typesafe-ai/typesafe-sdk-python`) via `ctx7` and SDK source schemas.

`typesafe-sdk` provides native typed primitives:
- `Choice(instructions=..., criteria={...})`: Multi-class routing with confidence and per-label probability distribution.
- `Noul(instructions=..., criteria=...)`: Calibrated boolean probability (`0.0` to `1.0`).
- `Score(instructions=..., criteria=[...])`: Rubric scoring with per-bucket probabilities.

All questions are answered in a single non-autoregressive forward pass against an encoded `state` in 70ms to 300ms (100x–300x faster than LLM endpoints). Output parsing is fully eliminated as responses arrive pre-parsed into Pydantic models.

**Decision consequence**: [D020] Compound single forward-pass structure combines all 5 eligibility gates (`Noul`) and profile selection (`Choice`) into one API call.

---

### Finding 3: Eligibility Nuances and Policy Defaults

**Evidence**: Existing orchestrator system prompts in `job_hunter/orchestrator/agents.py` and approved decisions D002, D004, D006, D007, D009.

Nuances required in `Noul` instructions:
- **Visa Sponsorship**: Standard ATS survey/intake questions (e.g., "Will you now or in the future require sponsorship?") are routine intake questions and must NOT be treated as negative disclaimers.
- **Degree Level**: Master's students qualify unless the posting explicitly excludes graduate students or restricts strictly to undergraduate/Bachelor's.
- **Internship Workload & Term**: Full-time internships are restricted to Summer (unspecified term defaults to Summer). Part-time roles are restricted to Remote or Greater Los Angeles.
- **Compensation**: Must be paid (unspecified compensation defaults to Paid).
- **Seniority**: SWE/ML full-time requires early-career (0–2 yrs); Data Engineering accepts any seniority.

**Decision consequence**: [D022] Sets a calibrated 0.50 threshold across all gates. Instructions explicitly define default assumptions to eliminate false rejections.

---

## Constraints and deferred work

- **API Key Requirement**: Requires `TYPESAFE_API_KEY` in environment / `.env`.
- **Fail-Closed Handling**: [D021] In the event of TypeSafe API downtime or rate limits, the orchestrator retries up to 3 times with exponential backoff and fails closed with task queuing, preventing silent fallback to slow LLMs.
- **Deferred Work**: Offline caching or local sidecar deployment of Jev weights is deferred to a future performance cycle.

Research may clarify implementation details but may not silently reverse an approved stakeholder decision.
